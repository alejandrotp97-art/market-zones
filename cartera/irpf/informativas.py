"""Modelos 720 y 721: vigilancia de la obligación de informar (R16, fase F6).

Solo DESCRIBE si, con lo que hay en el libro, el umbral se supera: «obligación
de presentar: sí, no o indeterminado». No calcula ninguna sanción: la STJUE de
27-01-2022 (C-788/19) declaró desproporcionado el régimen sancionador del 720,
y la Ley 5/2022 lo sustituyó. Tampoco decide nada por la persona.

Reglas leídas en el RGAT (RD 1065/2007, BOE-A-2007-15984, consolidado), que
desarrolla la DA 18ª de la LGT (BOE-A-2003-23186):

- Art. 42 bis (cuentas): «No existirá obligación de informar sobre ninguna
  cuenta cuando los saldos a 31 de diciembre [...] no superen, conjuntamente,
  los 50.000 euros, y la misma circunstancia concurra en relación con los
  saldos medios» del último trimestre. El libro no guarda cuentas: el bloque
  sale indeterminado, con su `why`.
- Art. 42 ter (valores, IIC, seguros): «Cuando los valores a los que se
  refieren cada uno de los apartados 1.b), 1.c) y 1.d), el valor liquidativo
  a que se refiere el apartado 2 [IIC], el valor de rescate [...] no superen,
  conjuntamente, el importe de 50.000 euros.» Es UN umbral para todo el
  bloque, sumado entre todas las entidades, no uno por entidad. Valoración:
  las IIC por su «valor liquidativo a 31 de diciembre» (apartado 2); el resto
  «conforme a las reglas establecidas en la Ley 19/1991» (apartado 6), cuyos
  arts. 13 y 15 valoran los valores negociados «según su valor de negociación
  media del cuarto trimestre de cada año».
- Art. 42 quater (monedas virtuales, modelo 721): saldos a 31 de diciembre
  valorados en euros con «la cotización a 31 de diciembre»; no hay obligación
  si «no superen, conjuntamente, los 50.000 euros». Están en el extranjero
  cuando el custodio no tiene que presentar la información de la DA 13ª.6
  LIRPF (apartado 2).
- Art. 54 bis (inmuebles): mismo umbral conjunto. El libro no los guarda.
- Años siguientes (42 bis.5, 42 ter.5, 42 quater.6, 54 bis.7): la
  presentación «sólo será obligatoria cuando el valor conjunto [...] hubiese
  experimentado un incremento superior a 20.000 euros respecto del que
  determinó la presentación de la última declaración», y «en todo caso»
  cuando se hubiese extinguido la titularidad a 31 de diciembre.
- Plazo: «entre el 1 de enero y el 31 de marzo del año siguiente».
"""
from __future__ import annotations

from ..parsing import instrument_kind, signo_titulos
from ..positions import fx_lookup
from . import cripto as _cripto
from .normativa import PARAMETROS

_EPS = 1e-9
PLAZO = "del 1 de enero al 31 de marzo de {ano}"
ETIQUETA = ("descriptivo: si el umbral se supera con los datos de este libro; "
            "no es asesoramiento fiscal")
NOTA_SANCIONES = ("Sin cálculo de sanciones: la STJUE de 27-01-2022 (C-788/19) declaró "
                  "desproporcionado el régimen sancionador del modelo 720 y la Ley 5/2022 "
                  "lo sustituyó.")
SUPUESTOS = (
    "«Situado en el extranjero» se lee por el país de la entidad apuntada para cada valor; "
    "en las IIC el RGAT habla de instituciones situadas en el extranjero, que también puede "
    "leerse por el domicilio del fondo.",
    "En las monedas virtuales cuenta si el custodio no presenta la información de la DA 13ª.6 "
    "LIRPF (RGAT 42 quater.2); el país apuntado lo aproxima.",
    "Cada valor está en una sola entidad.",
    "Las acciones y la deuda negociadas van por la media de los cierres diarios del 4.º "
    "trimestre por el saldo a 31-12; las IIC, ETF incluidos, por el último cierre a 31-12 como "
    "valor liquidativo.",
    "La extinción de la titularidad obliga solo si consta una declaración anterior del bloque.",
)
IIC = ("Fondo", "ETF")
FUERA_DEL_LIBRO = {
    "cuentas": "el libro no guarda cuentas: el saldo a 31-12 y el saldo medio del 4.º "
               "trimestre (RGAT art. 42 bis.2 d) no se pueden calcular aquí",
    "inmuebles": "el libro no guarda inmuebles (RGAT art. 54 bis)",
}
BLOQUES = (
    ("720", "cuentas", "Cuentas en entidades situadas en el extranjero", "RGAT art. 42 bis"),
    ("720", "valores", "Valores, IIC y seguros situados en el extranjero", "RGAT art. 42 ter"),
    ("720", "inmuebles", "Inmuebles situados en el extranjero", "RGAT art. 54 bis"),
    ("721", "monedas_virtuales", "Monedas virtuales situadas en el extranjero",
     "RGAT art. 42 quater"),
)


def _r(x):
    return None if x is None else round(x, 2)


def _situacion(ent):
    pais = str((ent or {}).get("pais") or "").strip().upper()
    if not pais:
        return "sin entidad", None
    return ("España" if pais == "ES" else "extranjero"), pais


def _cierres(market, t):
    f = getattr(market, "price_series", None)
    s = f(t) if f else None
    if s is None or not len(s):
        return None
    return [(d.date().isoformat(), float(v)) for d, v in zip(s.index, s.values, strict=True)]


def _lineas_valores(movs, ano, market, entidades, abierto):
    fin, ini, t4 = f"{ano}-12-31", f"{ano - 1}-12-31", f"{ano}-10-01"
    por = {}
    for m in movs:
        if not _cripto.es_cripto(m) and m.get("ticker"):
            por.setdefault(m["ticker"], []).append(m)
    ccy, fx_on = fx_lookup(market, set(por))
    out = []
    for t, ms in sorted(por.items()):
        firmados = [(str(m.get("date") or "")[:10], float(m.get("quantity") or 0.0)
                     * signo_titulos(m["side"])) for m in ms if signo_titulos(m["side"])]
        qty = sum(d for f, d in firmados if f and f <= fin)
        antes = sum(d for f, d in firmados if f and f <= ini)
        entra = any(d > 0 and ini < f <= fin for f, d in firmados)
        extinguida = qty <= _EPS and (antes > _EPS or entra)
        if qty <= _EPS and not extinguida:
            continue
        kind = instrument_kind(t, next((m.get("kind") for m in reversed(ms) if m.get("kind")), ""))
        regla = "valor a 31-12" if kind in IIC else "media del 4.º trimestre"
        sit, pais = _situacion(entidades.get(t))
        v31 = media = None
        why = None
        if qty <= _EPS:
            v31 = media = 0.0
        elif abierto:
            why = "el ejercicio no ha terminado"
        elif any(not f for f, _ in firmados):
            why = "hay movimientos sin fecha: el saldo a 31-12 no es seguro"
        else:
            cierres = _cierres(market, t)
            hasta = [(f, v) for f, v in cierres or () if f <= fin]
            if not hasta:
                why = f"sin precio de {t} a 31-12"
            else:
                fx = fx_on(ccy.get(t), fin)
                if fx is None:
                    why = "sin tipo de cambio a 31-12"
                else:
                    v31 = qty * hasta[-1][1] * fx
                    t4d = [(f, v) for f, v in hasta if f >= t4]
                    fxs = [fx_on(ccy.get(t), f) for f, _ in t4d]
                    if t4d and all(x is not None for x in fxs):
                        media = qty * sum(v * x for (_, v), x in zip(t4d, fxs, strict=True)) / len(t4d)
        valor = v31 if regla == "valor a 31-12" else media
        if valor is None and why is None:
            why = "sin cotizaciones del 4.º trimestre"
        out.append({"clave": t, "ticker": t, "kind": kind,
                    "entidad": (entidades.get(t) or {}).get("entidad"), "pais": pais,
                    "situacion": sit, "qty": round(qty, 6), "regla": regla,
                    "valor_31_12": _r(v31), "media_t4": _r(media), "valor": _r(valor),
                    "extinguida": extinguida, "why": why})
    return out


def _lineas_cripto(movs, ano, market, entidades, hoy):
    """Saldos a 31-12 por moneda y custodio, de `cripto.saldos_fin_de_ano` (F5)."""
    previos = {(s["moneda"], s["custodio"]): s["qty"]
               for s in _cripto.saldos_fin_de_ano(movs, ano - 1, market, hoy=hoy)}
    ahora = _cripto.saldos_fin_de_ano(movs, ano, market, hoy=hoy)
    vistos = {(s["moneda"], s["custodio"]) for s in ahora}
    ahora += [{"moneda": mo, "custodio": cu, "qty": 0.0, "valor_31_12": 0.0, "why": None}
              for (mo, cu), q in previos.items() if q > _EPS and (mo, cu) not in vistos]
    out = []
    for s in ahora:
        clave = f"custodio:{s['custodio']}"
        sit, pais = _situacion(entidades.get(clave))
        cero = s["qty"] <= _EPS
        out.append({"clave": clave, "ticker": s["moneda"], "kind": _cripto.KIND,
                    "entidad": (entidades.get(clave) or {}).get("entidad"), "pais": pais,
                    "situacion": sit, "qty": s["qty"], "regla": "valor a 31-12",
                    "valor_31_12": 0.0 if cero else s["valor_31_12"], "media_t4": None,
                    "valor": 0.0 if cero else s["valor_31_12"],
                    "extinguida": cero and previos.get((s["moneda"], s["custodio"]), 0.0) > _EPS,
                    "why": None if cero else s["why"]})
    return out


def _ultimo(declarados, modelo, bloque, ano):
    previos = [d for d in declarados if d["modelo"] == modelo and d["bloque"] == bloque
               and int(d["ano"]) < ano]
    if not previos:
        return None
    d = max(previos, key=lambda d: int(d["ano"]))
    return {"ano": int(d["ano"]), "valor": float(d["valor"])}


def _bloque(meta, lineas, ano, declarados, abierto):
    modelo, bloque, nombre, articulo = meta
    umbral, inc = PARAMETROS["umbral_720_721"], PARAMETROS["incremento_720_721"]
    base = {"modelo": modelo, "bloque": bloque, "nombre": nombre, "articulo": articulo,
            "umbral": umbral, "plazo": PLAZO.format(ano=ano + 1)}
    if bloque in FUERA_DEL_LIBRO:
        return {**base, "valor": None, "supera_umbral": None, "ultimo_declarado": None,
                "incremento": None, "extinguidas": [], "sin_entidad": [], "excluidas_es": [],
                "lineas": [], "obligacion": "indeterminado", "motivo": None,
                "why": FUERA_DEL_LIBRO[bloque]}
    fuera = [x for x in lineas if x["situacion"] == "extranjero"]
    sin_ent = sorted({x["clave"] for x in lineas if x["situacion"] == "sin entidad"})
    faltan = [x for x in fuera if x["valor"] is None]
    conocido = sum(x["valor"] for x in fuera if x["valor"] is not None)
    pendiente = bool(faltan or sin_ent)
    supera = True if conocido > umbral else (None if pendiente else False)
    ult = _ultimo(declarados, modelo, bloque, ano)
    valor = None if pendiente else conocido
    extinguidas = sorted({x["clave"] for x in fuera if x["extinguida"]})
    why = ("el ejercicio no ha terminado" if abierto else
           "falta el valor de " + ", ".join(x["clave"] for x in faltan)
           + f" ({faltan[0]['why']})" if faltan else
           "falta la entidad y su país de " + ", ".join(sin_ent) if sin_ent else None)
    if abierto:
        ob, motivo = "indeterminado", None
    elif ult and extinguidas:
        ob, motivo = "sí", ("titularidad extinguida a 31-12 tras una declaración anterior: "
                            + ", ".join(extinguidas))
    elif supera is False:
        ob, motivo = "no", "el valor conjunto no supera 50.000 €"
    elif supera is None:
        ob, motivo = "indeterminado", None
    elif ult is None:
        ob, motivo = "sí", "el valor conjunto supera 50.000 € y no consta declaración anterior"
    elif conocido - ult["valor"] > inc:
        ob, motivo = "sí", (f"el valor conjunto sube más de 20.000 € respecto del declarado "
                            f"en {ult['ano']}")
    elif pendiente:
        ob, motivo = "indeterminado", None
    else:
        ob, motivo = "no", (f"supera 50.000 €, pero no sube más de 20.000 € respecto del "
                            f"declarado en {ult['ano']}")
    return {**base, "valor": _r(valor), "supera_umbral": supera, "ultimo_declarado": ult,
            "incremento": None if (valor is None or ult is None) else _r(valor - ult["valor"]),
            "extinguidas": extinguidas, "sin_entidad": sin_ent,
            "excluidas_es": sorted({x["clave"] for x in lineas if x["situacion"] == "España"}),
            "lineas": lineas, "obligacion": ob, "motivo": motivo, "why": why}


def modelos_720_721(movs, ano, market, entidades=None, declarados=(), hoy=None):
    """Los cuatro bloques del 720/721 del ejercicio `ano`.

    `entidades`: {clave: {"entidad", "pais"}}, donde la clave es el ticker de
    un valor o `custodio:<nombre>` para las monedas virtuales (p. ej.
    `custodio:OKX`). `declarados`: [{ano, modelo, bloque, valor}], el valor que
    determinó cada declaración presentada. `hoy` (AAAA-MM-DD) dice si el año
    sigue abierto; sin él, se da por cerrado.
    """
    ano, entidades = int(ano), entidades or {}
    abierto = bool(hoy) and str(hoy)[:10] <= f"{ano}-12-31"
    lineas = {"valores": _lineas_valores(movs, ano, market, entidades, abierto),
              "monedas_virtuales": _lineas_cripto(movs, ano, market, entidades, hoy)}
    return {"ano": ano, "etiqueta": ETIQUETA, "nota_sanciones": NOTA_SANCIONES,
            "supuestos": list(SUPUESTOS),
            "bloques": [_bloque(b, lineas.get(b[1], []), ano, list(declarados), abierto)
                        for b in BLOQUES]}
