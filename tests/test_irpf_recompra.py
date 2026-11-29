"""F2 · R7: la pérdida diferida por adquisición de valores homogéneos.

LIRPF art. 33.5 f) y g): una pérdida no se computa si se adquieren valores
homogéneos en los dos meses anteriores o posteriores (un año si no cotizan), y
se integra cuando se transmiten esos valores. Plan: docs/PLAN_FISCALIDAD.md, F2.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from test_irpf_lotes import FakeMarket, mov, transmisiones

from cartera.irpf.ejercicio import ejercicio
from cartera.irpf.lotes import hechos_fiscales, publicar, sumar_meses

ETF = "IE00B4L5Y983.DE"       # cotizado: ventana de 2 meses
FONDO = "0P0001CLDK.F"        # no cotizado: ventana de 1 año


def trans(movs):
    return transmisiones(hechos_fiscales(movs, FakeMarket()))


def perdida_con_adquisicion(fecha_nueva, tk=ETF, q_nueva=10):
    """10 a 100, transmitidos a 50 el 10-03-2025 (−500), y otra adquisición."""
    return [mov(1, "buy", 10, 100.0, "2025-01-10", tk),
            mov(2, "sell", 10, 50.0, "2025-03-10", tk),
            mov(3, "buy", q_nueva, 60.0, fecha_nueva, tk)]


# ── la aritmética de meses ────────────────────────────────────────────────
@pytest.mark.parametrize("fecha, meses, esperado", [
    ("2025-03-31", -2, "2025-01-31"),
    ("2025-04-30", -2, "2025-02-28"),
    ("2025-12-31", 2, "2026-02-28"),
    ("2027-12-31", 2, "2028-02-29"),
    ("2025-03-10", 12, "2026-03-10"),
    ("2025-01-15", -2, "2024-11-15"),
])
def test_los_meses_se_cuentan_de_fecha_a_fecha_y_el_dia_que_no_existe_es_el_ultimo(
        fecha, meses, esperado):
    assert sumar_meses(fecha, meses) == esperado


def test_la_ventana_incluye_el_ultimo_dia_y_no_el_siguiente():
    base = [mov(1, "buy", 10, 100.0, "2025-01-10", ETF),
            mov(2, "sell", 10, 50.0, "2025-03-31", ETF)]
    dentro = trans([*base, mov(3, "buy", 10, 60.0, "2025-05-31", ETF)])[0]
    fuera = trans([*base, mov(3, "buy", 10, 60.0, "2025-06-01", ETF)])[0]
    assert dentro["perdida_diferida"]["importe"] == pytest.approx(-500.0)
    assert dentro["perdida_diferida"]["hasta"] == "2025-05-31"
    assert fuera["perdida_diferida"] is None


# ── R7: cuándo se difiere ─────────────────────────────────────────────────
def test_adquisicion_un_mes_despues_difiere_toda_la_perdida_y_la_ata_al_lote():
    (t,) = trans(perdida_con_adquisicion("2025-04-10"))
    assert t["resultado"] == pytest.approx(-500.0)        # el resultado no cambia
    assert t["computable"] == pytest.approx(0.0)          # lo que integra el año
    d = t["perdida_diferida"]
    assert d["importe"] == pytest.approx(-500.0) and d["qty"] == pytest.approx(10)
    assert d["hasta"] == "2025-05-10"
    assert [(l["fecha"], l["qty"], l["id_movimiento"]) for l in d["lotes"]] == [
        ("2025-04-10", 10, 3)]


def test_adquisicion_tres_meses_despues_no_difiere():
    (t,) = trans(perdida_con_adquisicion("2025-06-10"))
    assert t["perdida_diferida"] is None
    assert t["computable"] == pytest.approx(-500.0)


def test_adquisicion_antes_de_la_transmision_tambien_difiere():
    """El lote de febrero sigue en el patrimonio tras la transmisión (el FIFO
    gasta el de enero), y está dentro de los dos meses anteriores."""
    movs = [mov(1, "buy", 10, 100.0, "2025-01-10", ETF),
            mov(2, "buy", 10, 70.0, "2025-02-20", ETF),
            mov(3, "sell", 10, 50.0, "2025-03-10", ETF)]
    (t,) = trans(movs)
    assert t["perdida_diferida"]["importe"] == pytest.approx(-500.0)
    assert t["perdida_diferida"]["lotes"][0]["fecha"] == "2025-02-20"
    assert t["computable"] == pytest.approx(0.0)


def test_el_lote_que_la_propia_transmision_gasta_no_cuenta():
    """Si los valores adquiridos dentro de la ventana salen con esa misma
    transmisión, no permanecen en el patrimonio y no hay nada que diferir."""
    movs = [mov(1, "buy", 10, 100.0, "2025-02-20", ETF),
            mov(2, "sell", 10, 50.0, "2025-03-10", ETF)]
    (t,) = trans(movs)
    assert t["perdida_diferida"] is None and t["computable"] == pytest.approx(-500.0)


def test_adquisicion_parcial_difiere_la_parte_proporcional():
    """100 transmitidos con −1.000 y 40 adquiridos en la ventana: se difiere
    40/100 de la pérdida (−400) y se computan −600."""
    movs = [mov(1, "buy", 100, 20.0, "2025-01-10", ETF),
            mov(2, "sell", 100, 10.0, "2025-03-10", ETF),
            mov(3, "buy", 40, 11.0, "2025-04-01", ETF)]
    (t,) = trans(movs)
    assert t["perdida_diferida"]["importe"] == pytest.approx(-400.0)
    assert t["perdida_diferida"]["qty"] == pytest.approx(40)
    assert t["computable"] == pytest.approx(-600.0)


def test_una_misma_adquisicion_no_difiere_dos_perdidas():
    movs = [mov(1, "buy", 20, 100.0, "2024-06-10", ETF),
            mov(2, "sell", 10, 50.0, "2025-03-01", ETF),
            mov(3, "sell", 10, 50.0, "2025-03-05", ETF),
            mov(4, "buy", 10, 60.0, "2025-03-20", ETF)]
    a, b = trans(movs)
    assert a["perdida_diferida"]["importe"] == pytest.approx(-500.0)
    assert b["perdida_diferida"] is None and b["computable"] == pytest.approx(-500.0)


def test_una_ganancia_nunca_se_difiere():
    (t,) = trans([mov(1, "buy", 10, 100.0, "2025-01-10", ETF),
                  mov(2, "sell", 10, 150.0, "2025-03-10", ETF),
                  mov(3, "buy", 10, 150.0, "2025-03-17", ETF)])
    assert t["perdida_diferida"] is None and t["computable"] == pytest.approx(500.0)


def test_en_un_fondo_no_cotizado_la_ventana_es_de_un_ano():
    ocho_meses = "2025-11-10"
    assert trans(perdida_con_adquisicion(ocho_meses, FONDO))[0][
        "perdida_diferida"]["hasta"] == "2026-03-10"
    assert trans(perdida_con_adquisicion(ocho_meses, ETF))[0]["perdida_diferida"] is None
    assert trans(perdida_con_adquisicion("2026-04-10", FONDO))[0]["perdida_diferida"] is None


# ── la integración posterior ──────────────────────────────────────────────
def test_la_perdida_diferida_se_integra_cuando_el_fifo_llega_al_lote_otro_ano():
    movs = [*perdida_con_adquisicion("2025-04-10"),
            mov(4, "sell", 10, 60.0, "2026-02-01", ETF)]
    hechos = hechos_fiscales(movs, FakeMarket())
    _, t2 = transmisiones(hechos)
    assert t2["resultado"] == pytest.approx(0.0)
    (i,) = t2["perdida_integrada"]
    assert i["importe"] == pytest.approx(-500.0) and i["id_origen"] == 2
    assert t2["computable"] == pytest.approx(-500.0)
    e25, e26 = ejercicio(hechos, 2025), ejercicio(hechos, 2026)
    assert e25["exacto"]["ganancias"]["saldo"] == pytest.approx(0.0)
    assert [s["importe"] for s in e25["diferidas"]["en_suspenso"]] == [-500.0]
    assert e26["exacto"]["ganancias"]["saldo"] == pytest.approx(-500.0)
    assert e26["exacto"]["ganancias"]["perdidas"] == pytest.approx(-500.0)
    assert [x["importe"] for x in e26["diferidas"]["integradas"]] == [-500.0]
    assert e26["diferidas"]["en_suspenso"] == []


def test_si_el_lote_se_transmite_en_parte_se_integra_la_parte_proporcional():
    movs = [*perdida_con_adquisicion("2025-04-10"),
            mov(4, "sell", 4, 60.0, "2026-02-01", ETF)]
    hechos = hechos_fiscales(movs, FakeMarket())
    t2 = transmisiones(hechos)[1]
    assert t2["perdida_integrada"][0]["importe"] == pytest.approx(-200.0)   # 4/10
    (s,) = ejercicio(hechos, 2026)["diferidas"]["en_suspenso"]
    assert s["importe"] == pytest.approx(-300.0)
    assert s["lote"]["fecha"] == "2025-04-10"


# ── «en suspenso» frente a la fecha de hoy ────────────────────────────────
def test_con_la_ventana_abierta_se_muestra_en_suspenso_hasta_el_dia_d():
    hechos = hechos_fiscales(perdida_con_adquisicion("2025-04-10"), FakeMarket())
    (s,) = ejercicio(hechos, 2025, hoy="2025-04-20")["diferidas"]["en_suspenso"]
    assert s["hasta"] == "2025-05-10" and s["estado"] == "en suspenso hasta el 2025-05-10"
    (s,) = ejercicio(hechos, 2025, hoy="2025-06-01")["diferidas"]["en_suspenso"]
    assert s["estado"] == "se integra al transmitir el lote"


def test_una_perdida_sin_adquisicion_con_la_ventana_abierta_es_computable_salvo():
    movs = [mov(1, "buy", 10, 100.0, "2025-01-10", ETF),
            mov(2, "sell", 10, 50.0, "2025-03-10", ETF)]
    hechos = hechos_fiscales(movs, FakeMarket())
    (p,) = ejercicio(hechos, 2025, hoy="2025-04-01")["diferidas"]["provisionales"]
    assert p["importe"] == pytest.approx(-500.0)
    assert p["texto"] == "computable salvo adquisición de valores homogéneos hasta el 2025-05-10"
    assert ejercicio(hechos, 2025, hoy="2025-05-11")["diferidas"]["provisionales"] == []
    assert ejercicio(hechos, 2025)["diferidas"]["provisionales"] == []


def test_la_salida_publica_redondea_y_no_usa_lenguaje_de_orden():
    from test_plan import VERBOS_DE_ORDEN, _textos
    movs = [*perdida_con_adquisicion("2025-04-10"),
            mov(4, "sell", 4, 60.0, "2026-02-01", ETF),
            mov(5, "sell", 6, 1.0, "2026-03-01", ETF)]
    hechos = hechos_fiscales(movs, FakeMarket())
    salidas = [publicar(h) for h in hechos]
    salidas += [ejercicio(hechos, a, hoy=h) for a, h in ((2025, "2025-04-01"),
                                                          (2026, "2026-03-15"))]
    texto = " ".join(_textos(salidas)).lower()
    assert "en suspenso" in texto and "computable salvo" in texto
    for verbo in VERBOS_DE_ORDEN:
        assert verbo not in texto, f"aparece «{verbo}»"
    assert publicar(transmisiones(hechos)[1])["perdida_integrada"][0]["importe"] == -200.0
