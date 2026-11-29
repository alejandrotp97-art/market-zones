"""El ejercicio fiscal: dos cajones (R2), compensación del 25 % (R3) y arrastre
de saldos negativos a 4 años (R4). Plan: docs/PLAN_FISCALIDAD.md, F1.

Los hechos se escriben a mano: es el formato público que devuelve
`cartera.irpf.lotes.hechos_fiscales`, y así cada regla se fija con cifras
redondas que se pueden comprobar con lápiz.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from cartera.irpf.ejercicio import ejercicio


def tr(ano, resultado, why=None):
    return {"tipo": "transmision", "ano": ano, "fecha": f"{ano}-06-01",
            "clave": "X", "ticker": "X", "resultado": resultado,
            "why": why, "homogeneidad": "ISIN"}


def rd(ano, rendimiento):
    return {"tipo": "dividendo", "ano": ano, "fecha": f"{ano}-06-01",
            "clave": "X", "ticker": "X", "bruto": rendimiento,
            "retencion": 0.0, "rendimiento": rendimiento, "why": None}


def pend(e):
    return {(p["ano_origen"], p["cajon"]): p["restante"] for p in e["arrastre"]["pendientes"]}


# ── R2: dos cajones ───────────────────────────────────────────────────────
def test_los_dos_cajones_se_integran_por_separado():
    e = ejercicio([tr(2025, 300.0), tr(2025, -100.0), rd(2025, 50.0)], 2025)
    assert e["exacto"]["ganancias"]["saldo"] == 200.0
    assert e["exacto"]["ganancias"]["ganancias"] == 300.0
    assert e["exacto"]["ganancias"]["perdidas"] == -100.0
    assert e["exacto"]["rendimientos"]["saldo"] == 50.0
    assert e["estimacion"]["base_liquidable"]["total"] == 250.0


# ── R3: compensación cruzada con límite del 25 % ─────────────────────────
def test_perdida_patrimonial_contra_rendimientos_hasta_el_25_por_ciento():
    e = ejercicio([rd(2025, 1000.0), tr(2025, -600.0)], 2025)
    assert e["compensacion"]["ganancias_contra_rendimientos"] == 250.0
    assert e["estimacion"]["base_liquidable"]["rendimientos"] == 750.0
    assert e["estimacion"]["base_liquidable"]["ganancias"] == 0.0
    assert pend(e) == {(2025, "ganancias"): 350.0}


def test_rendimiento_negativo_contra_ganancias_hasta_el_25_por_ciento():
    e = ejercicio([rd(2025, -400.0), tr(2025, 1000.0)], 2025)
    assert e["compensacion"]["rendimientos_contra_ganancias"] == 250.0
    assert e["estimacion"]["base_liquidable"]["ganancias"] == 750.0
    assert pend(e) == {(2025, "rendimientos"): 150.0}


def test_por_debajo_del_limite_se_compensa_entero():
    e = ejercicio([rd(2025, 1000.0), tr(2025, -100.0)], 2025)
    assert e["compensacion"]["ganancias_contra_rendimientos"] == 100.0
    assert e["estimacion"]["base_liquidable"]["total"] == 900.0
    assert pend(e) == {}


# ── R4: arrastre a cuatro años, por año de origen y cajón ────────────────
def test_el_arrastre_se_aplica_primero_en_su_cajon_y_luego_con_el_25():
    hechos = [tr(2022, -1000.0), tr(2023, 300.0), rd(2023, 400.0)]
    e = ejercicio(hechos, 2023)
    aplicado = {(a["ano_origen"], a["contra"]): a["importe"] for a in e["arrastre"]["aplicado"]}
    assert aplicado == {(2022, "ganancias"): 300.0, (2022, "rendimientos"): 100.0}
    assert e["estimacion"]["base_liquidable"]["total"] == 300.0
    assert pend(e) == {(2022, "ganancias"): 600.0}


def test_el_limite_del_25_es_conjunto_para_el_ano_y_el_arrastre():
    """2024: la pérdida del propio año gasta 200 del cupo de 250; al saldo de
    2022 solo le quedan 50."""
    hechos = [tr(2022, -1000.0), tr(2023, 300.0), rd(2023, 400.0),
              tr(2024, -200.0), rd(2024, 1000.0)]
    e = ejercicio(hechos, 2024)
    assert e["compensacion"]["ganancias_contra_rendimientos"] == 200.0
    assert e["estimacion"]["base_liquidable"]["rendimientos"] == 750.0
    assert pend(e) == {(2022, "ganancias"): 550.0}


def test_los_saldos_se_aplican_del_mas_antiguo_al_mas_nuevo():
    e = ejercicio([tr(2021, -300.0), tr(2022, -300.0), tr(2023, 400.0)], 2023)
    assert pend(e) == {(2022, "ganancias"): 200.0}


def test_un_saldo_caduca_el_quinto_ano():
    hechos = [tr(2020, -1000.0)]
    e24 = ejercicio(hechos, 2024)
    assert e24["arrastre"]["caduca_este_ano"] == [
        {"ano_origen": 2020, "cajon": "ganancias", "importe": 1000.0}]
    e25 = ejercicio([*hechos, tr(2025, 500.0)], 2025)
    assert pend(e25) == {}
    assert e25["estimacion"]["base_liquidable"]["total"] == 500.0


def test_lo_declarado_sustituye_a_lo_calculado_del_mismo_ano_y_cajon():
    """Si hay un saldo apuntado para 2022/ganancias, el del libro no se suma
    encima: contarlo dos veces bajaría la base sin respaldo."""
    saldos = [{"id": 1, "ano_origen": 2022, "cajon": "ganancias", "importe": 400.0}]
    e = ejercicio([tr(2022, -1000.0), tr(2023, 100.0)], 2023, saldos)
    assert pend(e) == {(2022, "ganancias"): 300.0}


def test_un_saldo_anterior_al_libro_entra_en_la_cadena():
    saldos = [{"id": 1, "ano_origen": 2019, "cajon": "ganancias", "importe": 400.0}]
    e = ejercicio([tr(2023, 100.0)], 2023, saldos)
    assert pend(e) == {(2019, "ganancias"): 300.0}
    assert e["arrastre"]["caduca_este_ano"] == [
        {"ano_origen": 2019, "cajon": "ganancias", "importe": 300.0}]


def test_el_saldo_sin_ano_se_aplica_al_final_y_se_avisa():
    saldos = [{"id": 1, "ano_origen": None, "cajon": "ganancias", "importe": 500.0}]
    e = ejercicio([tr(2021, -100.0), tr(2025, 300.0)], 2025, saldos)
    aplicado = [(a["ano_origen"], a["importe"]) for a in e["arrastre"]["aplicado"]]
    assert aplicado == [(2021, 100.0), (None, 200.0)]
    assert pend(e) == {(None, "ganancias"): 300.0}
    assert any("sin año" in a for a in e["avisos"])


# ── null no es cero ──────────────────────────────────────────────────────
def test_un_hecho_sin_euros_deja_el_ejercicio_incompleto_y_sin_cuota():
    e = ejercicio([tr(2025, 1000.0), tr(2025, None, why="sin tipo de cambio")], 2025)
    assert e["completo"] is False
    assert e["exacto"]["ganancias"]["saldo"] == 1000.0     # lo que sí se sabe
    assert e["estimacion"]["cuota"] is None
    assert e["estimacion"]["why"]


def test_un_hecho_sin_fecha_deja_incompletos_todos_los_ejercicios():
    e = ejercicio([tr(2025, 100.0), tr(None, 50.0)], 2025)
    assert e["completo"] is False and e["sin_fecha"] == 1


def test_la_cuota_es_una_estimacion_partida_en_estatal_y_autonomica():
    e = ejercicio([tr(2025, 10000.0)], 2025)
    c = e["estimacion"]["cuota"]
    # 6000×19 % + 4000×21 % = 1140 + 840 = 1980, mitad y mitad
    assert c["total"] == pytest.approx(1980.0)
    assert c["estatal"] == pytest.approx(990.0) and c["autonomica"] == pytest.approx(990.0)
    assert "estimación" in e["estimacion"]["etiqueta"]


def test_un_ano_sin_escala_no_tiene_cuota():
    e = ejercicio([tr(2010, 100.0)], 2010)
    assert e["estimacion"]["cuota"] is None and e["estimacion"]["why"]
