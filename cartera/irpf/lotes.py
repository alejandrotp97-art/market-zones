"""El FIFO fiscal: de movimientos a «hechos fiscales».

Un hecho fiscal es lo que la declaración pide, una fila por cosa ocurrida:

    transmision   cuántos títulos salieron, qué lotes se gastaron (con su
                  fecha y su coste de adquisición), el importe de la
                  transmisión neto de comisión y el resultado.
    dividendo     el bruto, la retención y el rendimiento que integra la base;
                  desde F3 también el país y la retención en origen y la
                  española por separado (ver `_desglose`).
    gasto         gasto deducible de administración y depósito (art. 26.1 a),
                  que resta del cajón de rendimientos de su año.

Por qué existe aparte de `positions.compute()`: aquella agrupa los lotes por
TICKER, que es como se lee una cartera, y la ley los agrupa por VALORES
HOMOGÉNEOS (art. 37.2 LIRPF). El mismo ISIN en dos bolsas es un solo valor:
si se adquirió primero en Stuttgart y se transmite en Xetra, lo que sale es el
lote de Stuttgart. Este módulo es el ÚNICO FIFO fiscal (decisión L4 de
odd/tasks/fiscalidad-avanzada.md); un test de identidad fija que coincide con
`compute()` cuando cada ISIN tiene un solo ticker.

Las cifras en euros siguen la regla de `compute()`: el cambio del día de cada
movimiento, por `positions.fx_lookup`. Si falta, el campo es None con su `why`
y nunca un cero.

Pérdida diferida (R7, art. 33.5 f y g; fase F2 del plan)
--------------------------------------------------------
Una pérdida no se computa si se adquieren valores homogéneos (la misma clave
de cola) dentro de la ventana: dos meses antes o después de la transmisión si
cotizan, un año si no (los fondos `0P…`, según `instrument_kind`). Cuenta lo
adquirido ANTES que sigue en el patrimonio tras la transmisión —un lote que la
propia transmisión gasta ya no está— y lo adquirido DESPUÉS, hasta el día D.

- Se difiere solo la parte de la pérdida que corresponde a los títulos
  adquiridos de nuevo (criterio de la AEAT): 40 de 100 difieren 40/100.
- Lo diferido se ata al lote adquirido y se integra cuando el FIFO llega a ese
  lote al transmitir; si se transmite en parte, la parte proporcional.
- Una misma adquisición difiere una sola pérdida; si hay varias pendientes de
  ventana, se atienden de la más antigua a la más reciente.
- Las ganancias no se difieren nunca.

Cada transmisión lleva `resultado` (el de la operación, sin tocar) y
`computable` (lo que integra su año: el resultado menos lo diferido, más lo
diferido de otras transmisiones que esta trae de vuelta).

Traspaso entre IIC (R8, art. 94; fase F4)
-----------------------------------------
No es una transmisión: no hay resultado. La salida (`traspaso_out`) gasta los
lotes del origen en orden FIFO y la entrada (`traspaso_in`, mismo
`traspaso_id`) los recibe con su fecha y su coste originales, repartidos en
proporción a las participaciones del destino, y los INSERTA en la cola del
destino en su posición por fecha original: la siguiente transmisión del
destino gasta el lote más antiguo, venga de donde venga. Lo diferido por R7
que lleva un lote viaja con él. Queda un hecho `traspaso` para el ejercicio.
"""
from __future__ import annotations

import calendar
import datetime

from ..parsing import FAR_FUTURE, LUCRATIVAS_IN, instrument_kind, ordenar_libro, symbol_isin
from ..positions import fx_lookup
from . import cripto as _cripto
from . import cuenta_fe as _cuenta
from . import lucrativas as _lucrativas
from .normativa import PARAMETROS
from .traspasos import TEXTO_TRASPASO, retencion_estimada

_EPS = 1e-9


def sumar_meses(fecha: str, meses: int) -> str:
    """`fecha` (AAAA-MM-DD) más `meses` meses, de fecha a fecha.

    Es el cómputo civil de los plazos por meses (art. 5 del Código Civil): el
    mismo día del mes de destino, y si ese día no existe, el último del mes.
    Así el 31-03 menos dos meses es el 31-01, y el 31-12 más dos el 28-02 (29
    en bisiesto). Contar 60 días daría ventanas distintas según el mes.
    """
    y, m, d = (int(x) for x in str(fecha)[:10].split("-"))
    y2, m0 = divmod(y * 12 + (m - 1) + int(meses), 12)
    ultimo = calendar.monthrange(y2, m0 + 1)[1]
    return f"{y2:04d}-{m0 + 1:02d}-{min(d, ultimo):02d}"


def _fecha_valida(fecha) -> str | None:
    try:
        return datetime.date.fromisoformat(str(fecha)[:10]).isoformat()
    except (TypeError, ValueError):
        return None


def ventana(fecha_transmision, cotiza: bool = True):
    """`(desde, hasta)` de la ventana de R7, ambos días incluidos, o None."""
    f = _fecha_valida(fecha_transmision)
    if f is None:
        return None
    n = PARAMETROS["recompra_meses_cotizado" if cotiza else "recompra_meses_no_cotizado"]
    return sumar_meses(f, -n), sumar_meses(f, n)


def dentro_de_ventana(fecha_transmision, fecha_adquisicion, cotiza: bool = True) -> bool:
    """Si una adquisición cae en la ventana de R7 de esa transmisión."""
    v, a = ventana(fecha_transmision, cotiza), _fecha_valida(fecha_adquisicion)
    return v is not None and a is not None and v[0] <= a <= v[1]


def cotiza(ticker: str, kind: str = "") -> bool:
    """Cotizado o no lo decide `instrument_kind`: un `0P…` es un fondo."""
    return instrument_kind(ticker, kind or "") != "Fondo"


def _diferir(h, lote, k, por_titulo):
    """Ata al `lote` la pérdida de `k` títulos de la transmisión `h`."""
    imp = por_titulo * k
    lote["libre"] -= k
    lote["diferidas"].append({"importe": imp, "id_origen": h["id_movimiento"],
                              "fecha_origen": h["fecha"], "hasta": h["ventana_hasta"]})
    d = h["perdida_diferida"] or {"importe": 0.0, "qty": 0.0,
                                  "hasta": h["ventana_hasta"], "lotes": []}
    d["importe"] += imp
    d["qty"] += k
    d["lotes"].append({"id_movimiento": lote["id"], "fecha": lote["fecha"],
                       "ticker": lote["ticker"], "qty": k, "importe": imp})
    h["perdida_diferida"] = d
    h["computable"] -= imp


def clave_homogenea(ticker: str) -> tuple[str, str]:
    """`(clave de la cola, homogeneidad)`: el ISIN si el símbolo lo lleva.

    Un símbolo sin ISIN reconocible (un `0P…` de Morningstar, una cripto, un
    ticker americano) conserva su propia cola: no hay forma de saber si es el
    mismo valor que otro símbolo, y juntarlos por parecido sería inventarlo.
    """
    isin = symbol_isin(ticker)
    if isin:
        return isin, "ISIN"
    return str(ticker or "").strip().upper(), "sin confirmar"


def _ano(fecha):
    try:
        return int(str(fecha)[:4]) if fecha else None
    except ValueError:
        return None


def _num_o_none(x):
    try:
        return None if x is None or x == "" else float(x)
    except (TypeError, ValueError):
        return None


def _desglose(m, fee, rate):
    """`(país, ret_origen EUR, ret_es EUR, why)` de un dividendo.

    Lo apuntado antes de F3 solo tiene `fee`, la retención TOTAL: no se sabe
    qué parte cobró el país de origen y qué parte España, y repartirla sería
    inventar el dato que decide la deducción del art. 80. Queda None con su
    `why`. La única excepción es un dividendo español (país ES): ahí no hay
    impuesto extranjero, así que toda la retención es española.
    """
    pais = (str(m.get("div_pais") or "").strip().upper()) or None
    ro, re_ = _num_o_none(m.get("ret_origen")), _num_o_none(m.get("ret_es"))
    if ro is None and re_ is None and pais == "ES":
        ro, re_ = 0.0, fee
    why = None
    if ro is None and re_ is None:
        why = "retención total sin desglosar entre origen y España"
    elif ro is None:
        why = "falta la retención en origen"
    elif re_ is None:
        why = "falta la retención española"
    return (pais, None if ro is None else ro * rate, None if re_ is None else re_ * rate, why)


def hechos_fiscales(movs, market) -> list[dict]:
    """Recorre el libro en orden y devuelve los hechos fiscales, en ese orden.

    `movs` son los mismos diccionarios que recibe `positions.compute()`, y
    `market` el mismo puerto de datos de mercado.
    """
    tickers = {m["ticker"] for m in movs}
    market.warm(tickers)
    ccy, fx_on = fx_lookup(market, tickers)
    eur = _cripto.euros_por(market)

    colas: dict[str, list[dict]] = {}
    # Pérdidas con parte sin cubrir y la ventana aún abierta hacia delante.
    abiertas: dict[str, list[dict]] = {}
    hechos: list[dict] = []
    # Lotes en tránsito de un traspaso, por `traspaso_id`.
    transito: dict = {}
    # El mismo orden que `compute()` (`ordenar_libro`): sin fecha al final, a
    # igualdad de fecha por id, y la entrada de un traspaso tras su salida. Si
    # el orden difiriera, el lote «más antiguo» también.
    for m in ordenar_libro(movs):
        t = m["ticker"]
        clave, homog = clave_homogenea(t)
        q = float(m["quantity"] or 0.0)
        px = float(m["price"] or 0.0)
        fee = float(m["fee"] or 0.0)
        fecha = m["date"] or ""
        rate = fx_on(ccy.get(t), fecha)
        # Cripto (F5): la cola es la de la MONEDA, no la del par, y un par se
        # valora por los euros de su moneda de pago (`cripto.interpretar`).
        cr = _cripto.interpretar(m, eur) if _cripto.es_cripto(m) else None
        if cr is not None:
            clave, homog = cr["base"], _cripto.HOMOGENEIDAD
            if cr["quote"] is not None:
                rate = cr["rate"]
        # Cuenta Financia Europa (F7, art. 95 ter.5): lo de dentro no es
        # homogéneo con lo de fuera, así que lleva su propia cola.
        dentro = _cuenta.es_de_la_cuenta(m)
        if dentro:
            clave = _cuenta.clave_en_cuenta(clave)
        base = {"fecha": fecha or None, "ano": _ano(fecha), "clave": clave,
                "ticker": t, "homogeneidad": homog, "id_movimiento": m["id"]}
        if dentro:
            base["cuenta"] = _cuenta.CUENTA

        if m["side"] == "gasto":
            # Convenio del libro: cantidad 0 y el importe en `price`, en la
            # divisa del valor. Con cantidad 0 ningún cálculo de títulos (las
            # alertas, los pesos por país) lo puede leer como una venta.
            hechos.append({**base, "tipo": "gasto", "homogeneidad": None,
                           "importe": None if rate is None else px * rate,
                           "nota": m.get("note") or None,
                           "why": None if rate is not None else
                           "sin tipo de cambio en la fecha del gasto"})
            continue

        if m["side"] == "div":
            # En un dividendo `fee` es la retención TOTAL (ver positions.py).
            # Es un pago a cuenta, no un gasto deducible: el rendimiento que
            # integra la base es el BRUTO. Los gastos deducibles (art. 26.1.a)
            # son hechos `gasto` aparte; `gastos` se queda en 0 por forma.
            if rate is None:
                pais = (str(m.get("div_pais") or "").strip().upper()) or None
                hechos.append({**base, "tipo": "dividendo", "bruto": None,
                               "retencion": None, "gastos": 0.0,
                               "rendimiento": None, "cobrado": None, "pais": pais,
                               "ret_origen": None, "ret_es": None,
                               "why_desglose": None,
                               "why": "sin tipo de cambio en la fecha del cobro"})
            else:
                bruto, ret = q * px * rate, fee * rate
                pais, ro, re_, why_d = _desglose(m, fee, rate)
                hechos.append({**base, "tipo": "dividendo", "bruto": bruto,
                               "retencion": ret, "gastos": 0.0,
                               "rendimiento": bruto, "cobrado": bruto - ret,
                               "pais": pais, "ret_origen": ro, "ret_es": re_,
                               "why_desglose": why_d, "why": None})
            continue

        cola = colas.setdefault(clave, [])
        side = m["side"]
        if side in LUCRATIVAS_IN:
            # Herencia o donación recibida (R14): una adquisición al valor del
            # ISD con la fecha del acto. Sigue por la rama de la adquisición,
            # que crea el lote y, como cualquier adquisición, puede diferir una
            # pérdida anterior (R7, supuesto en `lucrativas.SUPUESTOS`).
            hechos.append(_lucrativas.adquisicion(base, m, q, px, fee, rate))
            side = "buy"
        if side == "liberadas":
            hechos.append(_lucrativas.repartir_liberadas(cola, base, q))
            continue
        if side == "venta_derechos":
            hechos.append(_lucrativas.venta_derechos(base, q, px, fee, rate, m.get("kind")))
            continue
        if side == "donacion":
            h = _transmitir(cola, base, q, px, fee, rate, m.get("kind"), abiertas,
                            r7=False, why_rate=cr and cr["why"])
            _lucrativas.donar(h)
            hechos.append(h)
            continue
        if m["side"] == "recompensa":
            # Staking o airdrop: se adquiere al valor de mercado del día de la
            # recepción, que es su coste. El ingreso va aparte, sin cajón,
            # hasta que se confirme su clasificación (plan §6.1).
            imp = None if rate is None else q * px * rate
            cola.append(_lote(q, None if rate is None else px * rate, fecha, t, m["id"]))
            hechos.append({**base, "tipo": "recompensa", "qty": q, "importe": imp,
                           "clasificacion": _cripto.CLASIFICACION,
                           "why": None if imp is not None else
                           ((cr and cr["why"]) or "sin tipo de cambio en la fecha de la recompensa")})
            continue
        if m["side"] == "buy" and cr is not None and cr["permuta"]:
            # Permuta (R12): se transmiten qty·precio unidades de la moneda de
            # pago, con la comisión como gasto de esa transmisión, y la moneda
            # recibida nace al mismo valor en euros, sin la comisión.
            qb = dict(base, clave=cr["quote"])
            h = _transmitir(colas.setdefault(cr["quote"], []), qb, q * px, 1.0, fee, rate,
                            m.get("kind"), abiertas, r7=False, why_rate=cr["why"])
            h["permuta"] = _info_permuta(cr["quote"], q * px, cr["base"], q, q * px, rate)
            hechos.append(h)
            cola.append(_lote(q, None if rate is None else px * rate, fecha, t, m["id"]))
            continue
        if m["side"] == "traspaso_out":
            _salida_traspaso(m, cola, base, q, transito, hechos)
            continue
        if m["side"] == "traspaso_in":
            _entrada_traspaso(m, cola, q, fecha, transito)
            continue
        if side == "buy":
            # Coste UNITARIO con la comisión dentro (art. 35.1.b). Sin cambio,
            # el lote existe igual —los títulos sí se tienen— pero su coste en
            # euros es None, y cualquier transmisión que lo gaste lo hereda.
            unit = ((q * px + fee) * rate / q) if (rate is not None and q > 1e-12) else (
                0.0 if rate is not None else None)
            lote = {"qty": q, "unit": unit, "fecha": fecha or None, "ticker": t,
                    "id": m["id"], "libre": q, "diferidas": [], "origen": m["side"]}
            cola.append(lote)
            f = _fecha_valida(fecha)
            pend = abiertas.get(clave, [])
            if f is not None:
                pend[:] = [p for p in pend if p["hasta"] >= f and p["qty"] > _EPS]
                for p in pend:
                    k = min(p["qty"], lote["libre"])
                    if k > _EPS:
                        _diferir(p["hecho"], lote, k, p["por_titulo"])
                        p["qty"] -= k
            continue

        h = _transmitir(cola, base, q, px, fee, rate, m.get("kind"), abiertas,
                        r7=cr is None and not dentro, why_rate=cr and cr["why"])
        if dentro:
            # 95 ter.3: el resultado se conoce, pero no integra la base hasta
            # una disposición, que lo mide por el valor liquidativo y no por
            # la suma de estas transmisiones (`cuenta_fe.calcular`).
            h["tipo"], h["retencion_estimada"] = "transmision_cuenta", None
        hechos.append(h)
        if cr is not None and cr["permuta"]:
            # Lo recibido a cambio: qty·precio unidades de la moneda de pago, a
            # su valor en euros del día.
            h["permuta"] = _info_permuta(cr["base"], q, cr["quote"], q * px, q * px, rate)
            colas.setdefault(cr["quote"], []).append(
                _lote(q * px, rate, fecha, t, m["id"]))
    for t in transito.values():
        t["hecho"]["why"] = t["hecho"]["why"] or "traspaso sin entrada enlazada"
    return hechos


def _lote(qty, unit, fecha, ticker, id_):
    return {"qty": qty, "unit": unit, "fecha": fecha or None, "ticker": ticker,
            "id": id_, "libre": qty, "diferidas": []}


def _info_permuta(entregado, qty_e, recibido, qty_r, valor_q, rate):
    """Las dos patas de la permuta (R12), con su valor en euros o None."""
    return {"entregado": entregado, "qty_entregada": qty_e, "recibido": recibido,
            "qty_recibida": qty_r, "valor": None if rate is None else valor_q * rate}


def _transmitir(cola, base, q, px, fee, rate, kind, abiertas, r7=True, why_rate=None):
    """Una transmisión: gasta lotes de `cola` en orden FIFO y devuelve el hecho.

    `r7=False` no aplica la pérdida diferida (R7): así va la cripto, porque
    la aplicación del art. 33.5 a criptomonedas no tiene doctrina verificada
    (plan §6.3). `why_rate` sustituye al motivo genérico cuando falta el cambio.
    """
    t, fecha, clave = base["ticker"], base["fecha"] or "", base["clave"]
    # Transmisión. Igual que en `compute()`: nunca más títulos de los que
    # hay; lo que sobra se apunta como sobrevendido, que es un error de
    # datos y deja el resultado sin calcular.
    held = sum(l["qty"] for l in cola)
    sell = min(q, held) if held > _EPS else 0.0
    gastados, coste, sin_coste, integradas = [], 0.0, False, []
    left = sell
    while left > 1e-12 and cola:
        lote = cola[0]
        take = min(left, lote["qty"])
        if lote["unit"] is None:
            sin_coste = True
        else:
            coste += take * lote["unit"]
        gastados.append({"qty": take, "fecha": lote["fecha"], "ticker": lote["ticker"],
                         "coste": (None if lote["unit"] is None else take * lote["unit"]),
                         "origen": lote.get("origen"),
                         # Si del lote quedan títulos en la cola tras esta
                         # transmisión: el simulador lo enseña como «(parte)».
                         "parcial": take < lote["qty"] - 1e-12})
        # Lo diferido viaja con el lote: sale en la proporción de títulos
        # que salen de él.
        frac = take / lote["qty"]
        for e in lote["diferidas"]:
            parte = e["importe"] * frac
            e["importe"] -= parte
            integradas.append({"importe": parte, "qty": take,
                               "id_origen": e["id_origen"],
                               "fecha_origen": e["fecha_origen"],
                               "lote": {"id_movimiento": lote["id"],
                                        "fecha": lote["fecha"],
                                        "ticker": lote["ticker"]}})
        lote["qty"] -= take
        lote["libre"] = min(lote["libre"], lote["qty"])
        left -= take
        if lote["qty"] <= 1e-12:
            cola.pop(0)

    importe = (sell * px - fee) * rate if rate is not None else None
    sobrevendido = q - sell
    why = ("transmisión sin títulos suficientes en el libro" if sobrevendido > _EPS else
           (why_rate or "sin tipo de cambio en la fecha de la transmisión")
           if rate is None else
           "un lote sin tipo de cambio en su fecha de adquisición" if sin_coste else None)
    coste_out = None if (sin_coste or sobrevendido > _EPS) else coste
    resultado = (importe - coste_out) if (why is None) else None
    integrado = sum(i["importe"] for i in integradas)
    h = {**base, "tipo": "transmision", "qty": sell,
         "sobrevendido": sobrevendido, "lotes": gastados,
         "coste": coste_out, "importe": importe, "resultado": resultado,
         "computable": None if resultado is None else resultado + integrado,
         "perdida_diferida": None, "perdida_integrada": integradas,
         "ventana_hasta": None, "why": why,
         "retencion_estimada": retencion_estimada(t, kind, resultado)}
    v = ventana(fecha, cotiza(t, kind)) if (
        r7 and resultado is not None and resultado < -_EPS and sell > _EPS) else None
    if v is not None:
        h["ventana_hasta"] = v[1]
        por_titulo, falta = resultado / sell, sell
        # Hacia atrás: lo adquirido en la ventana que sigue en la cola.
        for lote in cola:
            if falta <= _EPS:
                break
            if lote["fecha"] and v[0] <= lote["fecha"][:10] and lote["libre"] > _EPS:
                k = min(falta, lote["libre"])
                _diferir(h, lote, k, por_titulo)
                falta -= k
        if falta > _EPS:
            abiertas.setdefault(clave, []).append(
                {"hecho": h, "qty": falta, "por_titulo": por_titulo, "hasta": v[1]})
    return h


def _salida_traspaso(m, cola, base, q, transito, hechos):
    """Gasta del origen, en orden FIFO, los lotes que el traspaso se lleva.

    Un lote gastado a medias se parte: la parte que se va lleva su fracción de
    lo diferido (R7) y la que se queda, el resto. `libre` (lo que aún puede
    absorber una pérdida diferida) se reparte con la misma regla que en una
    transmisión: lo ocupado sale primero.
    """
    held = sum(l["qty"] for l in cola)
    sell = min(q, held) if held > _EPS else 0.0
    piezas, left = [], sell
    while left > 1e-12 and cola:
        lote = cola[0]
        take = min(left, lote["qty"])
        frac = take / lote["qty"]
        van = []
        for e in lote["diferidas"]:
            parte = e["importe"] * frac
            e["importe"] -= parte
            van.append({**e, "importe": parte})
        resto = lote["qty"] - take
        libre_queda = min(lote["libre"], resto)
        piezas.append({"qty": take, "unit": lote["unit"], "fecha": lote["fecha"],
                       "ticker": lote["ticker"], "id": lote["id"],
                       "libre": lote["libre"] - libre_queda, "diferidas": van})
        lote["qty"], lote["libre"] = resto, libre_queda
        left -= take
        if lote["qty"] <= 1e-12:
            cola.pop(0)
    sin_coste = any(p["unit"] is None for p in piezas)
    falta = q - sell
    h = {**base, "tipo": "traspaso", "traspaso_id": m.get("traspaso_id"),
         "origen": m["ticker"], "destino": None, "clave_destino": None,
         "qty_origen": sell, "qty_destino": None,
         "coste": None if (sin_coste or falta > _EPS) else sum(p["qty"] * p["unit"] for p in piezas),
         "lotes": [{"qty": p["qty"], "fecha": p["fecha"], "ticker": p["ticker"],
                    "coste": None if p["unit"] is None else p["qty"] * p["unit"]}
                   for p in piezas],
         "antiguedad": min((p["fecha"] for p in piezas if p["fecha"]), default=None),
         "retencion_estimada": {"importe": 0.0, "texto": TEXTO_TRASPASO, "etiqueta": None},
         "why": ("traspaso de más participaciones de las que hay en el libro" if falta > _EPS
                 else "un lote sin tipo de cambio en su fecha de adquisición" if sin_coste
                 else None)}
    hechos.append(h)
    if m.get("traspaso_id"):
        transito[m["traspaso_id"]] = {"piezas": piezas, "qty": sell, "hecho": h}
    elif h["why"] is None:
        h["why"] = "traspaso sin entrada enlazada"


def _entrada_traspaso(m, cola, q, fecha, transito):
    """Recibe los lotes del origen en su posición por fecha original."""
    t = transito.pop(m.get("traspaso_id"), None) if m.get("traspaso_id") else None
    if t is None or t["qty"] <= _EPS:
        # Sin salida enlazada las participaciones existen, pero su coste no se
        # sabe: el lote va sin coste y cualquier transmisión que lo gaste
        # queda sin resultado, con su `why`, en vez de inventarlo.
        _insertar(cola, {"qty": q, "unit": None, "fecha": fecha or None, "ticker": m["ticker"],
                         "id": m["id"], "libre": 0.0, "diferidas": []})
        return
    r = q / t["qty"]
    for p in t["piezas"]:
        _insertar(cola, {**p, "qty": p["qty"] * r, "libre": p["libre"] * r,
                         "unit": None if p["unit"] is None else p["unit"] / r})
    h = t["hecho"]
    h["destino"], h["qty_destino"] = m["ticker"], q
    h["clave_destino"] = clave_homogenea(m["ticker"])[0]


def _insertar(cola, lote):
    """Inserta por (fecha original, id): ni al final ni reordenando lo demás."""
    k = (lote["fecha"] or FAR_FUTURE, lote["id"])
    i = 0
    while i < len(cola) and (cola[i]["fecha"] or FAR_FUTURE, cola[i]["id"]) <= k:
        i += 1
    cola.insert(i, lote)


def publicar(h: dict) -> dict:
    """El hecho listo para la API: euros a dos decimales, títulos a seis.

    El redondeo va al FINAL y solo aquí: los saldos del ejercicio se suman con
    los valores sin redondear, y redondear antes acumularía céntimos de error.
    """
    def r(x, d=2):
        return None if x is None else round(x, d)

    out = {k: v for k, v in h.items() if k != "lotes"}
    for k in ("coste", "importe", "resultado", "computable", "bruto", "retencion",
              "gastos", "rendimiento", "cobrado", "ret_origen", "ret_es"):
        if k in out:
            out[k] = r(out[k])
    if out.get("retencion_estimada"):
        out["retencion_estimada"] = {**out["retencion_estimada"],
                                     "importe": r(out["retencion_estimada"]["importe"])}
    for k in ("qty", "sobrevendido", "qty_origen", "qty_destino"):
        if k in out:
            out[k] = r(out[k], 6)
    if "lotes" in h:
        out["lotes"] = [{**l, "qty": r(l["qty"], 6), "coste": r(l["coste"])}
                        for l in h["lotes"]]
    if h.get("donacion"):
        dn = h["donacion"]
        out["donacion"] = {**dn, "perdida_no_computable": r(dn["perdida_no_computable"]),
                           "lotes": [{k: (r(v, 6) if k == "qty" else r(v) if k in (
                               "coste", "valor", "resultado", "computable") else v)
                               for k, v in x.items()} for x in dn["lotes"]]}
    for k in ("valor", "gastos_adquisicion"):
        if k in out and isinstance(out[k], float):
            out[k] = r(out[k])
    d = h.get("perdida_diferida")
    if d:
        out["perdida_diferida"] = {
            **d, "importe": r(d["importe"]), "qty": r(d["qty"], 6),
            "lotes": [{**l, "qty": r(l["qty"], 6), "importe": r(l["importe"])}
                      for l in d["lotes"]]}
    if "perdida_integrada" in h:
        out["perdida_integrada"] = [{**i, "importe": r(i["importe"]), "qty": r(i["qty"], 6)}
                                    for i in h["perdida_integrada"]]
    return out
