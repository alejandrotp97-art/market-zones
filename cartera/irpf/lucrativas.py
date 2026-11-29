"""Donaciones, herencias, derechos de suscripción y acciones liberadas (F6).

Reglas R13, R14 y R15 de docs/PLAN_FISCALIDAD.md. Aquí viven las REGLAS; los
lotes los sigue moviendo el FIFO fiscal (`lotes.py`), que es el único.

Texto del BOE en que se apoya (LIRPF, BOE-A-2006-20764, consolidado):

- Art. 33.5 c): «No se computarán como pérdidas patrimoniales las siguientes:
  [...] c) Las debidas a transmisiones lucrativas por actos ínter vivos o a
  liberalidades.» La STS 616/2024 (12-04-2024, rec. 8830/2022) lo aplica
  aunque el mismo acto tenga ganancias: por eso la pérdida va a 0 LOTE A LOTE
  y no se compensa con la ganancia de otro lote de la misma donación.
- Art. 34.1 a): el importe es, «en el supuesto de transmisión onerosa o
  lucrativa, la diferencia entre los valores de adquisición y transmisión».
- Art. 36, párrafo primero: en las transmisiones y adquisiciones lucrativas
  se toma «por importe real de los valores respectivos aquéllos que resulten
  de la aplicación de las normas del Impuesto sobre Sucesiones y Donaciones,
  sin que puedan exceder del valor de mercado». El libro guarda ese valor en
  `price`: lo teclea quien tiene la autoliquidación delante.
- Art. 36, párrafo segundo (pacto sucesorio con efectos de presente): quien
  transmite antes de cinco años «se subrogará en la posición» del causante
  respecto del valor y fecha de adquisición. NO se modela: solo se avisa.
- Art. 33.3 b): «no existe ganancia o pérdida patrimonial [...] con ocasión de
  transmisiones lucrativas por causa de muerte del contribuyente». Es la regla
  del causante; el fallecimiento de quien lleva este libro queda fuera.
- Art. 37.1 a), párrafo segundo (redacción de la Ley 26/2014): «El importe
  obtenido por la transmisión de derechos de suscripción procedentes de estos
  valores tendrá la consideración de ganancia patrimonial para el transmitente
  en el período impositivo en que se produzca la citada transmisión.» Ya no
  reduce el coste de las acciones.
- Art. 37.1 a), párrafo tercero: «Cuando se trate de acciones totalmente
  liberadas, el valor de adquisición tanto de éstas como de las que procedan
  resultará de repartir el coste total entre el número de títulos, tanto los
  antiguos como los liberados que correspondan.» Las parcialmente liberadas
  («el importe realmente satisfecho») quedan fuera de esta fase.
- Art. 101.6: «El porcentaje de retención e ingreso a cuenta sobre las
  ganancias patrimoniales derivadas de la transmisión de derechos de
  suscripción será el 19 por ciento.»
- DT 9ª: coeficientes de abatimiento para lo «adquirido con anterioridad a 31
  de diciembre de 1994». Solo se DETECTA; la reducción no se calcula.
"""
from __future__ import annotations

from .normativa import PARAMETROS

_EPS = 1e-9
ETIQUETA = "estimación"
TEXTO_DERECHOS = "retención estimada del 19 % sobre el importe (LIRPF art. 101.6)"
TEXTO_DONACION = ("donación: computa la ganancia de cada lote a su valor declarado "
                  "(art. 34 y 36); la pérdida de un lote no se computa (art. 33.5 c; "
                  "STS 616/2024, lote a lote)")
NOTA_HERENCIA = ("Sin ganancia ni pérdida para el causante (LIRPF art. 33.3 b). El valor de "
                 "adquisición es el del Impuesto sobre Sucesiones, sin exceder el de mercado "
                 "(art. 36), y la fecha, la del acto.")
NOTA_DONACION_IN = ("El valor de adquisición es el del Impuesto sobre Donaciones, sin exceder "
                    "el de mercado (art. 36), y la fecha, la del acto.")
NOTA_PACTO = ("Si la herencia viene de un pacto sucesorio con efectos de presente y se "
              "transmite antes de cinco años, quien la recibió toma el valor y la fecha del "
              "causante cuando son menores (art. 36, párrafo segundo). El libro no lo sabe "
              "y no lo aplica.")
FECHA_DT9 = "1994-12-31"
AVISO_DT9 = ("lote anterior a 1995: puede aplicarse la DT 9ª (coeficientes de abatimiento), "
             "no calculada")
SUPUESTOS = (
    "El precio de una herencia o donación es el valor del Impuesto sobre Sucesiones y "
    "Donaciones, que la ley limita al de mercado; la comisión apuntada se suma como gasto o "
    "tributo inherente a la adquisición (art. 35.1 b).",
    "Una herencia o donación recibida cuenta como adquisición de valores homogéneos para la "
    "pérdida diferida (art. 33.5 f y g), porque la ley no distingue el título.",
    "La venta de derechos de suscripción computa el importe menos su comisión.",
    "Las acciones liberadas se reparten entre los lotes antiguos en proporción y toman su "
    "fecha (criterio de la AEAT sobre la antigüedad).",
)
LAGUNAS = (
    "Acciones parcialmente liberadas: fuera de esta fase.",
    "Donación de empresa familiar con subrogación (art. 33.3 c y art. 36, párrafo tercero): "
    "fuera de esta fase.",
    "Fallecimiento de quien lleva el libro (art. 33.3 b): fuera de alcance.",
)


def adquisicion(base, m, q, px, fee, rate):
    """El hecho de una herencia o donación recibida, sin cajón: no es renta."""
    herencia = m["side"] == "herencia_in"
    return {**base, "tipo": "adquisicion_lucrativa",
            "titulo": "herencia" if herencia else "donación", "qty": q,
            "valor": None if rate is None else q * px * rate,
            "gastos_adquisicion": None if rate is None else fee * rate,
            "nota": NOTA_HERENCIA if herencia else NOTA_DONACION_IN,
            "why": None if rate is not None else "sin tipo de cambio en la fecha del acto"}


def repartir_liberadas(cola, base, q):
    """Reparte las liberadas entre los lotes de `cola`, que conservan su fecha.

    Cada lote crece en la proporción (antiguas + nuevas) / antiguas y su coste
    unitario baja en la misma: el coste total no cambia. Sin acciones antiguas
    no hay coste que repartir y el lote nuevo queda SIN coste (None), no a cero.
    """
    held = sum(l["qty"] for l in cola)
    why = None
    if held > _EPS:
        f = (held + q) / held
        for l in cola:
            l["qty"] *= f
            l["libre"] *= f
            l["unit"] = None if l["unit"] is None else l["unit"] / f
    else:
        why = "acciones liberadas sin acciones antiguas en el libro: el coste no se puede repartir"
        cola.append({"qty": q, "unit": None, "fecha": base["fecha"], "ticker": base["ticker"],
                     "id": base["id_movimiento"], "libre": 0.0, "diferidas": [],
                     "origen": "liberadas"})
    return {**base, "tipo": "liberadas", "qty": q, "qty_antes": held,
            "antiguedad": [l["fecha"] for l in cola], "why": why}


def venta_derechos(base, q, px, fee, rate, kind):
    """La transmisión de `q` derechos: el importe entero es ganancia, sin lotes."""
    imp = None if rate is None else (q * px - fee) * rate
    ret = PARAMETROS["retencion_ahorro"]
    return {**base, "tipo": "transmision", "derechos": True, "qty": q, "sobrevendido": 0.0,
            "lotes": [], "coste": 0.0, "importe": imp, "resultado": imp, "computable": imp,
            "perdida_diferida": None, "perdida_integrada": [], "ventana_hasta": None,
            "why": None if rate is not None else "sin tipo de cambio en la fecha de la transmisión",
            "retencion_estimada": {"importe": None if imp is None else ret * max(imp, 0.0),
                                   "texto": TEXTO_DERECHOS, "etiqueta": ETIQUETA}}


def donar(h):
    """Convierte la transmisión `h` (ya hecha por el FIFO) en una donación.

    `resultado` sigue siendo el de la operación (ganancias menos pérdidas de
    sus lotes): es lo que cuadra con la vista de cartera. `computable` suma
    solo la parte positiva de cada lote, más lo diferido por R7 que el acto
    trae de vuelta (una donación también es una transmisión). Sin retención:
    nadie la practica en una donación.
    """
    h["retencion_estimada"] = None
    lotes = []
    if h["resultado"] is None or h["qty"] <= _EPS:
        h["donacion"] = {"lotes": [{"fecha": l["fecha"], "qty": l["qty"], "coste": l["coste"],
                                    "valor": None, "resultado": None, "computable": None}
                                   for l in h["lotes"]],
                         "perdida_no_computable": None, "texto": TEXTO_DONACION}
        return h
    no_comp = 0.0
    for l in h["lotes"]:
        valor = h["importe"] * l["qty"] / h["qty"]
        res = valor - l["coste"]
        lotes.append({"fecha": l["fecha"], "qty": l["qty"], "coste": l["coste"],
                      "valor": valor, "resultado": res, "computable": max(res, 0.0)})
        no_comp += -min(res, 0.0)
    integrado = sum(i["importe"] for i in h.get("perdida_integrada") or ())
    h["computable"] = sum(x["computable"] for x in lotes) + integrado
    h["donacion"] = {"lotes": lotes, "perdida_no_computable": no_comp, "texto": TEXTO_DONACION}
    return h


def _mas_cinco_anos(fecha):
    f = str(fecha)[:10]
    return f"{int(f[:4]) + 5:04d}{f[4:]}"


def abatimiento(hechos, ano):
    """Lotes anteriores a 1995 transmitidos en `ano` (DT 9ª): solo detección."""
    return [{"clave": h["clave"], "ticker": l["ticker"], "fecha": l["fecha"],
             "qty": round(l["qty"], 6), "fecha_transmision": h["fecha"], "texto": AVISO_DT9}
            for h in hechos if h["tipo"] == "transmision" and h.get("ano") == ano
            for l in h.get("lotes") or () if l.get("fecha") and str(l["fecha"])[:10] <= FECHA_DT9]


def del_ano(hechos, ano):
    """El bloque «Donaciones, herencias y derechos» del ejercicio `ano`."""
    def r(x, d=2):
        return None if x is None else round(x, d)

    del_a = [h for h in hechos if h.get("ano") == ano]
    donaciones = [{"fecha": h["fecha"], "ticker": h["ticker"], "clave": h["clave"],
                   "qty": r(h["qty"], 6), "valor": r(h["importe"]), "coste": r(h["coste"]),
                   "resultado": r(h["resultado"]), "computable": r(h["computable"]),
                   "perdida_no_computable": r(h["donacion"]["perdida_no_computable"]),
                   "texto": h["donacion"]["texto"], "why": h["why"]}
                  for h in del_a if h["tipo"] == "transmision" and h.get("donacion")]
    recibidas = [{"fecha": h["fecha"], "ticker": h["ticker"], "titulo": h["titulo"],
                  "qty": r(h["qty"], 6), "valor": r(h["valor"]),
                  "gastos": r(h["gastos_adquisicion"]), "nota": h["nota"], "why": h["why"]}
                 for h in del_a if h["tipo"] == "adquisicion_lucrativa"]
    derechos = [{"fecha": h["fecha"], "ticker": h["ticker"], "qty": r(h["qty"], 6),
                 "importe": r(h["importe"]),
                 "retencion_estimada": r((h["retencion_estimada"] or {}).get("importe")),
                 "texto": TEXTO_DERECHOS, "why": h["why"]}
                for h in del_a if h["tipo"] == "transmision" and h.get("derechos")]
    liberadas = [{"fecha": h["fecha"], "ticker": h["ticker"], "qty": r(h["qty"], 6),
                  "qty_antes": r(h["qty_antes"], 6), "why": h["why"]}
                 for h in del_a if h["tipo"] == "liberadas"]
    # Transmisiones del año que gastan lotes heredados hace menos de cinco
    # años: si la herencia fue un pacto sucesorio, el valor sería otro.
    pacto = [{"fecha": h["fecha"], "ticker": h["ticker"], "fecha_herencia": l["fecha"]}
             for h in del_a if h["tipo"] == "transmision"
             for l in h.get("lotes") or () if l.get("origen") == "herencia_in" and l.get("fecha")
             and h.get("fecha") and str(h["fecha"])[:10] < _mas_cinco_anos(l["fecha"])]
    hay = bool(donaciones or recibidas or derechos or liberadas)
    notas = ([NOTA_PACTO] if (pacto or any(x["titulo"] == "herencia" for x in recibidas)) else [])
    return {"donaciones": donaciones, "recibidas": recibidas, "derechos": derechos,
            "liberadas": liberadas, "pacto_sucesorio": pacto,
            "notas": notas + (list(LAGUNAS) if hay else [])}
