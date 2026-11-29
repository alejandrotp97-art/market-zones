"""Dividendos y deducción por doble imposición internacional (R10, R11; F3).

Qué separa este módulo y por qué
--------------------------------
Lo retenido a un dividendo extranjero son DOS cosas que la declaración trata
por caminos distintos:

- la retención española es un pago a cuenta: resta de la cuota diferencial,
  como cualquier otra retención (art. 79 LIRPF);
- el impuesto pagado en el país de origen no es un pago a cuenta de nada: da
  derecho a la deducción del art. 80, con dos límites.

Sumarlos daría una «retención» que no existe en ningún modelo. Por eso cada
dividendo lleva las dos por separado y, si no se sabe el reparto (lo apuntado
antes de F3, con solo `fee`), ninguna de las dos se inventa.

Art. 80 LIRPF (BOE-A-2006-20764, redacción en vigor desde el 01/01/2015, leída
en el texto consolidado del BOE en esta sesión), literal:

    «1. Cuando entre las rentas del contribuyente figuren rendimientos o
    ganancias patrimoniales obtenidos y gravados en el extranjero, se deducirá
    la menor de las cantidades siguientes:
    a) El importe efectivo de lo satisfecho en el extranjero por razón de un
    impuesto de naturaleza idéntica o análoga a este impuesto o al Impuesto
    sobre la Renta de no Residentes sobre dichos rendimientos o ganancias
    patrimoniales.
    b) El resultado de aplicar el tipo medio efectivo de gravamen a la parte de
    base liquidable gravada en el extranjero.
    2. A estos efectos, el tipo medio efectivo de gravamen será el resultado de
    multiplicar por 100 el cociente obtenido de dividir la cuota líquida total
    por la base liquidable. A tal fin, se deberá diferenciar el tipo de gravamen
    que corresponda a las rentas generales y del ahorro, según proceda. El tipo
    de gravamen se expresará con dos decimales.»

«Lo satisfecho en el extranjero» es lo que el convenio permite cobrar al país
de origen: lo retenido por encima del tipo del convenio no es un impuesto que
España deba corregir, sino un exceso que se reclama allí. Se enseña aparte
como «recuperable en origen, no deducible aquí».

Desde 2015 no hay exención de los primeros 1.500 € de dividendos (Ley 26/2014):
no se modela porque ya no existe.
"""
from __future__ import annotations

_EPS = 1e-9

# Tipo máximo que el convenio deja retener en origen a una PERSONA FÍSICA
# residente en España por dividendos de cartera (sin participación
# significativa). Cada cifra se ha leído en el texto consolidado del BOE del
# convenio en esta sesión (2026-11-29); la cita es el artículo exacto. Una
# entrada que no se haya leído así va con `verificado: False` y la pantalla la
# enseña como «pendiente de verificar».
CONVENIOS = {
    "US": {"tipo": 0.15, "verificado": True,
           "fuente": "BOE-A-1990-30940, art. 10.2 b)",
           "nota": "Convenio con EE. UU. de 1990, con el Protocolo de 2013 ya consolidado."},
    "DE": {"tipo": 0.15, "verificado": True,
           "fuente": "BOE-A-2012-10212, art. 10.2 b)", "nota": ""},
    "FR": {"tipo": 0.15, "verificado": True,
           "fuente": "BOE-A-1997-12729, art. 10.2 a)", "nota": ""},
    "GB": {"tipo": 0.10, "verificado": True,
           "fuente": "BOE-A-2014-5171, art. 10.2 a) (i)",
           "nota": "15 % si el dividendo sale de rentas inmobiliarias exentas de un "
                   "vehículo de inversión (art. 10.2 a) ii); aquí se usa el general."},
    "NL": {"tipo": 0.15, "verificado": True,
           "fuente": "BOE-A-1972-1469, art. 10.2", "nota": ""},
    "CH": {"tipo": 0.15, "verificado": True,
           "fuente": "BOE-A-1967-3470, art. 10.2 a)", "nota": ""},
}

RECUPERABLE = "recuperable en origen, no deducible aquí"
SIN_CONVENIO = "sin tipo de convenio"
SIN_VERIFICAR = "tipo de convenio pendiente de verificar"
SIN_PAIS = "sin país: no se puede aplicar el tipo de convenio"


def _r(x):
    return None if x is None else round(x, 2)


def tipo_medio(cuota, base):
    """Tipo medio efectivo del ahorro, en %, con dos decimales (art. 80.2).

    Se redondea ANTES de aplicarlo porque así lo dice la ley: la deducción se
    calcula con el tipo ya expresado con dos decimales, no con el cociente.
    """
    if cuota is None or base is None or base <= _EPS:
        return None
    return round(cuota / base * 100, 2)


def _pais(codigo, h_list, tm, convenios):
    bruto = sum(h["bruto"] for h in h_list)
    pagado = sum(h["ret_origen"] for h in h_list)
    c = convenios.get(codigo) if codigo else None
    marcas = []
    if codigo is None:
        marcas.append(SIN_PAIS)
    elif c is None:
        marcas.append(SIN_CONVENIO)
    elif not c["verificado"]:
        marcas.append(SIN_VERIFICAR)
    lim_conv = c["tipo"] * bruto if c else None
    admisible = min(pagado, lim_conv) if lim_conv is not None else pagado
    recuperable = (pagado - admisible) if lim_conv is not None else None
    if recuperable is not None and recuperable > 0.005:
        marcas.append(RECUPERABLE)
    lim_tm = tm / 100 * bruto if tm is not None else None
    deduccion = min(admisible, lim_tm) if lim_tm is not None else None
    return {
        "pais": codigo, "n": len(h_list), "bruto": _r(bruto), "pagado": _r(pagado),
        "convenio": (None if c is None else {"tipo": c["tipo"], "fuente": c["fuente"],
                                             "verificado": c["verificado"],
                                             "nota": c.get("nota") or ""}),
        "limite_convenio": _r(lim_conv), "recuperable_en_origen": _r(recuperable),
        "limite_tipo_medio": _r(lim_tm), "deduccion": _r(deduccion),
        "marcas": marcas, "_deduccion": deduccion,
    }


def del_ano(hechos, ano, cuota, base, convenios=None):
    """Dividendos, retenciones españolas y art. 80 del ejercicio `ano`.

    `cuota` y `base` son la cuota íntegra y la base liquidable del ahorro que
    ya estimó `ejercicio`; si no hay cuota, el tipo medio no existe y la
    deducción queda en None con su `why`, pero lo pagado y los límites del
    convenio (que salen del libro) se enseñan igual.
    """
    convenios = CONVENIOS if convenios is None else convenios
    tm = tipo_medio(cuota, base)
    divs = [h for h in hechos if h.get("ano") == ano and h["tipo"] == "dividendo"
            and h.get("bruto") is not None]
    gastos = [h for h in hechos if h.get("ano") == ano and h["tipo"] == "gasto"]

    ret_es = sum(h["ret_es"] for h in divs if h.get("ret_es") is not None)
    sin_es = sum(1 for h in divs if h.get("ret_es") is None)
    grupos, sin_origen = {}, 0
    for h in divs:
        if h.get("pais") == "ES":
            continue
        if h.get("ret_origen") is None:
            sin_origen += 1
            continue
        grupos.setdefault(h.get("pais"), []).append(h)
    paises = [_pais(k, v, tm, convenios)
              for k, v in sorted(grupos.items(), key=lambda kv: (kv[0] is None, kv[0] or ""))]

    sin_limite = None
    if paises and all(p["_deduccion"] is not None for p in paises):
        sin_limite = sum(p["_deduccion"] for p in paises)
    elif not paises:
        sin_limite = 0.0
    if not paises:
        aplicada = 0.0        # ningún dividendo extranjero desglosado
    elif sin_limite is not None and cuota is not None:
        aplicada = min(sin_limite, max(0.0, cuota))
    elif cuota is not None and cuota <= _EPS:
        aplicada = 0.0        # sin cuota no hay nada de lo que deducir
    else:
        aplicada = None
    for p in paises:
        del p["_deduccion"]
    why = (None if aplicada is not None else
           "sin cuota estimada: no hay tipo medio efectivo con el que limitar")
    return {
        "gastos_deducibles": [{"fecha": g["fecha"], "ticker": g["ticker"],
                               "importe": _r(g["importe"]), "nota": g.get("nota"),
                               "why": g.get("why")} for g in gastos],
        "retenciones_es": {"importe": _r(ret_es) if sin_es == 0 else None,
                           "conocidas": _r(ret_es), "completas": sin_es == 0,
                           "sin_desglose": sin_es},
        "doble_imposicion": {
            "tipo_medio": tm, "paises": paises, "sin_desglose": sin_origen,
            "deduccion_sin_limite": _r(sin_limite), "deduccion": _r(aplicada),
            "limitada_a_cuota": bool(sin_limite is not None and aplicada is not None
                                     and aplicada < sin_limite - 0.005),
            "why": why,
        },
    }
