"""Probabilidad de recesión del NBER: logística ajustada sobre el historial.

Lo que se protege: que el modelo aprenda el sentido de cada dato, que no se
entrene con los meses que el NBER aún no ha fechado, que sin USREC o sin
ninguna recesión que aprender no invente una probabilidad, que la validación
sea fuera de muestra (cada bloque predicho por un modelo que no lo vio) y que
la tarjeta deje de llamar «Recesión» a una desaceleración.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from macro import build as B
from macro import cycle as C
from macro import recession as R


def _hist():
    """Historial sintético 2000-06 → 2025-12: recesión cuando el paro sube y el CLI se hunde."""
    out, usrec = [], []
    for i, month in enumerate(C._months("2000-06", "2025-12")):
        bad = month[:4] in ("2001", "2008", "2020")
        out.append({"month": month, "sahm": 0.8 if bad else 0.1 + (i % 3) * 0.05,
                    "level": 98.5 if bad else 100.3 + (i % 5) * 0.1,
                    "composite": -0.5 if bad else 0.3})
        usrec.append((f"{month}-01", 1.0 if bad else 0.0))
    return out, usrec


def test_aprende_el_sentido_de_los_datos():
    hist, usrec = _hist()
    est = R.estimate(hist, usrec, {"sahm": 0.9, "cli_lvl": -1.5, "composite": -0.6})
    calma = R.estimate(hist, usrec, {"sahm": 0.1, "cli_lvl": 0.5, "composite": 0.3})
    assert est["prob"] > 0.8 and calma["prob"] < 0.1


def test_no_entrena_con_los_meses_que_el_nber_no_ha_fechado():
    hist, usrec = _hist()
    est = R.estimate(hist, usrec, {"sahm": 0.1, "cli_lvl": 0.5, "composite": 0.3})
    # USREC pone 0 provisional en los últimos meses: el NBER fecha con ~1 año de retraso
    assert est["trained_through"] == "2024-12"
    assert est["n"] == len(C._months("2000-06", "2024-12"))
    assert est["positives"] == 36


def test_valida_fuera_de_muestra_y_lo_compara_con_la_tasa_base():
    hist, usrec = _hist()
    est = R.estimate(hist, usrec, {"sahm": 0.1, "cli_lvl": 0.5, "composite": 0.3})
    assert est["brier_oos"] < est["brier_base"]
    assert [b["from"] for b in est["blocks"]] == ["2000-06", "2005-01", "2013-01"]


def test_sin_usrec_o_sin_recesiones_no_hay_probabilidad():
    hist, usrec = _hist()
    x = {"sahm": 0.1, "cli_lvl": 0.5, "composite": 0.3}
    assert R.estimate(hist, None, x) is None
    assert R.estimate(hist, [(d, 0.0) for d, _ in usrec], x) is None
    assert R.estimate(hist, usrec, {"sahm": None, "cli_lvl": 0.5, "composite": 0.3}) is None


def test_el_cuadrante_arriba_y_cayendo_se_llama_desaceleracion():
    # La clave interna no cambia (la foto y los colores la usan); sí el nombre.
    assert dict(C.PHASES)["recesion"] == "Desaceleración"


def test_la_foto_lleva_la_probabilidad_de_recesion_y_no_trata_usrec_como_indicador():
    hist, usrec = _hist()
    cli = [(f"{m}-01", h["level"]) for m, h in ((h["month"], h) for h in hist)]
    data = {"CLI:USA": cli, "SAHMREALTIME": [(d, h["sahm"]) for (d, _), h in zip(cli, hist, strict=True)],
            "USREC": usrec + [("2026-01-01", 0.0)]}
    snap = B.snapshot(data, [], [], today="2025-12-31", now=0.0)
    assert 0 <= snap["recession"]["prob"] <= 1
    assert snap["as_of"] == "2025-12-01"          # USREC no mueve la fecha de la foto
    json.dumps(snap)
    sin = B.snapshot({k: v for k, v in data.items() if k != "USREC"}, [], [], today="2025-12-31", now=0.0)
    assert sin["recession"] is None


def test_la_foto_descarga_usrec():
    assert "USREC" in B.FRED_FETCH
