"""El FIFO fiscal: de movimientos a «hechos fiscales».

Un hecho fiscal es lo que la declaración pide, una fila por cosa ocurrida:

    transmision   cuántos títulos salieron, qué lotes se gastaron (con su
                  fecha y su coste de adquisición), el importe de la
                  transmisión neto de comisión y el resultado.
    dividendo     el bruto, la retención y el rendimiento que integra la base.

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
"""
from __future__ import annotations

from ..parsing import FAR_FUTURE, symbol_isin
from ..positions import fx_lookup

_EPS = 1e-9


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


def hechos_fiscales(movs, market) -> list[dict]:
    """Recorre el libro en orden y devuelve los hechos fiscales, en ese orden.

    `movs` son los mismos diccionarios que recibe `positions.compute()`, y
    `market` el mismo puerto de datos de mercado.
    """
    tickers = {m["ticker"] for m in movs}
    market.warm(tickers)
    ccy, fx_on = fx_lookup(market, tickers)

    colas: dict[str, list[dict]] = {}
    hechos: list[dict] = []
    # El mismo orden que `compute()`: sin fecha al final, y a igualdad de fecha
    # por id. Si el orden difiriera, el lote «más antiguo» también.
    for m in sorted(movs, key=lambda r: (r["date"] or FAR_FUTURE, r["id"])):
        t = m["ticker"]
        clave, homog = clave_homogenea(t)
        q = float(m["quantity"] or 0.0)
        px = float(m["price"] or 0.0)
        fee = float(m["fee"] or 0.0)
        fecha = m["date"] or ""
        rate = fx_on(ccy.get(t), fecha)
        base = {"fecha": fecha or None, "ano": _ano(fecha), "clave": clave,
                "ticker": t, "homogeneidad": homog, "id_movimiento": m["id"]}

        if m["side"] == "div":
            # En un dividendo `fee` es la retención (ver positions.py). Es un
            # pago a cuenta, no un gasto deducible: el rendimiento que integra
            # la base es el BRUTO. Los gastos deducibles (art. 26.1.a) llegan
            # en F3; hasta entonces son cero, y se dice.
            if rate is None:
                hechos.append({**base, "tipo": "dividendo", "bruto": None,
                               "retencion": None, "gastos": 0.0,
                               "rendimiento": None, "cobrado": None,
                               "why": "sin tipo de cambio en la fecha del cobro"})
            else:
                bruto, ret = q * px * rate, fee * rate
                hechos.append({**base, "tipo": "dividendo", "bruto": bruto,
                               "retencion": ret, "gastos": 0.0,
                               "rendimiento": bruto, "cobrado": bruto - ret,
                               "why": None})
            continue

        cola = colas.setdefault(clave, [])
        if m["side"] == "buy":
            # Coste UNITARIO con la comisión dentro (art. 35.1.b). Sin cambio,
            # el lote existe igual —los títulos sí se tienen— pero su coste en
            # euros es None, y cualquier transmisión que lo gaste lo hereda.
            unit = ((q * px + fee) * rate / q) if (rate is not None and q > 1e-12) else (
                0.0 if rate is not None else None)
            cola.append({"qty": q, "unit": unit, "fecha": fecha or None, "ticker": t})
            continue

        # Transmisión. Igual que en `compute()`: nunca más títulos de los que
        # hay; lo que sobra se apunta como sobrevendido, que es un error de
        # datos y deja el resultado sin calcular.
        held = sum(l["qty"] for l in cola)
        sell = min(q, held) if held > _EPS else 0.0
        gastados, coste, sin_coste = [], 0.0, False
        left = sell
        while left > 1e-12 and cola:
            lote = cola[0]
            take = min(left, lote["qty"])
            if lote["unit"] is None:
                sin_coste = True
            else:
                coste += take * lote["unit"]
            gastados.append({"qty": take, "fecha": lote["fecha"], "ticker": lote["ticker"],
                             "coste": (None if lote["unit"] is None else take * lote["unit"])})
            lote["qty"] -= take
            left -= take
            if lote["qty"] <= 1e-12:
                cola.pop(0)

        importe = (sell * px - fee) * rate if rate is not None else None
        sobrevendido = q - sell
        why = ("transmisión sin títulos suficientes en el libro" if sobrevendido > _EPS else
               "sin tipo de cambio en la fecha de la transmisión" if rate is None else
               "un lote sin tipo de cambio en su fecha de adquisición" if sin_coste else None)
        coste_out = None if (sin_coste or sobrevendido > _EPS) else coste
        resultado = (importe - coste_out) if (why is None) else None
        hechos.append({**base, "tipo": "transmision", "qty": sell,
                       "sobrevendido": sobrevendido, "lotes": gastados,
                       "coste": coste_out, "importe": importe,
                       "resultado": resultado, "why": why})
    return hechos


def publicar(h: dict) -> dict:
    """El hecho listo para la API: euros a dos decimales, títulos a seis.

    El redondeo va al FINAL y solo aquí: los saldos del ejercicio se suman con
    los valores sin redondear, y redondear antes acumularía céntimos de error.
    """
    def r(x, d=2):
        return None if x is None else round(x, d)

    out = {k: v for k, v in h.items() if k != "lotes"}
    for k in ("coste", "importe", "resultado", "bruto", "retencion", "gastos",
              "rendimiento", "cobrado"):
        if k in out:
            out[k] = r(out[k])
    for k in ("qty", "sobrevendido"):
        if k in out:
            out[k] = r(out[k], 6)
    if "lotes" in h:
        out["lotes"] = [{**l, "qty": r(l["qty"], 6), "coste": r(l["coste"])}
                        for l in h["lotes"]]
    return out
