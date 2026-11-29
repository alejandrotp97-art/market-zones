"""«Qué pasaría si se transmite X», sobre el ejercicio completo (fase F8).

El simulador NO tiene aritmética propia. Añade la transmisión hipotética al
libro como un movimiento más y pasa los dos libros —sin ella y con ella— por el
mismo camino que el ejercicio real: `hechos_fiscales` (el único FIFO fiscal,
por ISIN) y `ejercicio` (cajones, 25 %, arrastre, cuota y deducción por doble
imposición). Lo que enseña es la DIFERENCIA entre los dos ejercicios.

Así una regla nueva del motor llega sola al simulador, y el simulador no puede
discrepar del ejercicio: es el mismo cálculo con una fila más. Una segunda
copia de la regla (como el antiguo `fiscal.simulate_sale`, que iba lote a lote
sin ver los cajones ni los saldos) acaba diciendo una cosa distinta.

Lo EXACTO (lotes, resultado, cajones, compensación, arrastre) sale del libro y
de los saldos apuntados; lo ESTIMADO (base liquidable, cuota, deducción) va
bajo `estimacion` con su etiqueta. Un dato que falta es None con su `why`.

Los textos describen qué cambiaría; no eligen ni ordenan escenarios (plan §3.3).
"""
from __future__ import annotations

from .ejercicio import CAJONES, ETIQUETA_ESTIMACION
from .ejercicio import ejercicio as _ejercicio
from .lotes import hechos_fiscales, publicar

_EPS = 1e-9
ETIQUETA_EXACTO = "exacto: sale del libro y de los saldos apuntados"
TEXTO_CRIPTO = ("sin retención: la transmisión de criptomonedas no está sometida a "
                "retención a cuenta")
SIN_R7_CRIPTO = ("El art. 33.5 no se aplica aquí a criptomonedas: no hay doctrina "
                 "verificada (plan §6.3).")


def _r(x):
    return None if x is None else round(x, 2)


def _eur(x):
    """1234.5 → «1.234,50»."""
    return f"{x:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def _par(a, b):
    """Antes, después y diferencia; sin uno de los dos, no hay diferencia."""
    return {"antes": _r(a), "despues": _r(b),
            "diferencia": None if a is None or b is None else _r(b - a)}


def _nuevo_id(movs):
    ids = [m["id"] for m in movs if isinstance(m.get("id"), int)]
    # El mayor id: a igualdad de fecha, `ordenar_libro` la deja la última.
    return max(ids, default=0) + 1


def hecho_externo(ano, importe):
    """Una ganancia del año fuera de este libro, como un hecho más.

    Entra en el cajón de ganancias del año igual que una transmisión del
    libro, para que el ejercicio la integre con las mismas reglas.
    """
    return {"tipo": "transmision", "ano": int(ano), "fecha": f"{int(ano)}-01-01",
            "clave": "fuera del libro", "ticker": None, "homogeneidad": None,
            "id_movimiento": None, "qty": 0.0, "sobrevendido": 0.0, "lotes": [],
            "coste": None, "importe": None, "resultado": float(importe),
            "computable": float(importe), "perdida_diferida": None,
            "perdida_integrada": [], "ventana_hasta": None, "why": None,
            "retencion_estimada": None}


def _hipotetico(movs, ticker, qty, price, fee, fecha, kind):
    ref = next((m for m in movs if m["ticker"] == ticker), {})
    return {"id": _nuevo_id(movs), "date": fecha, "ticker": ticker, "side": "sell",
            "quantity": float(qty), "price": float(price), "fee": float(fee or 0.0),
            "name": ref.get("name") or "", "note": None,
            "kind": kind if kind is not None else (ref.get("kind") or "")}


def _correr(movs, market, hyp, extra):
    h = hechos_fiscales([*movs, hyp], market) + list(extra)
    t = next(x for x in h if x.get("id_movimiento") == hyp["id"]
             and x["tipo"] in ("transmision", "transmision_cuenta"))
    return h, t


def simular(movs, market, *, ticker, qty, price, hoy, fee=0.0, fecha=None, saldos=(),
            extra=(), kind=None, antes=None):
    """La transmisión hipotética de `qty` títulos de `ticker` a `price` (divisa
    nativa) el día `fecha` (por defecto `hoy`), contra el ejercicio de ese año.

    `saldos`: los saldos negativos apuntados (como en `ejercicio`). `extra`:
    hechos que no salen del libro (disposiciones de la Cuenta Financia Europa,
    ganancias de fuera, ver `hecho_externo`). `antes`: los hechos del libro sin
    la operación, si ya se calcularon. Si se piden más títulos de los que hay,
    se simula sobre los que hay y `faltan` lo dice.
    """
    fecha = str(fecha or hoy)[:10]
    ano = int(fecha[:4])
    if antes is None:
        antes = hechos_fiscales(movs, market) + list(extra)
    hyp = _hipotetico(movs, ticker, qty, price, fee, fecha, kind)
    despues, t = _correr(movs, market, hyp, extra)
    faltan = t["sobrevendido"]
    if faltan > _EPS and t["qty"] > _EPS:
        hyp["quantity"] = t["qty"]
        despues, t = _correr(movs, market, hyp, extra)
    e0 = _ejercicio(antes, ano, saldos, hoy=hoy)
    e1 = _ejercicio(despues, ano, saldos, hoy=hoy)
    return _salida(fecha, ano, t, e0, e1, faltan)


def comparar(movs, market, *, fechas, ticker, qty, price, hoy, **kw):
    """La misma operación en varias fechas, lado a lado. Sin segunda fecha, la
    segunda es el 1 de enero del ejercicio siguiente a la primera."""
    fechas = [str(f)[:10] for f in fechas if f] or [str(hoy)[:10]]
    if len(fechas) == 1:
        fechas.append(f"{int(fechas[0][:4]) + 1}-01-01")
    antes = hechos_fiscales(movs, market) + list(kw.get("extra", ()))
    esc = [simular(movs, market, ticker=ticker, qty=qty, price=price, hoy=hoy, fecha=f,
                   antes=antes, **kw) for f in fechas]
    return {"escenarios": esc, "diferencias": diferencias(esc)}


# ── salida ────────────────────────────────────────────────────────────────
def _por_clave(filas, clave, campo):
    out = {}
    for f in filas:
        k = tuple(f[c] for c in clave)
        out[k] = out.get(k, 0.0) + (f[campo] or 0.0)
    return out


def _cruce(f0, f1, clave, campo, extra=None):
    a, b = _por_clave(f0, clave, campo), _por_clave(f1, clave, campo)
    filas = []
    for k in sorted(set(a) | set(b), key=lambda k: tuple(str(x) for x in k)):
        fila = dict(zip(clave, k, strict=True)) | _par(a.get(k, 0.0), b.get(k, 0.0))
        if extra:
            fila |= extra(k)
        filas.append(fila)
    return filas


def _retencion(t):
    if t.get("homogeneidad") == "criptomoneda":
        return {"importe": 0.0, "texto": TEXTO_CRIPTO, "etiqueta": "estimación", "why": None}
    r = t.get("retencion_estimada")
    if r is None:
        return {"importe": None, "texto": None, "etiqueta": "estimación",
                "why": "la retención de este tipo de valor no está modelada"}
    imp = r["importe"]
    return {**r, "importe": _r(imp),
            "why": None if imp is not None else "sin resultado no hay retención estimable"}


def _ventana(t, pub):
    res, hasta = t.get("resultado"), t.get("ventana_hasta")
    d = pub.get("perdida_diferida")
    textos = []
    if res is not None and res < -_EPS:
        if t.get("homogeneidad") == "criptomoneda":
            textos.append(SIN_R7_CRIPTO)
        if d:
            textos.append(f"Con los valores homogéneos ya apuntados dentro de la ventana, "
                          f"{_eur(-d['importe'])} € de la pérdida quedarían diferidos y se "
                          "integrarían al transmitir esos lotes.")
        if hasta:
            textos.append(f"Una adquisición de valores homogéneos hasta el {hasta}, incluido, "
                          "diferiría la parte de la pérdida que hoy es computable.")
    elif res is not None:
        textos.append("Una ganancia no se difiere por adquirir valores homogéneos.")
    return {"hasta": hasta, "diferida": d, "computable": _r(t.get("computable")),
            "textos": textos}


def _pendientes(e):
    return e["arrastre"]["pendientes"]


def _salida(fecha, ano, t, e0, e1, faltan):
    pub = publicar(t)
    x0, x1 = e0["exacto"], e1["exacto"]
    s0, s1 = e0["estimacion"], e1["estimacion"]
    caduca = {p["ano_origen"]: p["caduca"] for p in [*_pendientes(e0), *_pendientes(e1)]}
    cuota = {k: _par((s0["cuota"] or {}).get(k), (s1["cuota"] or {}).get(k))
             for k in ("estatal", "autonomica", "total")}
    return {
        "fecha": fecha, "ano": ano, "completo": e1["completo"],
        "exacto": {
            "etiqueta": ETIQUETA_EXACTO,
            "clave": t["clave"], "ticker": t["ticker"], "homogeneidad": t["homogeneidad"],
            "qty": pub["qty"], "faltan": round(faltan, 6), "importe": pub["importe"],
            "coste": pub["coste"], "resultado": pub["resultado"],
            "computable": pub["computable"], "why": t["why"],
            "lotes": pub["lotes"], "permuta": pub.get("permuta"),
            "perdida_integrada": pub["perdida_integrada"],
            "cajones": {c: _par(x0[c]["saldo"], x1[c]["saldo"]) for c in CAJONES},
        },
        "compensacion": {k: _par(e0["compensacion"][k], e1["compensacion"][k])
                         for k in ("rendimientos_contra_ganancias",
                                   "ganancias_contra_rendimientos")}
        | {"limite": e1["compensacion"]["limite"]},
        "arrastre": {
            "aplicado": _cruce(e0["arrastre"]["aplicado"], e1["arrastre"]["aplicado"],
                               ("ano_origen", "cajon", "contra"), "importe"),
            "generado": _cruce(e0["arrastre"]["generado"], e1["arrastre"]["generado"],
                               ("cajon",), "importe"),
            "pendientes": _cruce(_pendientes(e0), _pendientes(e1), ("ano_origen", "cajon"),
                                 "restante", extra=lambda k: {"caduca": caduca.get(k[0])}),
            "caduca_al_cierre": {"antes": e0["arrastre"]["caduca_este_ano"],
                                 "despues": e1["arrastre"]["caduca_este_ano"]},
        },
        "ventana_homogeneos": _ventana(t, pub),
        "retencion": _retencion(t),
        "estimacion": {
            "etiqueta": ETIQUETA_ESTIMACION,
            "base_liquidable": {k: _par(s0["base_liquidable"][k], s1["base_liquidable"][k])
                                for k in ("rendimientos", "ganancias", "total")},
            "cuota": cuota,
            "deduccion_doble_imposicion": _par(s0.get("deduccion_doble_imposicion"),
                                               s1.get("deduccion_doble_imposicion")),
            "cuota_tras_deduccion": _par(s0.get("cuota_tras_deduccion"),
                                         s1.get("cuota_tras_deduccion")),
            "resultado_ahorro": _par(s0.get("resultado_ahorro"), s1.get("resultado_ahorro")),
            "why": s1["why"] or s0["why"],
        },
        "avisos": [a for a in e1["avisos"] if a not in e0["avisos"]],
    }


# ── comparación ───────────────────────────────────────────────────────────
def diferencias(esc):
    """Qué cambia entre escenarios, en frases. Describe; no elige ninguno."""
    if len(esc) < 2:
        return []
    out = []
    a, b = esc[0], esc[1]
    fa, fb = a["fecha"], b["fecha"]
    ca = a["estimacion"]["cuota"]["total"]["diferencia"]
    cb = b["estimacion"]["cuota"]["total"]["diferencia"]
    if ca is not None and cb is not None:
        if abs(ca - cb) > 0.005:
            out.append(f"La cuota estimada varía {_eur(ca)} € con la operación el {fa} y "
                       f"{_eur(cb)} € el {fb}: difieren en {_eur(abs(ca - cb))} €.")
        else:
            out.append("La variación de la cuota estimada coincide en los dos escenarios.")
    for e in (a, b):
        if e["estimacion"]["cuota"]["total"]["diferencia"] is None:
            out.append(f"Con la operación el {e['fecha']}, la variación de la cuota estimada "
                       f"no se puede calcular: {e['estimacion']['why'] or 'falta un dato'}.")
    if b["ano"] > a["ano"]:
        for c in a["arrastre"]["caduca_al_cierre"]["antes"]:
            if (c["importe"] or 0) > 0.005:
                out.append(f"El saldo negativo de {c['ano_origen']} ({c['cajon']}) caduca al "
                           f"cierre del ejercicio {a['ano']}: en el escenario del {fb} ya no "
                           "está disponible.")
    ua = sum(x["diferencia"] or 0 for x in a["arrastre"]["aplicado"])
    ub = sum(x["diferencia"] or 0 for x in b["arrastre"]["aplicado"])
    if abs(ua - ub) > 0.005:
        out.append(f"La operación aplica {_eur(ua)} € de saldos pendientes el {fa} y "
                   f"{_eur(ub)} € el {fb}.")
    ha, hb = a["ventana_homogeneos"]["hasta"], b["ventana_homogeneos"]["hasta"]
    if ha and hb and ha != hb:
        out.append(f"La ventana de valores homogéneos llega hasta el {ha} en un escenario y "
                   f"hasta el {hb} en el otro.")
    return out
