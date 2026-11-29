"""Criptomonedas en el IRPF: el par como permuta (R12), recompensas y saldos.

Fase F5 de docs/PLAN_FISCALIDAD.md. Aquí viven las REGLAS que no son
aritmética de lotes: cómo se lee un par, cuánto vale en euros la moneda de
pago y qué saldo hay a 31-12 en cada custodio. Los lotes los mueve el FIFO
fiscal (`lotes.py`), que sigue siendo el único.

Por qué se interpreta al LEER y no al importar
----------------------------------------------
OKX apunta cada operación como un movimiento del par (`BTC-USDC`), y un
temporizador sigue importándolas así. Reescribir lo guardado en dos
movimientos sería cambiar datos que ya existen. En su lugar, el motor fiscal
lee el par como lo que es para la ley (art. 37.1 h LIRPF; Manual de la AEAT,
criptomonedas): una permuta.

    adquisición de BASE-QUOTE    transmisión de qty·precio unidades de QUOTE y
                                 adquisición de qty unidades de BASE
    transmisión de BASE-QUOTE    transmisión de qty de BASE y adquisición de
                                 qty·precio unidades de QUOTE

Una moneda fiat (EUR, y USD si se apunta un par contra el dólar) no es un
activo: no tiene cola, y el par es una adquisición o transmisión corriente.
Una moneda estable (USDC, USDT…) SÍ es una criptomoneda, con su propia cola.

Valoración en euros. Con un solo precio de ejecución, lo entregado y lo
recibido valen lo mismo: se usa el valor en euros de la moneda de pago en la
fecha (qty·precio × euros por unidad de QUOTE). Las monedas estables ligadas
al dólar se valoran al cambio EUR/USD de ese día, como hace el panel; es un
supuesto (paridad 1:1) y va en `supuestos`. Otra criptomoneda como moneda de
pago (`ETH-BTC`) no tiene aquí valor en euros: None con su `why`.

Comisión. Es gasto de la transmisión (art. 35): resta del importe. OKX cobra la
comisión de spot en una de las dos monedas, pero `okx.py` guarda solo su
equivalente en la moneda de pago (`fee`), sin decir en cuál se cobró. Por eso
la cantidad de la cola NO se reduce por la comisión: no se sabe de qué moneda
salió. Es una laguna conocida, la misma que tiene la vista de cartera.
"""
from __future__ import annotations

from ..parsing import instrument_kind, signo_titulos
from ..positions import fx_lookup

KIND = "Cripto"
FIAT = ("EUR", "USD")
# Ligadas al dólar: se valoran al cambio EUR/USD. La lista es la misma que el
# panel usa para traducir un par de exchange a Yahoo.
ESTABLES_USD = ("USDT", "USDC", "FDUSD", "BUSD", "TUSD", "USDD", "DAI")
SIN_CUSTODIO = "sin custodio"

HOMOGENEIDAD = "criptomoneda"
CLASIFICACION = ("clasificación sin confirmar (art. 25.2 o 25.4; consulta DGT "
                 "V1766-22 no verificada)")
SUPUESTOS = (
    "Regla de los valores homogéneos adquiridos de nuevo (art. 33.5) no aplicada a "
    "criptomonedas: sin doctrina verificada.",
    "Un par de criptomonedas es una permuta valorada por la moneda de pago; las monedas "
    "estables ligadas al dólar valen lo que el dólar ese día.",
    "La comisión de una permuta resta del importe transmitido; la cantidad no se reduce "
    "porque el libro no dice en qué moneda se cobró.",
)


def es_cripto(m) -> bool:
    return instrument_kind(m.get("ticker"), m.get("kind") or "") == KIND


def par(ticker):
    """`(BASE, QUOTE)` de `BTC-USDC`, o None si el símbolo no es un par."""
    t = str(ticker or "").strip().upper()
    if t.count("-") != 1:
        return None
    b, q = t.split("-")
    return (b, q) if b.isalnum() and q.isalnum() else None


def custodio(m) -> str:
    return "OKX" if str(m.get("source_id") or "").startswith("okx:") else SIN_CUSTODIO


class _PorDivisa:
    """El mercado visto con divisas como «tickers», para reutilizar `fx_lookup`.

    Así el cambio de una fecha sale de la MISMA regla que usa `compute()`, en
    vez de una segunda copia que podría dar otro euro para la misma operación.
    """

    def __init__(self, market):
        self._m = market

    def currency(self, t):
        return t

    def base_factor(self, c):
        return self._m.base_factor(c)

    def fx_series(self, c):
        return self._m.fx_series(c)

    def fx_now(self, c):
        return self._m.fx_now(c)


def euros_por(market):
    """`f(moneda, fecha)` → EUR por unidad de `moneda` en `fecha`, o None."""
    _, fx_on = fx_lookup(_PorDivisa(market), {"USD"})

    def f(moneda, fecha):
        if moneda == "EUR":
            return 1.0
        if moneda == "USD" or moneda in ESTABLES_USD:
            return fx_on("USD", fecha)
        return None
    return f


def interpretar(m, eur):
    """Cómo lee el motor un movimiento de cripto.

    Devuelve `{base, quote, permuta, rate, why}`: `base` es la clave de la
    cola; `quote` la moneda de pago (o None si el ticker no es un par);
    `permuta` si la moneda de pago es otra criptomoneda; `rate` los euros por
    unidad de precio. Sin par, `rate` queda en None y el llamador usa el cambio
    del instrumento, como para cualquier otro valor.
    """
    p = par(m.get("ticker"))
    if p is None:
        return {"base": str(m.get("ticker") or "").strip().upper(), "quote": None,
                "permuta": False, "rate": None, "why": None}
    b, q = p
    rate = eur(q, m.get("date") or None)
    return {"base": b, "quote": q, "permuta": q not in FIAT, "rate": rate,
            "why": None if rate is not None else f"sin valor en euros de {q} en la fecha"}


def _flujos(m):
    """`[(moneda, Δ unidades)]` de un movimiento de cripto, sin euros."""
    p = par(m.get("ticker"))
    b = p[0] if p else str(m.get("ticker") or "").strip().upper()
    q = float(m.get("quantity") or 0.0)
    px = float(m.get("price") or 0.0)
    side = m.get("side")
    # El signo es el de todo el libro (`signo_titulos`): una donación entregada
    # resta unidades y una herencia las suma, igual que en la vista de cartera.
    signo = signo_titulos(side)
    out = [(b, signo * q)] if signo else []
    if p and p[1] not in FIAT and side in ("buy", "sell"):
        out.append((p[1], -signo * q * px))
    return out


def _precio_eur(market, moneda):
    """Serie de cierres de `MONEDA-EUR`, o None. `price_series` es opcional."""
    f = getattr(market, "price_series", None)
    if f is None:
        return None
    s = f(f"{moneda}-EUR")
    return s if s is not None and len(s) else None


def saldos_fin_de_ano(movs, ano, market, hoy=None):
    """Saldo de cada criptomoneda a 31-12 de `ano`, por custodio.

    Custodio: «OKX» si el movimiento vino de su importación (`source_id`
    empieza por `okx:`); si no, «sin custodio». Es lo que necesitan los modelos
    720/721 (F6), que no se calculan aquí. El valor a 31-12 es el último cierre
    de `MONEDA-EUR` en o antes de esa fecha; la media del 4.º trimestre, la de
    cada día con cierre entre el 1-10 y el 31-12 del saldo de ese día por su
    cierre. Sin precio, None con su `why`.
    """
    fin = f"{int(ano)}-12-31"
    t4 = f"{int(ano)}-10-01"
    abierto = bool(hoy) and str(hoy)[:10] <= fin
    flujos: dict = {}
    for m in movs:
        if not es_cripto(m) or not m.get("date"):
            continue
        for moneda, d in _flujos(m):
            flujos.setdefault((moneda, custodio(m)), []).append((m["date"][:10], d))
    out = []
    for (moneda, cust), fl in sorted(flujos.items()):
        fl.sort()
        qty = sum(d for f, d in fl if f <= fin)
        if abs(qty) <= 1e-9 and not any(t4 <= f <= fin for f, _ in fl):
            continue
        s = _precio_eur(market, moneda)
        valor = media = None
        why = ("el ejercicio no ha terminado" if abierto else
               f"sin precio de {moneda}-EUR" if s is None else None)
        if why is None:
            idx = [d.date().isoformat() for d in s.index]
            antes = [(d, float(v)) for d, v in zip(idx, s.values, strict=True) if d <= fin]
            if not antes:
                why = f"sin precio de {moneda}-EUR a 31-12"
            else:
                valor = qty * antes[-1][1]
                dias = [(d, v) for d, v in antes if d >= t4]
                if dias:
                    media = sum(v * sum(x for f, x in fl if f <= d) for d, v in dias) / len(dias)
        out.append({"moneda": moneda, "custodio": cust, "qty": round(qty, 8),
                    "fecha": fin, "valor_31_12": None if valor is None else round(valor, 2),
                    "media_t4": None if media is None else round(media, 2), "why": why})
    return out


def del_ano(hechos, ano):
    """Permutas y recompensas del ejercicio, para el bloque «Criptomonedas»."""
    permutas = [{"fecha": h["fecha"], "ticker": h["ticker"], **h["permuta"],
                 "importe": h["importe"], "coste": h["coste"],
                 "resultado": h["resultado"], "why": h["why"]}
                for h in hechos if h.get("ano") == ano and h.get("permuta")]
    rec = [h for h in hechos if h.get("ano") == ano and h["tipo"] == "recompensa"]
    sin_valor = sum(1 for h in rec if h["importe"] is None)
    total = sum(h["importe"] for h in rec if h["importe"] is not None)
    return {"permutas": [_r(p) for p in permutas],
            "recompensas": {"lineas": [_r({k: h[k] for k in ("fecha", "ticker", "clave", "qty",
                                                             "importe", "why")}) for h in rec],
                            "total": round(total, 2), "sin_valor": sin_valor,
                            "clasificacion": CLASIFICACION}}


def _r(d):
    return {k: (round(v, 2) if isinstance(v, float) and k not in ("qty", "qty_entregada",
                                                                   "qty_recibida") else v)
            for k, v in d.items()}
