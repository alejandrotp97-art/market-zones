"""Operaciones spot de OKX, leídas con una API key de SOLO LECTURA.

Solo se usan dos endpoints GET de historial de facturación. No hay permisos de
trading ni de retirada, y el código no tiene ninguna ruta que los escriba.

Cada operación llega como dos apuntes (uno por divisa) enlazados por `tradeId`
o, si éste viene vacío (como en el histórico real), por `fillTime`.
Se convierte en UN movimiento solo si las dos patas cuadran; lo que no cuadra se
omite y se cuenta con su motivo. Nunca se adivina un importe.

Las claves se leen en cada llamada desde un fichero de entorno (`CARTERA_OKX_ENV`,
por defecto `/home/alex/oficina/.env`) y no se copian a ningún sitio.

Paginación (verificada en la documentación v5): los resultados vienen del más
nuevo al más antiguo; `after=<billId>` devuelve los apuntes ANTERIORES a ese id;
`limit` máximo 100. Se pide la página siguiente solo si la actual vino llena.
"""
import base64
import datetime
import hashlib
import hmac
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

from cartera.parsing import instrument_kind

HOST = "https://eea.okx.com"
ENV_DEFAULT = "/home/alex/oficina/.env"
CLAVES = ("OKX_API_KEY", "OKX_API_SECRET", "OKX_API_PASSPHRASE")
# El de archivo primero: es el que trae el histórico. El de «recientes» solo
# cubre los últimos días, así que se fusiona por billId, nunca se suma.
ENDPOINTS = ("/api/v5/account/bills-archive", "/api/v5/account/bills")
PAGE_LIMIT = 100
MAX_PAGES = 200            # tope duro: 20 000 apuntes por endpoint
TIMEOUT_S = 20
TZ_MADRID = ZoneInfo("Europe/Madrid")
KIND_CRIPTO = "Cripto"     # el mismo valor que pone Yahoo para CRYPTOCURRENCY
TOLERANCIA_PRECIO = 0.005  # 0.5 %: redondeo del importe frente a qty * px


class OkxError(Exception):
    """Fallo al hablar con OKX. El mensaje nunca contiene credenciales."""


# ── configuración ─────────────────────────────────────────────────────────

def ruta_env() -> str:
    """Archivo de claves. Una instancia con base propia (`CARTERA_DB`, la cartera de
    otra persona) nunca hereda las del propietario: sin su `CARTERA_OKX_ENV`, no hay
    claves, y ni la sincronización ni los futuros leen la cuenta de otro."""
    propio = os.environ.get("CARTERA_OKX_ENV")
    if propio:
        return propio
    return "" if os.environ.get("CARTERA_DB") else ENV_DEFAULT


def leer_env(path: str) -> dict:
    """KEY=VALUE por línea. Ignora vacías y comentarios; quita comillas y `export`."""
    try:
        with open(path, encoding="utf-8") as f:
            texto = f.read()
    except OSError:
        return {}
    env = {}
    for linea in texto.splitlines():
        s = linea.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        if s.startswith("export "):
            s = s[len("export "):].lstrip()
        clave, _, valor = s.partition("=")
        valor = valor.strip()
        if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in "\"'":
            valor = valor[1:-1]
        else:
            valor = valor.split(" #", 1)[0].strip()
        env[clave.strip()] = valor
    return env


def leer_config(path: str | None = None) -> tuple[dict | None, list[str]]:
    """(config, faltan). Sin las tres claves no hay config y se dice cuáles faltan."""
    env = leer_env(path or ruta_env())
    faltan = [k for k in CLAVES if not env.get(k)]
    if faltan:
        return None, faltan
    return ({"key": env["OKX_API_KEY"], "secret": env["OKX_API_SECRET"],
             "passphrase": env["OKX_API_PASSPHRASE"]}, [])


# ── firma y HTTP ──────────────────────────────────────────────────────────

def firmar(secret: str, timestamp: str, method: str, request_path: str) -> str:
    """base64(HMAC-SHA256(secret, timestamp + método + ruta-con-query))."""
    mensaje = (timestamp + method.upper() + request_path).encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), mensaje, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def _timestamp(ahora: datetime.datetime | None = None) -> str:
    """ISO-8601 UTC con milisegundos y sufijo Z, como exige OKX."""
    ahora = ahora or datetime.datetime.now(datetime.UTC)
    return ahora.strftime("%Y-%m-%dT%H:%M:%S.") + f"{ahora.microsecond // 1000:03d}Z"


def cabeceras(cfg: dict, method: str, path: str, timestamp: str | None = None) -> dict:
    ts = timestamp or _timestamp()
    return {
        "OK-ACCESS-KEY": cfg["key"],
        "OK-ACCESS-SIGN": firmar(cfg["secret"], ts, method, path),
        "OK-ACCESS-TIMESTAMP": ts,
        "OK-ACCESS-PASSPHRASE": cfg["passphrase"],
        "Content-Type": "application/json",
        # Sin un User-Agent de navegador, Cloudflare responde 403 (código 1010).
        "User-Agent": "Mozilla/5.0",
    }


def http_get(path: str, headers: dict) -> dict:
    """GET real contra OKX. Devuelve el JSON decodificado tal cual."""
    req = urllib.request.Request(HOST + path, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:      # antes que URLError: es su subclase
        raise OkxError(f"HTTP {e.code} de OKX") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise OkxError("sin respuesta de OKX") from None
    except ValueError:
        raise OkxError("respuesta de OKX no es JSON") from None


def _datos(get, cfg: dict, path: str) -> list:
    resp = get(path, cabeceras(cfg, "GET", path))
    if str(resp.get("code")) != "0":
        raise OkxError(f"OKX devolvió código {resp.get('code')}: {resp.get('msg', '')}")
    return resp.get("data") or []


def _paginar(get, cfg: dict, endpoint: str) -> tuple[list, bool]:
    """Todas las páginas de un endpoint. Devuelve (filas, truncado)."""
    filas: list = []
    despues = None
    for _ in range(MAX_PAGES):
        q = {"instType": "SPOT", "limit": str(PAGE_LIMIT)}
        if despues:
            q["after"] = despues
        pagina = _datos(get, cfg, endpoint + "?" + urllib.parse.urlencode(q))
        filas.extend(pagina)
        if len(pagina) < PAGE_LIMIT:
            return filas, False
        ultimo = str(pagina[-1].get("billId") or "")
        if not ultimo or ultimo == despues:  # sin avance: no insistir
            return filas, False
        despues = ultimo
    return filas, True                        # tope alcanzado con páginas aún llenas


def descargar_bills(cfg: dict, get=None) -> tuple[list, bool]:
    """Apuntes de ambos endpoints, sin duplicar billId. Devuelve (filas, truncado)."""
    get = get or http_get
    vistos: dict = {}
    truncado = False
    for endpoint in ENDPOINTS:
        filas, trunc = _paginar(get, cfg, endpoint)
        truncado = truncado or trunc
        for r in filas:
            clave = r.get("billId") or ("sin-id", len(vistos))
            vistos.setdefault(clave, r)
    return list(vistos.values()), truncado


# ── apuntes → movimientos ─────────────────────────────────────────────────

def _num(valor, por_defecto=None):
    if valor is None or valor == "":
        return por_defecto
    try:
        return float(valor)
    except (TypeError, ValueError):
        return None


def _movimiento(inst: str, trade_id: str, fill_time: str, patas: list):
    """(movimiento, None) si las dos patas cuadran; (None, motivo) si no.

    `trade_id` y `fill_time` solo sirven para la nota: el identificador del
    movimiento es el billId de la pata base, que siempre viene informado.
    """
    if any(str(p.get("instType") or "SPOT") != "SPOT" for p in patas):
        return None, "no es spot"
    if len(patas) != 2 or inst.count("-") != 1:
        return None, "sin pareja completa de patas"
    base, quote = inst.split("-", 1)
    if not base or not quote:
        return None, "sin pareja completa de patas"
    b = [p for p in patas if p.get("ccy") == base]
    q = [p for p in patas if p.get("ccy") == quote]
    if len(b) != 1 or len(q) != 1:
        return None, "sin pareja completa de patas"
    b, q = b[0], q[0]

    bill_base = str(b.get("billId") or "").strip()
    if not bill_base:
        return None, "sin billId"

    bal_b, bal_q = _num(b.get("balChg")), _num(q.get("balChg"))
    fee_b, fee_q = _num(b.get("fee"), 0.0), _num(q.get("fee"), 0.0)
    px = _num(b.get("px")) or _num(q.get("px"))
    if None in (bal_b, bal_q, fee_b, fee_q, px):
        return None, "dato no numérico"
    if px <= 0:
        return None, "precio no válido"

    # balChg incluye la comisión (con signo negativo cuando se cobra); se quita
    # para quedarse con lo ejecutado.
    cantidad = abs(bal_b - fee_b)
    if cantidad <= 0:
        return None, "cantidad cero"
    importe = bal_q - fee_q
    if abs(importe) <= 0:
        return None, "cantidad cero"

    lado = "buy" if bal_b > 0 else "sell"
    if (lado == "buy") != (bal_q < 0):
        return None, "signos incoherentes entre patas"
    if abs(abs(importe) - cantidad * px) > TOLERANCIA_PRECIO * abs(importe):
        return None, "precio no cuadra con el importe"

    # Comisión expresada en la divisa cotizada: la de la pata EUR tal cual; la de
    # la pata base se convierte al precio de la operación.
    comision = -fee_q - fee_b * px

    ts = _num(b.get("ts")) or _num(q.get("ts"))
    if not ts:
        return None, "sin fecha"
    fecha = datetime.datetime.fromtimestamp(ts / 1000, TZ_MADRID).date().isoformat()

    return {
        "date": fecha, "ticker": inst, "name": "", "kind": instrument_kind(inst, KIND_CRIPTO),
        "side": lado, "quantity": cantidad, "price": px, "fee": comision,
        "note": (f"OKX tradeId {trade_id}" if trade_id
                 else f"OKX fillTime {fill_time}"),
        "source_id": f"okx:{inst}:{bill_base}",
    }, None


def movimientos_desde_bills(rows: list) -> tuple[list, list]:
    """Agrupa las patas de cada operación y mapea. Devuelve (movimientos, omitidas).

    Clave de agrupación: (instId, tradeId) si hay tradeId; si no, (instId, fillTime).
    `omitidas` es una lista de (referencia, motivo). Los apuntes que no son operación
    (type distinto de "30") se ignoran sin contarlos.
    """
    grupos: dict = {}
    omitidas: list = []
    for r in rows:
        if str(r.get("type")) != "30":
            continue
        tid = str(r.get("tradeId") or "").strip()
        fill = str(r.get("fillTime") or "").strip()
        inst = str(r.get("instId") or "").strip()
        if not inst:
            omitidas.append((tid or fill or "?", "sin instId"))
            continue
        if not tid and not fill:
            omitidas.append(("?", "sin tradeId ni fillTime"))
            continue
        clave = (inst, tid, "" if tid else fill)
        grupos.setdefault(clave, []).append(r)

    movs = []
    for (inst, tid, fill), patas in grupos.items():
        mov, motivo = _movimiento(inst, tid, fill, patas)
        if mov:
            movs.append(mov)
        else:
            omitidas.append((tid or fill, motivo))
    return movs, omitidas


# ── sincronización ────────────────────────────────────────────────────────

def sincronizar(c, cfg: dict, get=None) -> dict:
    """Descarga, mapea e inserta. Idempotente: `source_id` es único.

    Devuelve {added, existing, skipped, skipped_reasons, truncated}. No incluye
    importes ni credenciales.
    """
    rows, truncado = descargar_bills(cfg, get=get)
    movs, omitidas = movimientos_desde_bills(rows)
    anadidas = existentes = 0
    for m in movs:
        cur = c.execute(
            "INSERT OR IGNORE INTO movements(date,ticker,name,kind,side,quantity,"
            "price,fee,note,source_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (m["date"], m["ticker"], m["name"], m["kind"], m["side"], m["quantity"],
             m["price"], m["fee"], m["note"], m["source_id"]))
        if cur.rowcount:
            anadidas += 1
        else:
            existentes += 1
    motivos: dict = {}
    for _tid, motivo in omitidas:
        motivos[motivo] = motivos.get(motivo, 0) + 1
    return {"added": anadidas, "existing": existentes, "skipped": len(omitidas),
            "skipped_reasons": motivos, "truncated": truncado}


# ── posiciones de derivados ───────────────────────────────────────────────
# Un futuro no es poseer el activo: es un margen depositado más un resultado aún
# no cobrado. Por eso no entra en `movements` (cantidad x precio) y se lee en
# vivo, sin guardarlo: lo que vale ahora es lo que dice OKX ahora.

RUTA_POSICIONES = "/api/v5/account/positions"


def _cambio_eur(get, cfg: dict, moneda: str):
    """EUR por unidad de `moneda` (último del contado <moneda>-EUR de OKX). None si no hay par."""
    if moneda == "EUR":
        return 1.0
    try:
        filas = _datos(get, cfg, "/api/v5/market/ticker?instId=" + urllib.parse.quote(f"{moneda}-EUR"))
    except OkxError:
        return None
    ultimo = _num((filas[0] if filas else {}).get("last"))
    return ultimo if ultimo and ultimo > 0 else None


def resumir_posiciones(filas: list, cambios: dict) -> dict:
    """Posiciones abiertas con su valor en EUR = (margen + resultado no realizado) x cambio.

    Una posición cuya moneda de margen no tiene cambio queda sin valorar: se lista,
    pero no suma al total, y se nombra en `unvalued`.
    """
    posiciones, sin_valorar, total = [], [], 0.0
    for r in filas:
        pos = _num(r.get("pos"), 0.0) or 0.0
        if abs(pos) < 1e-12:
            continue
        lado = r.get("posSide")
        if lado not in ("long", "short"):
            lado = "long" if pos > 0 else "short"
        moneda = str(r.get("ccy") or "")
        # En margen aislado OKX da `margin`; en cruzado viene vacío y el que cuenta es `imr`.
        margen = _num(r.get("margin")) if r.get("margin") not in (None, "") else _num(r.get("imr"))
        resultado = _num(r.get("upl"), 0.0)
        fx = cambios.get(moneda)
        valor = (margen + resultado) * fx if (fx and margen is not None) else None
        ratio = _num(r.get("uplRatio"))
        apertura = _num(r.get("cTime"))
        inst = str(r.get("instId") or "")
        posiciones.append({
            "inst_id": inst, "inst_type": r.get("instType"),
            "side": "largo" if lado == "long" else "corto",
            "contracts": abs(pos), "avg_px": _num(r.get("avgPx")), "mark_px": _num(r.get("markPx")),
            "liq_px": _num(r.get("liqPx")), "lever": _num(r.get("lever")), "mgn_mode": r.get("mgnMode"),
            "ccy": moneda, "margin": margen, "upl": resultado,
            "upl_pct": round(ratio * 100, 2) if ratio is not None else None,
            "notional_usd": _num(r.get("notionalUsd")),
            "upl_eur": round(resultado * fx, 2) if fx else None,
            "value_eur": round(valor, 2) if valor is not None else None,
            "opened": (datetime.datetime.fromtimestamp(apertura / 1000, TZ_MADRID).strftime("%Y-%m-%d %H:%M")
                       if apertura else None),
        })
        if valor is None:
            sin_valorar.append(inst)
        else:
            total += valor
    # La subcartera de futuros en una cifra: lo puesto (margen), lo que va
    # ganando o perdiendo y su ROI. Solo con las posiciones que se pudieron
    # pasar a euros, las mismas que suman el total.
    valoradas = [p for p in posiciones if p["value_eur"] is not None]
    margen_eur = sum(p["margin"] * cambios[p["ccy"]] for p in valoradas)
    upl_eur = sum(p["upl"] * cambios[p["ccy"]] for p in valoradas)
    totales = {"n": len(posiciones), "value_eur": round(total, 2),
               "margin_eur": round(margen_eur, 2), "upl_eur": round(upl_eur, 2),
               "roi_pct": round(upl_eur / margen_eur * 100, 2) if margen_eur > 1e-9 else None,
               "notional_usd": round(sum(p["notional_usd"] or 0 for p in posiciones), 2)}
    return {"positions": posiciones, "total_eur": round(total, 2), "unvalued": sin_valorar,
            "totals": totales}


def posiciones_abiertas(cfg: dict, get=None) -> dict:
    """Lee las posiciones abiertas de OKX (solo lectura) y las valora en EUR."""
    get = get or http_get
    filas = _datos(get, cfg, RUTA_POSICIONES)
    monedas = sorted({str(r.get("ccy") or "") for r in filas if (_num(r.get("pos"), 0.0) or 0.0) != 0})
    cambios = {m: fx for m in monedas if (fx := _cambio_eur(get, cfg, m)) is not None}
    datos = {**resumir_posiciones(filas, cambios), "fx": cambios}
    for p in datos["positions"]:
        ct_val, moneda = contrato(get, cfg, p["inst_id"])
        p["ct_val"], p["unit_ccy"] = ct_val, moneda
        p["units"] = round(p["contracts"] * ct_val, 10) if ct_val else None
    return datos


def adjuntar_fills(datos: dict, fills: list) -> dict:
    """Cuelga de cada posición el desglose de sus ejecuciones (ver `tramo_abierto`)."""
    por_inst: dict = {}
    for f in fills:
        por_inst.setdefault(str(f.get("instId") or ""), []).append(f)
    for p in datos["positions"]:
        con_signo = p["contracts"] if p["side"] == "largo" else -p["contracts"]
        t = tramo_abierto(por_inst.get(p["inst_id"], []), p.get("ct_val"), con_signo)
        p["fills"], p["fills_complete"] = t["fills"], t["complete"]
    return datos


# ── ejecuciones de futuros: el desglose de cada compra ────────────────────
# OKX solo devuelve los últimos 3 meses de `fills-history`; quien hace DCA en una
# posición más vieja que eso perdería sus primeras compras. Por eso el panel las
# guarda en la base al leerlas (`futures_fills`) y aquí se trabaja sobre la unión.

RUTA_FILLS = "/api/v5/trade/fills-history"
RUTA_INSTRUMENTO = "/api/v5/public/instruments"


def descargar_fills(cfg: dict, get=None) -> list:
    """Ejecuciones de futuros de los últimos 3 meses, del más nuevo al más viejo."""
    get = get or http_get
    filas: list = []
    despues = None
    for _ in range(MAX_PAGES):
        q = {"instType": "FUTURES", "limit": str(PAGE_LIMIT)}
        if despues:
            q["after"] = despues
        pagina = _datos(get, cfg, RUTA_FILLS + "?" + urllib.parse.urlencode(q))
        filas.extend(pagina)
        if len(pagina) < PAGE_LIMIT:
            break
        ultimo = str(pagina[-1].get("billId") or "")
        if not ultimo or ultimo == despues:
            break
        despues = ultimo
    return filas


def contrato(get, cfg: dict, inst: str) -> tuple:
    """(valor de un contrato en el subyacente, su moneda). (None, None) si OKX no lo da."""
    try:
        filas = _datos(get, cfg, RUTA_INSTRUMENTO + "?" + urllib.parse.urlencode(
            {"instType": "FUTURES", "instId": inst}))
    except OkxError:
        return None, None
    fila = filas[0] if filas else {}
    valor = _num(fila.get("ctVal"))
    return (valor, fila.get("ctValCcy")) if valor and valor > 0 else (None, None)


def _ts(f) -> int | None:
    """Milisegundos de la ejecución; None si OKX trae algo que no es un número."""
    ts = _num(f.get("ts"))
    return int(ts) if ts is not None and ts > 0 else None


def tramo_abierto(fills: list, ct_val, contratos: float) -> dict:
    """Las ejecuciones de la posición abierta, con la posición y el precio medio tras cada una.

    `contratos` lleva signo: + largo, - corto. Se parte de la posición REAL que da
    OKX y se deshace el historial hacia atrás hasta que vale cero (o cambia de
    lado): ahí empezó la posición de hoy. Hacerlo al revés —sumar desde cero—
    inventa un corto cuando faltan las primeras compras y la primera que queda
    es una venta.

    Si el historial se acaba antes de llegar a cero, faltan ejecuciones:
    `complete` es falso y el precio medio tras cada una queda en None, porque no
    se conoce el de lo heredado. Hacia delante, ampliar promedia, reducir no lo
    mueve y cruzar al otro lado empieza en el precio del cruce.
    """
    orden = sorted((f for f in fills if _ts(f) is not None and (_num(f.get("fillSz"), 0) or 0) > 0
                    and _num(f.get("fillPx")) is not None),
                   key=lambda f: (_ts(f), str(f.get("tradeId") or "")))

    def delta(f):
        sz = _num(f.get("fillSz"))
        return sz if f.get("side") == "buy" else -sz

    # Hacia atrás: dónde empezó la posición de hoy.
    pos, inicio, previa = contratos, 0, None
    for k in range(len(orden) - 1, -1, -1):
        antes = pos - delta(orden[k])
        if abs(antes) < 1e-9 or antes * pos < 0:
            inicio, previa = k, antes
            break
        pos = antes
    completo = previa is not None
    if not completo:
        previa = pos if orden else contratos      # lo heredado, de medio desconocido

    # Hacia delante: posición y precio medio tras cada ejecución.
    pos = 0.0 if abs(previa) < 1e-9 else previa
    medio = None
    conocido = completo
    tramo: list = []
    for f in orden[inicio:]:
        sz, px, d = _num(f.get("fillSz")), _num(f.get("fillPx")), delta(f)
        nueva = pos + d
        if abs(pos) < 1e-9:
            medio = px
        elif pos * d > 0:                         # amplía: promedia
            medio = (medio * abs(pos) + px * sz) / (abs(pos) + sz) if medio is not None else None
        elif pos * nueva < 0:                     # cruza al otro lado
            medio, conocido = px, True
        pos = nueva
        tramo.append({
            "trade_id": str(f.get("tradeId") or ""),
            "date": datetime.datetime.fromtimestamp(_ts(f) / 1000, TZ_MADRID).strftime("%Y-%m-%d %H:%M"),
            "side": "compra" if d > 0 else "venta",
            "contracts": sz,
            "units": round(sz * ct_val, 10) if ct_val else None,
            "price": px,
            "notional": round(sz * ct_val * px, 2) if ct_val else None,
            "fee": _num(f.get("fee")), "fee_ccy": f.get("feeCcy"),
            "pos_after": round(abs(pos), 10),
            "avg_after": round(medio, 8) if (conocido and medio is not None and abs(pos) > 1e-9) else None,
        })
    return {"fills": tramo, "complete": completo}


def saldo_libre(cfg: dict, monedas, get=None) -> dict:
    """Unidades LIBRES de cada moneda: efectivo de la cuenta de trading más la de fondos.

    Lo que está como margen de una posición no cuenta (OKX lo da como congelado,
    fuera de `cashBal`): ese dinero ya vale lo que vale el futuro. Un fallo de
    OKX se propaga: sin saldo no se puede ajustar, y ajustar a ciegas es peor.
    """
    get = get or http_get
    libre = {}
    for m in sorted(set(monedas)):
        q = urllib.parse.urlencode({"ccy": m})
        cuenta = _datos(get, cfg, "/api/v5/account/balance?" + q)
        trading = sum(_num(d.get("cashBal"), 0.0) or 0.0
                      for fila in cuenta for d in (fila.get("details") or []) if d.get("ccy") == m)
        fondos = sum(_num(x.get("bal"), 0.0) or 0.0
                     for x in _datos(get, cfg, "/api/v5/asset/balances?" + q) if x.get("ccy") == m)
        libre[m] = round(trading + fondos, 8)
    return libre
