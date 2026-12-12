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
5. R7 (pérdida diferida, `lotes.py`): si solo una parte de los títulos se
   adquiere de nuevo en la ventana, se difiere la parte proporcional de la
   pérdida. Es el criterio de la AEAT; la ley no lo dice con esas palabras.
6. La homogeneidad es la del ISIN: el mismo emisor con otro ISIN no cuenta.
7. La ventana se cuenta por meses de fecha a fecha, con los dos extremos
   dentro; si el día no existe en el mes de destino, el último del mes.
8. Art. 80.2 (`dividendos.py`): el tipo medio efectivo es cuota LÍQUIDA entre
   base liquidable. El panel no modela las deducciones que separan la íntegra
   de la líquida del ahorro, así que usa la íntegra de esta cartera.
9. Art. 80.1 b): «la parte de base liquidable gravada en el extranjero» se
   aproxima por el bruto del dividendo extranjero; si las compensaciones bajan
   la base por debajo, la deducción total se limita a la cuota.
10. Gastos deducibles (art. 26.1 a): solo administración y depósito. La
    comisión de gestión discrecional de carteras no es deducible y no se
    apunta como gasto.

Rendimientos (R10): bruto de dividendos menos gastos deducibles, en el cajón
de rendimientos de su año. Las retenciones van aparte: la española es pago a
cuenta; la de origen alimenta la deducción por doble imposición (R11).
"""
from __future__ import annotations

from . import cripto as _cripto
from . import dividendos as _dividendos
from . import lucrativas as _lucrativas
from .normativa import PARAMETROS, cuota_ahorro
from .traspasos import traspasos_del_ano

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
    "Si solo una parte de los títulos transmitidos se adquiere de nuevo dentro de la "
    "ventana, se difiere la parte proporcional de la pérdida (criterio de la AEAT).",
    "Valores homogéneos son los del mismo ISIN: el mismo emisor con otro ISIN no cuenta.",
    "La ventana de la pérdida diferida se cuenta por meses de fecha a fecha, con los "
    "dos extremos dentro; si el día no existe en el mes, cuenta el último.",
    "El tipo medio efectivo del ahorro usa la cuota íntegra de esta cartera: el panel "
    "no modela las deducciones que la convierten en cuota líquida.",
    "La parte de base gravada en el extranjero se aproxima por el bruto del dividendo; "
    "la deducción por doble imposición nunca supera la cuota.",
    "Solo se deducen los gastos de administración y depósito; la gestión discrecional "
    "de carteras no es deducible.",
)
ETIQUETA_RESULTADO = ("estimación: solo la parte del ahorro; la declaración real incluye "
                      "el resto de rentas")
_EPS = 1e-9


def _r(x):
    return None if x is None else round(x, 2)


# Lo que integra el cajón de ganancias: las transmisiones y la parte que
# tributa de una disposición de la Cuenta Financia Europa (art. 95 ter.3).
_GANANCIAS = ("transmision", "disposicion_cuenta")


def _valor(h):
    if h["tipo"] in _GANANCIAS:
        return h.get("computable", h.get("resultado"))
    return h.get("rendimiento")


def _integrado(h):
    """Lo diferido de otras transmisiones que este hecho trae de vuelta (≤ 0)."""
    return sum(i["importe"] for i in h.get("perdida_integrada") or ())


def _cajon(h):
    return "ganancias" if h["tipo"] in _GANANCIAS else "rendimientos"


def _valor_gasto(h):
    imp = h.get("importe")
    return None if imp is None else -imp


def saldos_del_ano(hechos, ano):
    """Los dos cajones de un año, con lo que no se pudo valorar contado aparte."""
    out = {c: {"positivos": 0.0, "negativos": 0.0, "gastos": 0.0, "n": 0,
               "n_gastos": 0, "sin_valor": 0} for c in CAJONES}
    retenciones = 0.0
    for h in hechos:
        # Un traspaso entre IIC (art. 94) no es renta de ningún cajón: no hay
        # transmisión. Se lista aparte, en `traspasos`.
        # Una recompensa de cripto (F5) tampoco suma: su clasificación (art.
        # 25.2 ahorro o 25.4 general) está sin confirmar, y sumarla a un cajón
        # daría por resuelta una duda abierta. Se enseña aparte, en `cripto`.
        # Una herencia o donación recibida y unas acciones liberadas (F6) son
        # adquisiciones: no hay renta hasta que se transmiten.
        # Una transmisión dentro de la Cuenta Financia Europa no integra la
        # base hasta la disposición (art. 95 ter.3).
        if h.get("ano") != ano or h["tipo"] in ("traspaso", "recompensa",
                                                 "adquisicion_lucrativa", "liberadas",
                                                 "transmision_cuenta"):
            continue
        b = out[_cajon(h)]
        if h["tipo"] == "gasto":
            # Un gasto deducible no es un rendimiento negativo de ningún valor:
            # va a su propia línea, que es como la pide la declaración.
            b["n_gastos"] += 1
            v = _valor_gasto(h)
            if v is None:
                b["sin_valor"] += 1
            else:
                b["gastos"] += v
            continue
        b["n"] += 1
        v = _valor(h)
        if v is None:
            b["sin_valor"] += 1
            continue
        # Una pérdida diferida que vuelve es una pérdida del año, aunque llegue
        # dentro de una transmisión con ganancia: va a negativos por separado.
        integ = _integrado(h)
        propio = v - integ
        b["positivos" if propio >= 0 else "negativos"] += propio
        b["negativos"] += integ
        if h["tipo"] == "dividendo":
            retenciones += h.get("retencion") or 0.0
    for b in out.values():
        b["saldo"] = b["positivos"] + b["negativos"] + b["gastos"]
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


def ejercicio(hechos, ano, saldos=(), hoy=None):
    """El ejercicio `ano` completo: cajones, compensación, arrastre y cuota.

    `saldos` son los saldos negativos apuntados a mano (tabla
    `irpf_saldos_pendientes`): dicts con `ano_origen` (int o None), `cajon` e
    `importe` (positivo: la cuantía del saldo negativo que se generó ese año).
    `hoy` (AAAA-MM-DD) solo decide qué ventanas de R7 siguen abiertas; sin él,
    ninguna se da por abierta.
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
    _con_dividendos(out, hechos, ano)
    out["traspasos"] = traspasos_del_ano(hechos, ano)
    if any(t["why"] for t in out["traspasos"]):
        out["avisos"].append("Hay traspasos sin enlazar o sin coste completo: el coste "
                             "que hereda el destino no es exacto.")
    _con_cripto(out, hechos, ano, saldos, hoy)
    _con_lucrativas(out, hechos, ano)
    out["diferidas"] = diferidas(hechos, ano, hoy)
    if out["diferidas"]["provisionales"]:
        out["avisos"].append("Hay pérdidas de este ejercicio con la ventana de valores "
                             "homogéneos aún abierta: el saldo de ganancias y pérdidas "
                             "puede cambiar hasta que se cierre.")
    if sin_isin:
        # Sin ISIN no hay forma de saber si dos símbolos son el mismo valor: cada
        # uno lleva su propia cola FIFO, y si en realidad fueran homogéneos el
        # lote gastado podría no ser el más antiguo.
        out["avisos"].append("Homogeneidad sin confirmar en " + ", ".join(sin_isin)
                             + ": sin ISIN, cada símbolo lleva su propia cola FIFO.")
    return out


def _con_cripto(out, hechos, ano, saldos, hoy):
    """Añade el bloque «Criptomonedas» (F5): permutas y recompensas del año.

    Las recompensas no integran la base mientras su clasificación siga sin
    confirmar. Para que se vea qué está en juego, se enseña la base del ahorro
    con cada lectura: art. 25.2 (rendimiento del capital mobiliario, cajón de
    rendimientos del ahorro) o art. 25.4 (base general, que este panel no ve).
    """
    c = _cripto.del_ano(hechos, ano)
    rec = c["recompensas"]
    base = out["estimacion"]["base_liquidable"]["total"]
    alt = None
    if rec["lineas"] and not rec["sin_valor"]:
        # La lectura del 25.2: las mismas recompensas como rendimiento del
        # ahorro, sin retención y sin país extranjero, y el ejercicio de nuevo.
        como_rend = [dict(h, tipo="dividendo", bruto=h["importe"], retencion=0.0,
                          gastos=0.0, rendimiento=h["importe"], cobrado=h["importe"],
                          pais="ES", ret_origen=0.0, ret_es=0.0, why_desglose=None)
                     if h["tipo"] == "recompensa" else h for h in hechos]
        alt = ejercicio(como_rend, ano, saldos, hoy)["estimacion"]["base_liquidable"]["total"]
    why = (None if not rec["sin_valor"] else
           "hay recompensas sin valor en euros: la base con cada lectura no se puede saber")
    rec["si_art_25_2"] = {"base_ahorro": alt if rec["lineas"] else base, "why": why}
    rec["si_art_25_4"] = {"base_ahorro": base,
                          "base_general": None if rec["sin_valor"] else rec["total"],
                          "why": why}
    out["cripto"] = c
    hay = any(h.get("homogeneidad") == _cripto.HOMOGENEIDAD for h in hechos
              if h.get("ano") is not None and h["ano"] <= ano)
    if hay:
        out["supuestos"].extend(_cripto.SUPUESTOS)
    if rec["lineas"]:
        out["avisos"].append("Recompensas de criptomonedas con " + _cripto.CLASIFICACION
                             + ": no integran la base hasta que se confirme.")
    # Una permuta sin valor ya deja el ejercicio incompleto (es una transmisión
    # sin valor del cajón de ganancias). Una recompensa sin valor no toca la
    # base mientras no integre ninguna, así que solo se avisa.
    if rec["sin_valor"]:
        out["avisos"].append(f"{rec['sin_valor']} recompensa(s) de criptomonedas sin valor "
                             "en euros: su importe no se conoce.")


def _con_lucrativas(out, hechos, ano):
    """Añade donaciones, herencias, derechos y liberadas (R13, R14) y la DT 9ª (R15).

    Los resultados ya están en el cajón de ganancias (una donación y una venta
    de derechos son transmisiones); aquí solo se enseñan aparte, con lo que la
    ley deja sin computar.
    """
    luc = _lucrativas.del_ano(hechos, ano)
    out["lucrativas"] = luc
    if luc["donaciones"] or luc["recibidas"] or luc["derechos"] or luc["liberadas"]:
        out["supuestos"].extend(_lucrativas.SUPUESTOS)
    if any(x["why"] for x in luc["liberadas"]):
        out["avisos"].append("Hay acciones liberadas sin acciones antiguas en el libro: su "
                             "coste no se puede repartir.")
    if luc["pacto_sucesorio"]:
        out["avisos"].append("Se transmiten lotes heredados hace menos de cinco años: si la "
                             "herencia fue un pacto sucesorio con efectos de presente, el "
                             "valor y la fecha serían los del causante (art. 36), y el "
                             "resultado, otro.")
    out["abatimiento"] = _lucrativas.abatimiento(hechos, ano)
    for x in out["abatimiento"]:
        out["avisos"].append(f"{x['clave']} ({x['fecha']}): {_lucrativas.AVISO_DT9}.")


def _con_dividendos(out, hechos, ano):
    """Añade a `out` el bloque de dividendos (R10, R11) y lo que cambia la cuota.

    La deducción por doble imposición y el resultado dependen de la cuota, que
    es estimada; van bajo `estimacion`. Lo pagado en origen, los límites del
    convenio y lo retenido en España salen del libro.
    """
    est = out["estimacion"]
    cuota = est["cuota"]["total"] if est["cuota"] else None
    d = _dividendos.del_ano(hechos, ano, cuota, est["base_liquidable"]["total"])
    out["dividendos"] = d
    ddi = d["doble_imposicion"]["deduccion"]
    tras = None if (cuota is None or ddi is None) else _r(max(0.0, cuota - ddi))
    ret = d["retenciones_es"]["importe"]
    est["deduccion_doble_imposicion"] = ddi
    est["cuota_tras_deduccion"] = tras
    est["retenciones_a_cuenta"] = ret
    est["resultado_ahorro"] = None if (tras is None or ret is None) else _r(tras - ret)
    est["resultado_etiqueta"] = ETIQUETA_RESULTADO
    est["resultado_why"] = (
        None if est["resultado_ahorro"] is not None else
        "sin cuota estimada" if cuota is None else
        "sin deducción por doble imposición calculable" if ddi is None else
        "hay dividendos con la retención sin desglosar: no se sabe cuánto es español")
    n_sin = max(d["retenciones_es"]["sin_desglose"], d["doble_imposicion"]["sin_desglose"])
    if n_sin:
        out["avisos"].append(
            f"{n_sin} dividendo(s) con la retención total sin desglosar entre origen y "
            "España: no entran en la deducción por doble imposición ni en las retenciones "
            "españolas. El bruto sí integra la base.")
    sin_verificar = [p["pais"] for p in d["doble_imposicion"]["paises"]
                     if _dividendos.SIN_VERIFICAR in p["marcas"]]
    if sin_verificar:
        out["avisos"].append("Tipo de convenio pendiente de verificar en "
                             + ", ".join(sin_verificar) + ".")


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
                             # En positivo: lo que resta del cajón (art. 26.1 a).
                             "gastos_deducibles": _r(-cj["rendimientos"]["gastos"]),
                             "n_gastos": cj["rendimientos"]["n_gastos"],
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


def diferidas(hechos, ano, hoy=None):
    """R7 vista desde el ejercicio `ano`.

    generadas      transmisiones del año con parte de la pérdida diferida.
    integradas     pérdidas diferidas que vuelven este año, porque el FIFO llegó
                   al lote al que estaban atadas.
    en_suspenso    lo diferido que sigue atado a un lote a 31-12 de `ano`, por
                   transmisión de origen y por lote.
    provisionales  pérdidas del año computadas con la ventana todavía abierta.
    """
    fin = f"{int(ano)}-12-31"
    abierta = (lambda d: bool(hoy) and d is not None and str(hoy)[:10] <= d)
    trans = [h for h in hechos if h["tipo"] == "transmision"]
    hasta_fin = [h for h in trans if h.get("fecha") and h["fecha"][:10] <= fin]

    vuelto = {}
    for h in hasta_fin:
        for i in h.get("perdida_integrada") or ():
            k = (i["id_origen"], i["lote"]["id_movimiento"])
            vuelto[k] = vuelto.get(k, 0.0) + i["importe"]

    generadas, en_suspenso, provisionales = [], [], []
    for h in hasta_fin:
        d = h.get("perdida_diferida")
        if d and h.get("ano") == ano:
            generadas.append({"clave": h["clave"], "ticker": h["ticker"], "fecha": h["fecha"],
                              "importe": _r(d["importe"]), "qty": round(d["qty"], 6),
                              "hasta": d["hasta"]})
        for lote in (d or {}).get("lotes", ()):
            resto = lote["importe"] - vuelto.get((h["id_movimiento"], lote["id_movimiento"]), 0.0)
            if resto < -0.005:
                en_suspenso.append({
                    "clave": h["clave"], "ticker": h["ticker"], "fecha_transmision": h["fecha"],
                    "importe": _r(resto), "hasta": d["hasta"],
                    "lote": {"id_movimiento": lote["id_movimiento"], "fecha": lote["fecha"],
                             "ticker": lote["ticker"]},
                    "estado": (f"en suspenso hasta el {d['hasta']}" if abierta(d["hasta"])
                               else "se integra al transmitir el lote")})
        propio = (None if h.get("resultado") is None else
                  h["resultado"] - (d["importe"] if d else 0.0))
        if (h.get("ano") == ano and propio is not None and propio < -_EPS
                and abierta(h.get("ventana_hasta"))):
            provisionales.append({
                "clave": h["clave"], "ticker": h["ticker"], "fecha": h["fecha"],
                "importe": _r(propio), "hasta": h["ventana_hasta"],
                "texto": ("computable salvo adquisición de valores homogéneos hasta el "
                          + h["ventana_hasta"])})
    integradas = [{"clave": h["clave"], "ticker": h["ticker"], "fecha": h["fecha"],
                   "importe": _r(i["importe"]), "fecha_origen": i["fecha_origen"],
                   "lote": i["lote"]}
                  for h in trans if h.get("ano") == ano
                  for i in h.get("perdida_integrada") or ()]
    return {"generadas": generadas, "integradas": integradas,
            "en_suspenso": en_suspenso, "provisionales": provisionales}
