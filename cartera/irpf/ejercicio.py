"""El ejercicio fiscal de la base del ahorro, a partir de los hechos fiscales.

Reglas (docs/PLAN_FISCALIDAD.md):

    R2  dos cajones: rendimientos del capital mobiliario (art. 25.1–3) y
        ganancias y pérdidas por transmisión (art. 46 y 49.1).
    R3  compensación cruzada (art. 49.1 a y b): el saldo negativo de un cajón
        se compensa con el positivo del otro hasta el 25 % de ESE positivo.
    R4  arrastre (art. 49.2): lo que no se compensa queda pendiente, por año de
        origen y por cajón, para los cuatro ejercicios siguientes, aplicándose
        cada año por la cuantía máxima posible. El quinto año caduca.

Lo EXACTO y lo ESTIMADO salen separados. Los saldos de cada cajón se derivan
del libro y se pueden comprobar; la base liquidable y la cuota dependen de lo
que este programa no ve (otras rentas del ahorro, otros brókeres, el régimen
foral), y van bajo `estimacion`, etiquetadas.

SUPUESTOS (marcados como tales en la salida, en `supuestos`):

1. Orden del arrastre: los saldos pendientes se aplican del año de origen más
   antiguo al más nuevo. El art. 49.2 dice «en el mismo orden»; se lee como el
   orden de antigüedad, que es la lectura del Manual de la AEAT.
2. El cupo del 25 % es conjunto: lo que gasta la compensación del propio año
   no está disponible para los saldos de años anteriores.
3. Un saldo apuntado a mano para un año y un cajón SUSTITUYE al que el libro
   calcula para ese mismo año y cajón: lo declarado es lo que consta ante
   Hacienda, y sumar los dos lo contaría dos veces.
4. Un saldo «sin año» (el número único que había antes de esta tabla) se
   aplica solo en el ejercicio consultado, después de los fechados, y no se
   sabe cuándo caduca.
"""
from __future__ import annotations

from .normativa import PARAMETROS, cuota_ahorro

CAJONES = ("rendimientos", "ganancias")
ETIQUETA_ESTIMACION = ("estimación: depende de rentas que este panel no ve "
                       "y no es asesoramiento fiscal")
SUPUESTOS = (
    "Los saldos pendientes se aplican del año de origen más antiguo al más nuevo.",
    "El cupo del 25 % es conjunto para la compensación del año y para el arrastre.",
    "Un saldo apuntado para un año y un cajón sustituye al calculado del libro "
    "para ese mismo año y cajón.",
    "Un saldo sin año se aplica solo en el ejercicio consultado, tras los fechados, "
    "y no se sabe cuándo caduca.",
)
_EPS = 1e-9


def _r(x):
    return None if x is None else round(x, 2)


def _valor(h):
    return h.get("resultado") if h["tipo"] == "transmision" else h.get("rendimiento")


def _cajon(h):
    return "ganancias" if h["tipo"] == "transmision" else "rendimientos"


def saldos_del_ano(hechos, ano):
    """Los dos cajones de un año, con lo que no se pudo valorar contado aparte."""
    out = {c: {"positivos": 0.0, "negativos": 0.0, "n": 0, "sin_valor": 0}
           for c in CAJONES}
    retenciones = 0.0
    for h in hechos:
        if h.get("ano") != ano:
            continue
        b = out[_cajon(h)]
        b["n"] += 1
        v = _valor(h)
        if v is None:
            b["sin_valor"] += 1
            continue
        b["positivos" if v >= 0 else "negativos"] += v
        if h["tipo"] != "transmision":
            retenciones += h.get("retencion") or 0.0
    for b in out.values():
        b["saldo"] = b["positivos"] + b["negativos"]
    out["retenciones"] = retenciones
    return out


def _integrar(R, G, vivos, ano, sin_ano=()):
    """Un año: compensación (R3) y aplicación de saldos vivos (R4).

    `vivos` se muta: a cada saldo se le resta lo que se gasta. Devuelve los
    saldos que quedan en cada cajón, lo compensado y lo aplicado.
    """
    lim = PARAMETROS["limite_compensacion_cruzada"]
    cupo = {"rendimientos": lim * max(0.0, R), "ganancias": lim * max(0.0, G)}
    resto = {"rendimientos": R, "ganancias": G}
    comp = {"rendimientos_contra_ganancias": 0.0, "ganancias_contra_rendimientos": 0.0}
    generado = {}
    for neg, pos in (("ganancias", "rendimientos"), ("rendimientos", "ganancias")):
        if resto[neg] < -_EPS and resto[pos] > _EPS:
            usar = min(-resto[neg], cupo[pos], resto[pos])
            resto[neg] += usar
            resto[pos] -= usar
            cupo[pos] -= usar
            comp[f"{neg}_contra_{pos}"] = usar
        if resto[neg] < -_EPS:
            generado[neg] = -resto[neg]
            resto[neg] = 0.0

    aplicado = []
    orden = sorted(vivos, key=lambda s: (s["ano_origen"], s.get("id") or 0))
    for s in [*orden, *sin_ano]:
        propio = s["cajon"]
        otro = "ganancias" if propio == "rendimientos" else "rendimientos"
        # Primero contra el positivo de su mismo cajón, sin límite; después
        # contra el del otro, dentro de lo que quede del cupo del 25 %.
        for contra, tope in ((propio, None), (otro, cupo)):
            if s["restante"] <= _EPS or resto[contra] <= _EPS:
                continue
            usar = min(s["restante"], resto[contra],
                       tope[contra] if tope is not None else float("inf"))
            if usar <= _EPS:
                continue
            s["restante"] -= usar
            resto[contra] -= usar
            if tope is not None:
                tope[contra] -= usar
            aplicado.append({"ano_origen": s["ano_origen"], "cajon": propio,
                             "contra": contra, "importe": _r(usar)})
    return resto, comp, aplicado, generado


def ejercicio(hechos, ano, saldos=()):
    """El ejercicio `ano` completo: cajones, compensación, arrastre y cuota.

    `saldos` son los saldos negativos apuntados a mano (tabla
    `irpf_saldos_pendientes`): dicts con `ano_origen` (int o None), `cajon` e
    `importe` (positivo: la cuantía del saldo negativo que se generó ese año).
    """
    ano = int(ano)
    plazo = PARAMETROS["anos_arrastre"]
    sin_fecha = sum(1 for h in hechos if h.get("ano") is None)
    declarados = {}
    sin_ano = []
    for s in saldos:
        fila = {"id": s.get("id"), "ano_origen": s.get("ano_origen"), "cajon": s["cajon"],
                "importe_origen": float(s["importe"]), "restante": float(s["importe"]),
                "declarado": True, "nota": s.get("nota")}
        if fila["ano_origen"] is None:
            sin_ano.append(fila)
        else:
            declarados.setdefault((int(fila["ano_origen"]), fila["cajon"]), []).append(fila)

    anos = {h["ano"] for h in hechos if h.get("ano") is not None and h["ano"] <= ano}
    anos |= {a for a, _ in declarados if a < ano}
    primero = min(anos, default=ano)

    vivos, incompletos_previos = [], []
    actual = None
    for y in range(primero, ano + 1):
        # Lo que ya pasó su cuarto año no entra: ni se aplica ni se enseña.
        vivos = [s for s in vivos if s["ano_origen"] >= y - plazo]
        cajones = saldos_del_ano(hechos, y)
        R, G = cajones["rendimientos"]["saldo"], cajones["ganancias"]["saldo"]
        incompleto = any(cajones[c]["sin_valor"] for c in CAJONES)
        resto, comp, aplicado, generado = _integrar(
            R, G, vivos, y, sin_ano=(sin_ano if y == ano else ()))
        if y < ano:
            if incompleto:
                incompletos_previos.append(y)
        else:
            actual = {"cajones": cajones, "resto": resto, "comp": comp,
                      "aplicado": aplicado, "generado": generado,
                      "incompleto": incompleto}
        for c in CAJONES:
            if (y, c) in declarados:
                vivos.extend(declarados[(y, c)])
            elif generado.get(c, 0.0) > _EPS:
                vivos.append({"id": None, "ano_origen": y, "cajon": c,
                              "importe_origen": generado[c], "restante": generado[c],
                              "declarado": False, "nota": None})
    sin_isin = sorted({h["clave"] for h in hechos
                       if h.get("ano") == ano and h.get("homogeneidad") == "sin confirmar"})
    out = _salida(ano, actual, vivos, sin_ano, sin_fecha, incompletos_previos)
    out["homogeneidad_sin_confirmar"] = sin_isin
    if sin_isin:
        # Sin ISIN no hay forma de saber si dos símbolos son el mismo valor: cada
        # uno lleva su propia cola FIFO, y si en realidad fueran homogéneos el
        # lote gastado podría no ser el más antiguo.
        out["avisos"].append("Homogeneidad sin confirmar en " + ", ".join(sin_isin)
                             + ": sin ISIN, cada símbolo lleva su propia cola FIFO.")
    return out


def _salida(ano, a, vivos, sin_ano, sin_fecha, incompletos_previos):
    plazo = PARAMETROS["anos_arrastre"]
    cj = a["cajones"]
    completo = not a["incompleto"] and sin_fecha == 0
    pendientes = [
        {"id": s["id"], "ano_origen": s["ano_origen"], "cajon": s["cajon"],
         "importe_origen": _r(s["importe_origen"]), "restante": _r(s["restante"]),
         "declarado": s["declarado"], "nota": s["nota"],
         "caduca": (None if s["ano_origen"] is None else s["ano_origen"] + plazo)}
        for s in sorted(vivos, key=lambda s: (s["ano_origen"], s["cajon"]))
        if s["restante"] > _EPS
    ] + [
        {"id": s["id"], "ano_origen": None, "cajon": s["cajon"],
         "importe_origen": _r(s["importe_origen"]), "restante": _r(s["restante"]),
         "declarado": True, "nota": s["nota"], "caduca": None}
        for s in sin_ano if s["restante"] > _EPS
    ]
    caduca = [{"ano_origen": p["ano_origen"], "cajon": p["cajon"], "importe": p["restante"]}
              for p in pendientes if p["caduca"] == ano]

    avisos = []
    if a["incompleto"]:
        avisos.append("Hay hechos de este ejercicio sin valor en euros: los saldos "
                      "suman solo lo que se pudo valorar.")
    if sin_fecha:
        avisos.append(f"{sin_fecha} hecho(s) sin fecha: no se sabe a qué ejercicio "
                      "pertenecen, así que ningún ejercicio está completo.")
    if incompletos_previos:
        avisos.append("Ejercicios anteriores incompletos ("
                      + ", ".join(str(y) for y in incompletos_previos)
                      + "): el arrastre que llega a este año puede no ser exacto.")
    if sin_ano:
        avisos.append("Hay saldos pendientes sin año de origen: se aplican solo a este "
                      "ejercicio y no se puede saber cuándo caducan. Indicar su año "
                      "permite calcular la caducidad.")

    base_r = max(0.0, a["resto"]["rendimientos"])
    base_g = max(0.0, a["resto"]["ganancias"])
    cuota = cuota_ahorro(base_r + base_g, ano) if completo else None
    why = (None if cuota is not None else
           "ejercicio incompleto: una cuota con datos parciales tendría aspecto de dato"
           if not completo else f"no hay escala del ahorro cargada para {ano}")
    return {
        "ano": ano,
        "completo": completo,
        "sin_fecha": sin_fecha,
        "exacto": {
            "rendimientos": {"saldo": _r(cj["rendimientos"]["saldo"]),
                             "positivos": _r(cj["rendimientos"]["positivos"]),
                             "negativos": _r(cj["rendimientos"]["negativos"]),
                             "n": cj["rendimientos"]["n"],
                             "sin_valor": cj["rendimientos"]["sin_valor"]},
            "ganancias": {"saldo": _r(cj["ganancias"]["saldo"]),
                          "ganancias": _r(cj["ganancias"]["positivos"]),
                          "perdidas": _r(cj["ganancias"]["negativos"]),
                          "n": cj["ganancias"]["n"],
                          "sin_valor": cj["ganancias"]["sin_valor"]},
            # Pagos a cuenta: no reducen la base, se restan de la cuota final.
            "retenciones": _r(cj["retenciones"]),
        },
        "compensacion": {k: _r(v) for k, v in a["comp"].items()} | {
            "limite": PARAMETROS["limite_compensacion_cruzada"]},
        "arrastre": {
            "aplicado": a["aplicado"],
            "generado": [{"ano_origen": ano, "cajon": c, "importe": _r(v)}
                         for c, v in a["generado"].items()],
            "pendientes": pendientes,
            "caduca_este_ano": caduca,
            "anos": plazo,
        },
        "estimacion": {
            "etiqueta": ETIQUETA_ESTIMACION,
            "base_liquidable": {"rendimientos": _r(base_r), "ganancias": _r(base_g),
                                "total": _r(base_r + base_g)},
            "cuota": cuota,
            "why": why,
        },
        "avisos": avisos,
        "supuestos": list(SUPUESTOS),
    }
