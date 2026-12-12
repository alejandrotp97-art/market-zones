"""Traspasos entre IIC (LIRPF art. 94) y la retención informativa (R9).

Fase F4 de docs/PLAN_FISCALIDAD.md. Aquí viven solo las REGLAS que no son
aritmética de lotes: qué se puede traspasar, qué se avisa y qué retención se
estima. Los lotes los mueve el FIFO fiscal (`lotes.py`), que es el único.

Representación elegida (ver docs/CARTERA.md): DOS movimientos, `traspaso_out`
en el fondo de origen y `traspaso_in` en el de destino, que comparten un
`traspaso_id`. Dos y no uno porque cada movimiento del libro es de un solo
ticker: la vista de cartera, las alertas, la serie de rendimiento y el CSV
leen fila a fila por ticker, y una sola fila con dos tickers obligaría a
cambiarlos todos. Con dos filas, cada vista ve bajar el origen y subir el
destino sin saber nada del enlace; solo el coste necesita el enlace.
"""
from __future__ import annotations

from ..parsing import instrument_kind, symbol_isin
from .normativa import PARAMETROS

ETIQUETA = "estimación"

TEXTO_FONDO = ("retención estimada del 19 % sobre la ganancia "
               "(RIRPF art. 96-97; LIRPF art. 101.6)")
TEXTO_ETF = "sin retención (RIRPF art. 75.3 j)"
TEXTO_TRASPASO = "sin retención: traspaso entre IIC, sin transmisión (LIRPF art. 94)"


def _cotizado(ticker: str) -> bool:
    """`ISIN.MIC`: una línea de bolsa. Lo que cotiza no es un fondo traspasable."""
    t = str(ticker or "").strip().upper()
    return "." in t and bool(symbol_isin(t))


def motivo_no_traspasable(ticker, kind, papel="fondo") -> str | None:
    """Por qué `ticker` no puede ser origen ni destino de un traspaso, o None.

    Un ETF o cualquier otra línea cotizada (`ISIN.MIC`) queda fuera: el art.
    94.1 a excluye las IIC cotizadas, en el origen y en el destino. Y lo que no
    consta como fondo no es una IIC traspasable.
    """
    k = instrument_kind(ticker, kind or "")
    if k == "ETF" or _cotizado(ticker):
        return (f"el {papel} ({ticker}) es un ETF o cotiza en bolsa: las IIC cotizadas "
                "quedan fuera del régimen de traspasos (LIRPF art. 94.1 a)")
    if k != "Fondo":
        return (f"el {papel} ({ticker}) no es un fondo de inversión: el traspaso solo "
                "existe entre IIC (LIRPF art. 94)")
    return None


def validar(origen, kind_origen, destino, kind_destino,
            isin_origen=None, isin_destino=None) -> dict:
    """`{"errores": [...], "avisos": [...]}` de un traspaso (R8).

    Error si alguno de los dos no es traspasable (`motivo_no_traspasable`).
    Aviso si el ISIN dice que el fondo es extranjero: el diferimiento exige
    entonces que la adquisición o suscripción se haga a través de una entidad
    comercializadora registrada en la CNMV (art. 94.1 a, párrafo segundo), y el
    libro no lo puede saber. Sin ISIN (un `0P…`) no se sabe el país y no se
    avisa: inventarlo sería peor que callar.
    """
    errores, avisos = [], []
    for papel, tk, kind, isin in (("origen", origen, kind_origen, isin_origen),
                                  ("destino", destino, kind_destino, isin_destino)):
        motivo = motivo_no_traspasable(tk, kind, papel)
        if motivo:
            errores.append(motivo)
            continue
        pais = (isin or symbol_isin(tk) or "")[:2]
        if pais and pais != "ES":
            avisos.append(f"Fondo extranjero en el {papel} ({pais}): el diferimiento exige "
                          "que la adquisición o suscripción se haga a través de una entidad "
                          "comercializadora registrada en la CNMV (LIRPF art. 94.1 a, "
                          "párrafo segundo). El libro no puede comprobarlo.")
    if str(origen or "").upper() == str(destino or "").upper():
        errores.append("el origen y el destino son el mismo fondo")
    return {"errores": errores, "avisos": avisos}


def retencion_estimada(ticker, kind, resultado):
    """La retención que cabría esperar en una transmisión, solo informativa.

    Fondo (reembolso): el 19 % de la ganancia, nunca de una pérdida. ETF: sin
    retención. Otro valor: None, porque esta fase no lo modela. Es una
    estimación: la retención real la practica la gestora sobre sus cifras.
    """
    k = instrument_kind(ticker, kind or "")
    if k == "Fondo":
        imp = None if resultado is None else PARAMETROS["retencion_ahorro"] * max(resultado, 0.0)
        return {"importe": imp, "texto": TEXTO_FONDO, "etiqueta": ETIQUETA}
    if k == "ETF":
        return {"importe": 0.0, "texto": TEXTO_ETF, "etiqueta": ETIQUETA}
    return None


def traspasos_del_ano(hechos, ano) -> list[dict]:
    """Los traspasos del ejercicio: origen → destino, coste trasladado y la
    antigüedad que se conserva (la fecha del lote más antiguo)."""
    def r(x, d=2):
        return None if x is None else round(x, d)
    return [{"fecha": h["fecha"], "origen": h["origen"], "destino": h["destino"],
             "qty_origen": r(h["qty_origen"], 6), "qty_destino": r(h["qty_destino"], 6),
             "coste_trasladado": r(h["coste"]), "antiguedad": h["antiguedad"],
             "lotes": [{"fecha": l["fecha"], "qty": r(l["qty"], 6), "coste": r(l["coste"])}
                       for l in h["lotes"]],
             "retencion": TEXTO_TRASPASO, "why": h["why"]}
            for h in hechos if h["tipo"] == "traspaso" and h.get("ano") == ano]
