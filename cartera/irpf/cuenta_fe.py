"""Cuenta de Ahorro e Inversión Financia Europa (R17, fase F7 del plan).

Texto leído en el BOE, no en un resumen: art. 95 ter LIRPF, añadido por el
art. 6.2.5 del Real Decreto-ley 29/2026, de 6 de octubre (BOE-A-2026-20823),
en vigor el 08/10/2026. Convalidado por Resolución de 12 de noviembre de 2026
del Congreso (BOE-A-2026-23755, BOE de 13/11/2026). El mismo texto lo trajo
antes el RDL 26/2026, derogado (BOE-A-2026-20526).

Lo que se aplica aquí, con sus palabras:

- 95 ter.1 f): «El importe de las aportaciones pendientes de recuperación
  [...] no podrá exceder de 150.000 euros», y se minora «en la parte de las
  disposiciones totales o parciales que corresponda a aportaciones
  recuperadas».
- 95 ter.2: el valor liquidativo es «el valor de mercado de los activos
  integrados en la misma, incrementado en el importe del efectivo».
- 95 ter.3: las ganancias o pérdidas de dentro no se integran «hasta el
  momento en que se efectúe una disposición total o parcial de la cuenta», y
  entonces van a la base del ahorro (art. 49.1 b) de ese período:
    a) total: «la diferencia entre el valor liquidativo de la cuenta en la
       fecha de la disposición y el importe de las aportaciones pendientes de
       recuperación»;
    b) parcial: «Ganancia o pérdida = importe dispuesto × (Valor liquidativo −
       Aportaciones pendientes de recuperación) / Valor liquidativo» (fórmula
       en imagen en el BOE), y lo recuperado es el importe dispuesto por la
       proporción aportaciones pendientes / valor liquidativo;
    c) la pérdida de una parcial «no se integrará [...] con ocasión de dicha
       disposición»: minora las ganancias de las disposiciones siguientes, y lo
       que quede se integra en la disposición total.
- 95 ter.4: se excluye de gravamen la ganancia «en la parte proporcionalmente
  atribuible a aportaciones que hubieran permanecido en la cuenta durante más
  de cinco años»: a) «El 100 por ciento [...] hasta alcanzar una cuantía máxima
  total de 10.000 euros por contribuyente», b) «El 20 por ciento de la parte
  restante». Las recuperadas «son las aportaciones más antiguas», y antes se
  aplica la letra c) del apartado 3.
- 95 ter.5: los valores de dentro «no se considerarán homogéneos» con los de
  fuera, «a los solos efectos de lo previsto en el artículo 37.2».
- 95 ter.6: no se aplica el régimen de traspasos del art. 94.1 a) dentro.
- 95 ter.7: los rendimientos del art. 25.1 (dividendos) «no se considerarán
  integrados en la misma y tributarán conforme a las normas de esta ley».

Representación (decisión de T8): las aportaciones y disposiciones son DINERO,
no títulos, y la disposición necesita el valor liquidativo del día, que no es
un dato de ningún movimiento. Por eso viven en su propia tabla
(`irpf_cuenta_fe`) y no como lados nuevos de `movements`: así ni `compute()`,
ni las alertas, ni la rentabilidad, ni la exportación aprenden dos lados que
no mueven títulos. Los valores de dentro sí son movimientos corrientes con
`cuenta = 'CAIFE'`, y el FIFO fiscal les da una cola propia.
"""
from __future__ import annotations

import datetime

CUENTA = "CAIFE"
LIMITE_APORTACIONES = 150_000.0
EXENCION_TOTAL_MAX = 10_000.0
EXENCION_RESTO = 0.20
MESES_ANTIGUEDAD = 60
FUENTE = "art. 95 ter LIRPF (RDL 29/2026, BOE-A-2026-20823)"
CONVALIDACION = {"estado": "convalidado", "boe": "BOE-A-2026-23755",
                 "fecha": "2026-11-13",
                 "texto": "Convalidado por el Congreso (Resolución de 12-11-2026)."}
# Lados de `movements` que pueden ir dentro de la cuenta. Un traspaso no (95
# ter.6); un gasto, una donación o una herencia tampoco tienen regla aquí.
LADOS_DENTRO = ("buy", "sell", "div")
_EPS = 1e-6

LAGUNAS = (
    "La DF 11ª.3 a) del RDL 29/2026 impide contratar la cuenta hasta la orden "
    "ministerial que desarrolle el art. 95 ter.10 (información de las entidades): "
    "sin ese desarrollo reglamentario no hay modelo informativo con el que contrastar.",
    "Movilización a otra entidad (95 ter.1 c) y art. 347 Ley 6/2023): sin modelar.",
    "Fallecimiento o pérdida de la residencia (95 ter.8) e incumplimiento de "
    "requisitos (95 ter.9): sin modelar.",
    "Reducciones de capital y prima de emisión dentro de la cuenta (95 ter.7, "
    "segundo párrafo): sin modelar.",
    "Cuenta Financia Europa Reinversión (DA 66ª): fuera de alcance.",
)
SUPUESTOS = (
    "El valor liquidativo de cada disposición lo apunta la persona (lo certifica la "
    "entidad): el libro no lo calcula, porque incluye efectivo y gastos que no ve.",
    "La parte «atribuible a aportaciones de más de cinco años» es la proporción de lo "
    "recuperado en esa disposición que corresponde a aportaciones de más de cinco años.",
    "Una disposición es total cuando su importe iguala el valor liquidativo.",
    "Dentro de la cuenta la regla de los dos meses (art. 33.5) no difiere pérdidas: "
    "el 95 ter.5 solo separa la homogeneidad a efectos del art. 37.2.",
)


def es_de_la_cuenta(m) -> bool:
    return str(m.get("cuenta") or "").strip().upper() == CUENTA


def clave_en_cuenta(clave: str) -> str:
    """La cola FIFO de un valor dentro de la cuenta (95 ter.5)."""
    return f"{CUENTA}:{clave}"


def _fecha(f):
    try:
        return datetime.date.fromisoformat(str(f)[:10])
    except (TypeError, ValueError):
        return None


def cumple_cinco_anos(fecha: str) -> str:
    """El día en que la aportación cumple cinco años; cuenta desde el SIGUIENTE."""
    from .lotes import sumar_meses
    return sumar_meses(str(fecha)[:10], MESES_ANTIGUEDAD)


def _num(x):
    try:
        return None if x is None or x == "" else float(x)
    except (TypeError, ValueError):
        return None


def calcular(eventos) -> dict:
    """Recorre aportaciones y disposiciones en orden y aplica el 95 ter.

    Devuelve los hechos `disposicion_cuenta` (que integran el cajón de
    ganancias del año de la disposición), los tramos de aportación con lo que
    queda pendiente de cada uno, y los errores (por `id` del evento).
    """
    orden = sorted(eventos, key=lambda e: (str(e.get("fecha") or ""), e.get("id") or 0))
    tramos, hechos, errores = [], [], []
    perdida, usada = 0.0, 0.0
    for e in orden:
        f, imp = _fecha(e.get("fecha")), _num(e.get("importe"))
        pend = sum(t["pendiente"] for t in tramos)
        if f is None or imp is None or imp <= 0:
            errores.append({"id": e.get("id"), "error": "fecha o importe ilegible"})
            continue
        if e.get("tipo") == "aportacion":
            if pend + imp > LIMITE_APORTACIONES + _EPS:
                errores.append({"id": e.get("id"), "error":
                                f"las aportaciones pendientes de recuperación ({pend + imp:,.2f} €) "
                                "pasarían de 150.000 € (art. 95 ter.1 f)"})
                continue
            tramos.append({"id": e.get("id"), "fecha": f.isoformat(), "importe": imp,
                           "pendiente": imp, "cumple_5_anos": cumple_cinco_anos(f.isoformat())})
            continue
        if e.get("tipo") != "disposicion":
            errores.append({"id": e.get("id"), "error": "tipo desconocido"})
            continue
        vl = _num(e.get("valor_liquidativo"))
        if vl is None or vl <= 0:
            errores.append({"id": e.get("id"), "error": "la disposición necesita el valor "
                            "liquidativo de la cuenta en su fecha (art. 95 ter.3)"})
            continue
        if imp > vl + _EPS:
            errores.append({"id": e.get("id"), "error":
                            "el importe dispuesto supera el valor liquidativo"})
            continue
        total = imp >= vl - 0.005
        # 95 ter.3 a) y b): con imp = vl la fórmula parcial da lo mismo que la
        # total; lo que cambia es el destino de la pérdida (letra c).
        g = (vl - pend) if total else imp * (vl - pend) / vl
        recuperado = pend if total else imp * pend / vl
        h = _disposicion(e, f, imp, vl, total, g, recuperado, tramos, perdida, usada)
        perdida, usada = h.pop("_perdida"), h.pop("_usada")
        hechos.append(h)
    return {"hechos": hechos, "tramos": tramos, "errores": errores,
            "pendientes": sum(t["pendiente"] for t in tramos),
            "perdida_pendiente": perdida, "exencion_usada": usada}


def _disposicion(e, f, imp, vl, total, g, recuperado, tramos, perdida, usada):
    # Las recuperadas son las más antiguas (95 ter.4, último párrafo).
    antiguo, falta = 0.0, recuperado
    for t in tramos:
        if falta <= _EPS:
            break
        k = min(falta, t["pendiente"])
        t["pendiente"] -= k
        falta -= k
        if f.isoformat() > t["cumple_5_anos"]:              # «más de cinco años»
            antiguo += k
    aplicada, ex100, ex20, atrib = 0.0, 0.0, 0.0, 0.0
    if g < 0 and not total:
        perdida += -g                                         # 95 ter.3 c)
        computable = 0.0
    else:
        # La pérdida pendiente se aplica antes que la exención (95 ter.4).
        aplicada = min(perdida, g) if g > 0 else 0.0
        if total:
            aplicada = perdida
        neto = g - aplicada
        perdida -= aplicada
        if neto > 0 and recuperado > _EPS:
            atrib = neto * antiguo / recuperado
            ex100 = min(atrib, max(0.0, EXENCION_TOTAL_MAX - usada))
            ex20 = EXENCION_RESTO * (atrib - ex100)
            usada += ex100
        computable = neto - ex100 - ex20
    return {"tipo": "disposicion_cuenta", "fecha": f.isoformat(), "ano": f.year,
            "clave": CUENTA, "ticker": CUENTA, "homogeneidad": None,
            "id_evento": e.get("id"), "total": total, "importe": imp,
            "valor_liquidativo": vl, "aportaciones_recuperadas": recuperado,
            "recuperadas_mas_5_anos": antiguo, "resultado": g,
            "perdida_aplicada": aplicada, "atribuible_mas_5_anos": atrib,
            "exencion_100": ex100, "exencion_20": ex20, "computable": computable,
            "why": None, "_perdida": perdida, "_usada": usada}


def _estimar_valor(movs, market, neto_aportado):
    """Valor liquidativo estimado HOY: títulos de dentro al último precio más el
    efectivo (lo aportado menos lo dispuesto, y lo que dejan las operaciones).
    `(valor, why)`; None si falta un dato."""
    from ..parsing import signo_titulos
    from ..positions import fx_lookup
    dentro_ = [m for m in movs if es_de_la_cuenta(m) and m.get("side") in ("buy", "sell")]
    tickers = {m["ticker"] for m in dentro_}
    if not tickers:
        return neto_aportado, None
    market.warm(tickers)
    ccy, fx_on = fx_lookup(market, tickers)
    qty, efectivo = {}, neto_aportado
    for m in dentro_:
        q, px, fee = (float(m.get(k) or 0.0) for k in ("quantity", "price", "fee"))
        rate = fx_on(ccy.get(m["ticker"]), m.get("date") or "")
        if rate is None:
            return None, f"sin tipo de cambio en la fecha de un movimiento de {m['ticker']}"
        s = signo_titulos(m["side"])
        qty[m["ticker"]] = qty.get(m["ticker"], 0.0) + s * q
        efectivo += (-(q * px + fee) if s > 0 else (q * px - fee)) * rate
    valor = 0.0
    for t, q in qty.items():
        if abs(q) <= 1e-9:
            continue
        px, fx = market.last_price(t), market.fx_now(ccy.get(t))
        if px is None or fx is None:
            return None, f"sin precio o cambio de hoy para {t}"
        valor += q * px * fx
    return valor + efectivo, None


def avisos_ventana(hechos, movs):
    """Pérdidas de fuera con una adquisición del mismo valor dentro en su ventana.

    El 95 ter.5 separa la homogeneidad solo a efectos del art. 37.2; si eso
    alcanza al art. 33.5 f) no está resuelto, así que se avisa y no se difiere.
    """
    from .lotes import clave_homogenea, cotiza, dentro_de_ventana
    out = []
    for h in hechos:
        if h.get("tipo") != "transmision" or (h.get("resultado") or 0.0) >= 0:
            continue
        for m in movs:
            if (es_de_la_cuenta(m) and m.get("side") == "buy" and m.get("date")
                    and clave_homogenea(m["ticker"])[0] == h["clave"]
                    and dentro_de_ventana(h["fecha"], m["date"], cotiza(m["ticker"], m.get("kind") or ""))):
                out.append(f"{h['ticker']} ({h['fecha']}): pérdida fuera de la cuenta con el mismo "
                           f"valor adquirido dentro el {m['date']}. Si el art. 33.5 f) alcanza "
                           "a la cuenta, esa pérdida quedaría diferida; aquí no se difiere.")
    return out


def del_ano(eventos, movs, ano, market, hoy=None, hechos=()):
    """El bloque «Cuenta Financia Europa» del ejercicio `ano`."""
    r = calcular(eventos)
    hasta = f"{int(ano)}-12-31"
    tramos = [{**t, "importe": round(t["importe"], 2), "pendiente": round(t["pendiente"], 2),
               "mas_de_5_anos": bool(hoy) and str(hoy)[:10] > t["cumple_5_anos"]}
              for t in r["tramos"] if t["fecha"] <= hasta]
    disp = [{k: (round(v, 2) if isinstance(v, float) else v) for k, v in h.items()}
            for h in r["hechos"] if h["ano"] == int(ano)]
    hay = bool(eventos) or any(es_de_la_cuenta(m) for m in movs)
    valor, why = (None, "sin movimientos de la cuenta") if not hay else _estimar_valor(
        movs, market, sum((_num(e.get("importe")) or 0.0) * (1 if e.get("tipo") == "aportacion" else -1)
                          for e in eventos if e.get("id") not in {x["id"] for x in r["errores"]}))
    renta = None if valor is None else round(valor - r["pendientes"], 2)
    return {"hay": hay, "fuente": FUENTE, "convalidacion": dict(CONVALIDACION),
            "limite": LIMITE_APORTACIONES, "pendientes": round(r["pendientes"], 2),
            "tramos": tramos, "disposiciones": disp,
            "exencion_usada": round(r["exencion_usada"], 2),
            "exencion_maxima": EXENCION_TOTAL_MAX,
            "perdida_pendiente": round(r["perdida_pendiente"], 2),
            "valor_liquidativo_estimado": None if valor is None else round(valor, 2),
            "renta_diferida_estimada": renta,
            "why_renta_diferida": why if renta is None else
            "estimación: valor de mercado de hoy más el efectivo que dejan las operaciones, "
            "menos las aportaciones pendientes; no incluye dividendos (95 ter.7)",
            "errores": r["errores"], "avisos": avisos_ventana(hechos, movs),
            "supuestos": list(SUPUESTOS), "lagunas": list(LAGUNAS)}
