"""F8 · El simulador sobre el ejercicio completo y la comparación de escenarios.

Una transmisión hipotética se añade al libro y se pasa por el MISMO camino que
el ejercicio real (`hechos_fiscales` → `ejercicio`): lo que se enseña es la
diferencia entre el ejercicio sin ella y con ella. Plan: docs/PLAN_FISCALIDAD.md, F8.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from test_irpf_cripto import LIBRO as LIBRO_CRIPTO
from test_irpf_cripto import USD_090
from test_irpf_cripto import Mercado as MercadoCripto
from test_irpf_lotes import FakeMarket, mov

from cartera.irpf.ejercicio import ejercicio
from cartera.irpf.lotes import hechos_fiscales
from cartera.irpf.normativa import cuota_ahorro
from cartera.irpf.simulador import comparar, simular

ETF = "IE00B4L5Y983.DE"
FONDO = "0P0001CLDK.F"


def sim(movs, ticker, qty, price, fecha="2025-11-29", market=None, **kw):
    return simular(movs, market or FakeMarket(), ticker=ticker, qty=qty, price=price,
                   fecha=fecha, hoy=kw.pop("hoy", "2025-11-29"), **kw)


def div(i, bruto, fecha, pais=None, ret_origen=None, ret_es=None, ticker="CCC"):
    return {"id": i, "date": fecha, "ticker": ticker, "side": "div", "quantity": 1,
            "price": bruto, "fee": (ret_origen or 0) + (ret_es or 0), "name": "", "kind": "",
            "div_pais": pais, "ret_origen": ret_origen, "ret_es": ret_es}


# ── lo exacto: el FIFO por ISIN ───────────────────────────────────────────
def test_ganancia_simulada_gasta_el_lote_mas_antiguo_del_isin_aunque_este_en_otra_bolsa():
    movs = [mov(1, "buy", 10, 100.0, "2024-01-10", "IE00B4L5Y983.SG"),
            mov(2, "buy", 10, 200.0, "2024-06-10", ETF)]
    s = sim(movs, ETF, 10, 300.0)
    ex = s["exacto"]
    assert ex["clave"] == "IE00B4L5Y983"
    assert [(l["ticker"], l["fecha"], l["qty"], l["parcial"]) for l in ex["lotes"]] == \
        [("IE00B4L5Y983.SG", "2024-01-10", 10, False)]
    assert ex["resultado"] == 2000.0
    assert ex["cajones"]["ganancias"] == {"antes": 0.0, "despues": 2000.0, "diferencia": 2000.0}
    assert ex["cajones"]["rendimientos"]["diferencia"] == 0.0


def test_un_lote_gastado_a_medias_se_marca_como_parcial():
    s = sim([mov(1, "buy", 10, 100.0, "2024-01-10", ETF)], ETF, 4, 150.0)
    assert [(l["qty"], l["parcial"]) for l in s["exacto"]["lotes"]] == [(4, True)]


def test_pedir_mas_titulos_de_los_que_hay_se_simula_sobre_lo_que_hay_y_se_dice():
    s = sim([mov(1, "buy", 10, 100.0, "2024-01-10", ETF)], ETF, 999, 150.0)
    assert s["exacto"]["qty"] == 10 and s["exacto"]["faltan"] == 989
    assert s["exacto"]["resultado"] == 500.0


# ── R7: la pérdida diferida y el día D ────────────────────────────────────
def test_perdida_simulada_con_adquisicion_en_los_dos_meses_previos_se_difiere():
    """10 a 100 en enero y 5 más el 15-10; se simula transmitir 10 a 50 el
    29-11. El FIFO gasta los de enero; los 5 de octubre siguen y caen en la
    ventana: se difieren 5/10 de la pérdida de 500."""
    movs = [mov(1, "buy", 10, 100.0, "2025-01-10", ETF),
            mov(2, "buy", 5, 100.0, "2025-10-15", ETF)]
    s = sim(movs, ETF, 10, 50.0)
    v = s["ventana_homogeneos"]
    assert s["exacto"]["resultado"] == -500.0
    assert v["diferida"]["importe"] == -250.0
    assert v["computable"] == -250.0
    assert v["hasta"] == "2026-01-29"
    assert s["exacto"]["cajones"]["ganancias"]["diferencia"] == -250.0


def test_perdida_simulada_sin_adquisicion_es_computable_y_da_el_dia_D():
    s = sim([mov(1, "buy", 10, 100.0, "2025-01-10", ETF)], ETF, 10, 50.0)
    v = s["ventana_homogeneos"]
    assert v["diferida"] is None and v["computable"] == -500.0
    assert v["hasta"] == "2026-01-29"
    assert any("2026-01-29" in t for t in v["textos"])
    assert s["exacto"]["cajones"]["ganancias"]["diferencia"] == -500.0


def test_una_ganancia_no_tiene_ventana():
    s = sim([mov(1, "buy", 10, 100.0, "2025-01-10", ETF)], ETF, 10, 150.0)
    assert s["ventana_homogeneos"]["hasta"] is None


# ── R3 y R4: el arrastre y el 25 % ────────────────────────────────────────
def _libro_con_saldo(ano_perdida):
    """−2000 en `ano_perdida` (AAA), 1000 € de dividendos en 2025 y BBB con
    plusvalía latente de 500."""
    return [mov(1, "buy", 10, 300.0, f"{ano_perdida}-01-10", "AAA"),
            mov(2, "sell", 10, 100.0, f"{ano_perdida}-06-01", "AAA"),
            mov(3, "buy", 10, 100.0, "2024-01-10", "BBB"),
            div(4, 1000.0, "2025-05-01", pais="ES", ret_es=190.0),
            div(5, 1000.0, "2026-05-01", pais="ES", ret_es=190.0)]


def test_ganancia_simulada_consume_el_saldo_de_hace_tres_anos_y_el_25_no_cambia():
    """Sin la operación, el saldo de 2022 solo cabe contra rendimientos (25 % de
    1000 = 250). Con 500 de ganancia, se aplica primero contra ganancias (500)
    y el cupo del 25 % sigue gastado: la base no se mueve."""
    s = sim(_libro_con_saldo(2022), "BBB", 10, 150.0)
    apl = {(a["ano_origen"], a["contra"]): a for a in s["arrastre"]["aplicado"]}
    assert apl[(2022, "ganancias")] == {"ano_origen": 2022, "cajon": "ganancias",
                                        "contra": "ganancias", "antes": 0.0,
                                        "despues": 500.0, "diferencia": 500.0}
    assert apl[(2022, "rendimientos")]["antes"] == 250.0
    assert apl[(2022, "rendimientos")]["diferencia"] == 0.0
    (p,) = s["arrastre"]["pendientes"]
    assert (p["ano_origen"], p["antes"], p["despues"], p["caduca"]) == (2022, 1750.0, 1250.0, 2026)
    assert s["estimacion"]["base_liquidable"]["total"]["diferencia"] == 0.0
    assert s["estimacion"]["cuota"]["total"]["diferencia"] == 0.0


def test_perdida_simulada_gasta_el_25_y_deja_sin_cupo_al_saldo_anterior():
    """Una pérdida de 400 compensa 250 contra los 1000 de rendimientos (25 %) y
    ya no queda cupo para el saldo de 2022, que antes usaba esos 250."""
    movs = [*_libro_con_saldo(2022), mov(6, "buy", 10, 100.0, "2024-01-10", "DDD")]
    s = sim(movs, "DDD", 10, 60.0)
    assert s["compensacion"]["ganancias_contra_rendimientos"]["diferencia"] == 250.0
    apl = {(a["ano_origen"], a["contra"]): a for a in s["arrastre"]["aplicado"]}
    assert apl[(2022, "rendimientos")]["despues"] == 0.0
    assert {(g["cajon"], g["despues"]) for g in s["arrastre"]["generado"]} == {("ganancias", 150.0)}


# ── escenarios: dos fechas, sin elegir ninguna ────────────────────────────
def test_escenario_este_ejercicio_frente_al_siguiente_cuando_un_saldo_caduca():
    """El saldo de 2021 caduca al cierre de 2025. En diciembre absorbe la
    ganancia de 500; el 1 de enero ya no existe y la base sube 500."""
    c = comparar(_libro_con_saldo(2021), FakeMarket(), ticker="BBB", qty=10, price=150.0,
                 fechas=("2025-12-15", "2026-01-01"), hoy="2025-11-29")
    a, b = c["escenarios"]
    assert (a["ano"], b["ano"]) == (2025, 2026)
    assert a["estimacion"]["cuota"]["total"]["diferencia"] == 0.0
    assert b["estimacion"]["cuota"]["total"]["diferencia"] == 95.0
    texto = " ".join(c["diferencias"])
    assert "El saldo negativo de 2021 (ganancias) caduca al cierre del ejercicio 2025" in texto
    assert "difieren en 95,00 €" in texto


def test_sin_segunda_fecha_el_segundo_escenario_es_el_1_de_enero_siguiente():
    c = comparar([mov(1, "buy", 10, 100.0, "2024-01-10", ETF)], FakeMarket(), ticker=ETF,
                 qty=10, price=150.0, fechas=("2025-11-29",), hoy="2025-11-29")
    assert [e["fecha"] for e in c["escenarios"]] == ["2025-11-29", "2026-01-01"]


# ── retención (R9) ────────────────────────────────────────────────────────
def test_reembolso_de_fondo_estima_retencion_del_19_por_ciento_de_la_ganancia():
    s = sim([mov(1, "buy", 10, 100.0, "2024-01-10", FONDO)], FONDO, 10, 150.0)
    assert s["retencion"]["importe"] == 95.0
    assert "19 %" in s["retencion"]["texto"]
    assert s["retencion"]["etiqueta"] == "estimación"


def test_venta_de_etf_sin_retencion():
    m = dict(mov(1, "buy", 10, 100.0, "2024-01-10", ETF), kind="ETF")
    s = sim([m], ETF, 10, 150.0)
    assert s["retencion"]["importe"] == 0.0


def test_par_cripto_es_permuta_y_sin_retencion():
    s = sim(LIBRO_CRIPTO[:2], "BTC-USDC", 1, 35000.0, fecha="2025-02-01",
            market=MercadoCripto(USD_090), hoy="2025-02-01")
    p = s["exacto"]["permuta"]
    assert (p["entregado"], p["recibido"]) == ("BTC", "USDC")
    assert s["exacto"]["clave"] == "BTC"
    assert s["exacto"]["resultado"] == pytest.approx(35000 * 0.9 - 27000.0)
    assert s["retencion"]["importe"] == 0.0
    assert s["ventana_homogeneos"]["hasta"] is None


# ── lo estimado: cuota y deducción por doble imposición ───────────────────
def test_la_variacion_de_cuota_es_la_diferencia_de_las_dos_cuotas_del_ahorro():
    movs = [mov(1, "buy", 100, 100.0, "2024-01-10", "AAA"),
            mov(2, "sell", 50, 300.0, "2025-02-01", "AAA")]     # 10.000 ya realizados
    s = sim(movs, "AAA", 50, 1100.0)                            # +50.000
    antes, despues = cuota_ahorro(10000, 2025), cuota_ahorro(60000, 2025)
    c = s["estimacion"]["cuota"]
    assert c["total"]["diferencia"] == pytest.approx(despues["total"] - antes["total"])
    assert c["estatal"]["diferencia"] == pytest.approx(despues["estatal"] - antes["estatal"])
    assert c["autonomica"]["diferencia"] == pytest.approx(despues["autonomica"] - antes["autonomica"])


def test_la_deduccion_por_doble_imposicion_sigue_a_la_cuota_y_nunca_la_supera():
    movs = [div(1, 1000.0, "2025-05-01", pais="US", ret_origen=150.0, ret_es=0.0),
            mov(2, "buy", 10, 100.0, "2024-01-10", "DDD")]
    s = sim(movs, "DDD", 10, 20.0)                              # −800
    hyp = [*movs, mov(3, "sell", 10, 20.0, "2025-11-29", "DDD")]
    e0 = ejercicio(hechos_fiscales(movs, FakeMarket()), 2025)["estimacion"]
    e1 = ejercicio(hechos_fiscales(hyp, FakeMarket()), 2025)["estimacion"]
    d = s["estimacion"]["deduccion_doble_imposicion"]
    assert (d["antes"], d["despues"]) == (e0["deduccion_doble_imposicion"],
                                          e1["deduccion_doble_imposicion"])
    assert d["despues"] <= e1["cuota"]["total"]
    assert d["diferencia"] == pytest.approx(d["despues"] - d["antes"])
    assert d["diferencia"] < 0


# ── lo que falta: None con su motivo ──────────────────────────────────────
def test_sin_tipo_de_cambio_el_resultado_y_la_cuota_son_none_con_motivo():
    mk = FakeMarket(ccy={"USX": "USD"}, fx={})
    s = sim([mov(1, "buy", 10, 100.0, "2024-01-10", "USX")], "USX", 10, 150.0, market=mk)
    assert s["exacto"]["resultado"] is None and s["exacto"]["why"]
    assert s["estimacion"]["cuota"]["total"]["diferencia"] is None
    assert s["estimacion"]["why"]
