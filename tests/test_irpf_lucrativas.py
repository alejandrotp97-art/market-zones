"""F6: donación, herencia, derechos de suscripción, liberadas y la DT 9ª.

Sin red y sin base real: el mercado entra por parámetro. Plan:
docs/PLAN_FISCALIDAD.md, F6 (R13, R14, R15); spec S7 de
odd/tasks/fiscalidad-avanzada.md.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from cartera.irpf.ejercicio import ejercicio
from cartera.irpf.lotes import hechos_fiscales, publicar
from cartera.parsing import norm_side, ordenar_libro, side_es, signo_titulos
from cartera.positions import compute

ISIN = "ES0113900J37.MC"


class Mercado:
    def warm(self, t): pass
    def currency(self, t): return "EUR"
    def base_factor(self, c): return (c, 1.0)
    def fx_series(self, c): return None
    def fx_now(self, c): return 1.0
    def last_price(self, t): return 10.0


def mov(i, side, qty, price, date, ticker=ISIN, fee=0.0, kind=""):
    return {"id": i, "date": date, "ticker": ticker, "side": side, "quantity": qty,
            "price": price, "fee": fee, "name": "", "kind": kind}


def tipo(hechos, t):
    return [h for h in hechos if h["tipo"] == t]


# ── signos y orden del libro ──────────────────────────────────────────────
def test_los_lados_nuevos_tienen_su_signo():
    assert signo_titulos("donacion") == -1
    assert signo_titulos("herencia_in") == 1
    assert signo_titulos("donacion_in") == 1
    assert signo_titulos("liberadas") == 1
    assert signo_titulos("venta_derechos") == 0
    # Lo de siempre no cambia.
    assert (signo_titulos("buy"), signo_titulos("sell"), signo_titulos("div")) == (1, -1, 0)


def test_los_codigos_se_releen_y_el_texto_del_csv_tambien():
    for s in ("donacion", "herencia_in", "donacion_in", "liberadas", "venta_derechos"):
        assert norm_side(s) == s
        assert norm_side(side_es(s)) == s
    # Palabras sueltas de un extracto siguen yendo por el signo, como antes.
    assert norm_side("Derechos", -3) == "sell"
    assert norm_side("Acciones liberadas", 10) == "buy"


def test_ordenar_libro_no_cambia_con_los_lados_nuevos():
    movs = [mov(2, "liberadas", 10, 0, "2024-01-01"), mov(1, "buy", 1, 1, "2024-01-01")]
    assert [m["id"] for m in ordenar_libro(movs)] == [1, 2]


# ── R14: donación (art. 33.5 c, art. 36; STS 616/2024) ────────────────────
def test_donacion_con_ganancia_computa_la_ganancia_a_valor_de_mercado():
    movs = [mov(1, "buy", 10, 5.0, "2020-01-01"),
            mov(2, "donacion", 10, 8.0, "2025-03-01")]
    (h,) = tipo(hechos_fiscales(movs, Mercado()), "transmision")
    assert h["donacion"] is not None
    assert h["importe"] == pytest.approx(80.0) and h["coste"] == pytest.approx(50.0)
    assert h["resultado"] == pytest.approx(30.0) and h["computable"] == pytest.approx(30.0)
    e = ejercicio(hechos_fiscales(movs, Mercado()), 2025)
    assert e["exacto"]["ganancias"]["saldo"] == pytest.approx(30.0)
    assert len(e["lucrativas"]["donaciones"]) == 1


def test_donacion_con_un_lote_en_perdida_y_otro_en_ganancia_solo_cuenta_la_ganancia():
    """STS 616/2024 (rec. 8830/2022): la pérdida del lote se queda en 0 aunque
    otro lote del mismo acto gane. 10 a 5 € y 10 a 12 €, donadas a 8 €: el
    primero gana 30, el segundo pierde 40. Computa 30, no −10."""
    movs = [mov(1, "buy", 10, 5.0, "2020-01-01"),
            mov(2, "buy", 10, 12.0, "2021-01-01"),
            mov(3, "donacion", 20, 8.0, "2025-03-01")]
    hechos = hechos_fiscales(movs, Mercado())
    (h,) = tipo(hechos, "transmision")
    assert h["resultado"] == pytest.approx(-10.0)
    assert h["computable"] == pytest.approx(30.0)
    lotes = h["donacion"]["lotes"]
    assert [round(x["resultado"], 2) for x in lotes] == [30.0, -40.0]
    assert [round(x["computable"], 2) for x in lotes] == [30.0, 0.0]
    assert h["donacion"]["perdida_no_computable"] == pytest.approx(40.0)
    e = ejercicio(hechos, 2025)
    assert e["exacto"]["ganancias"]["perdidas"] == pytest.approx(0.0)
    assert e["exacto"]["ganancias"]["saldo"] == pytest.approx(30.0)
    publicar(h)  # se publica sin romperse


def test_donacion_sin_tipo_de_cambio_es_none_y_no_cero():
    class SinUsd(Mercado):
        def currency(self, t): return "USD"
        def fx_now(self, c): return None
    movs = [mov(1, "buy", 10, 5.0, "2020-01-01", "AAPL"),
            mov(2, "donacion", 10, 8.0, "2025-03-01", "AAPL")]
    (h,) = tipo(hechos_fiscales(movs, SinUsd()), "transmision")
    assert h["resultado"] is None and h["computable"] is None and h["why"]


# ── R14: herencia y donación recibidas (art. 36, art. 33.3 b) ─────────────
def test_herencia_entra_al_valor_del_isd_con_la_fecha_del_acto_y_luego_se_transmite():
    movs = [mov(1, "herencia_in", 10, 7.0, "2023-05-10", fee=5.0),
            mov(2, "sell", 10, 9.0, "2025-02-01")]
    hechos = hechos_fiscales(movs, Mercado())
    (h,) = tipo(hechos, "transmision")
    assert h["lotes"][0]["fecha"] == "2023-05-10"
    # Coste = valor del ISD + gastos y tributos inherentes (art. 35.1 b).
    assert h["coste"] == pytest.approx(75.0) and h["resultado"] == pytest.approx(15.0)
    (a,) = tipo(hechos, "adquisicion_lucrativa")
    assert a["titulo"] == "herencia" and a["valor"] == pytest.approx(70.0)
    assert "33.3 b" in a["nota"]
    e = ejercicio(hechos, 2023)
    assert e["lucrativas"]["recibidas"][0]["titulo"] == "herencia"
    assert any("pacto sucesorio" in s for s in e["lucrativas"]["notas"])


def test_donacion_recibida_toma_el_valor_declarado():
    movs = [mov(1, "donacion_in", 4, 25.0, "2024-01-01"),
            mov(2, "sell", 4, 20.0, "2024-06-01")]
    (h,) = tipo(hechos_fiscales(movs, Mercado()), "transmision")
    assert h["coste"] == pytest.approx(100.0) and h["resultado"] == pytest.approx(-20.0)


# ── R13: derechos de suscripción (art. 37.1 a; art. 101.6) ────────────────
def test_venta_de_derechos_es_ganancia_por_el_importe_entero_con_retencion_del_19():
    movs = [mov(1, "buy", 100, 10.0, "2024-01-01"),
            mov(2, "venta_derechos", 100, 0.5, "2025-04-01", fee=1.0)]
    hechos = hechos_fiscales(movs, Mercado())
    (h,) = tipo(hechos, "transmision")
    assert h["derechos"] is True and h["lotes"] == []
    assert h["coste"] == 0.0 and h["resultado"] == pytest.approx(49.0)
    assert h["retencion_estimada"]["importe"] == pytest.approx(0.19 * 49.0)
    # No se reduce el coste de las acciones: la siguiente transmisión lo ve entero.
    hechos2 = hechos_fiscales([*movs, mov(3, "sell", 100, 10.0, "2025-06-01")], Mercado())
    assert tipo(hechos2, "transmision")[1]["coste"] == pytest.approx(1000.0)
    e = ejercicio(hechos, 2025)
    assert e["exacto"]["ganancias"]["saldo"] == pytest.approx(49.0)
    assert e["lucrativas"]["derechos"][0]["importe"] == pytest.approx(49.0)


# ── R13: acciones totalmente liberadas (art. 37.1 a) ──────────────────────
def test_liberadas_reparten_el_coste_y_conservan_la_antiguedad():
    """100 acciones por 1000 € y 10 liberadas: 110 acciones a 9,0909 €, con
    las fechas de los lotes de los que proceden."""
    movs = [mov(1, "buy", 60, 10.0, "2020-01-01"),
            mov(2, "buy", 40, 10.0, "2021-01-01"),
            mov(3, "liberadas", 10, 0.0, "2024-07-01"),
            mov(4, "sell", 110, 10.0, "2025-01-01")]
    hechos = hechos_fiscales(movs, Mercado())
    (h,) = tipo(hechos, "transmision")
    assert [l["fecha"] for l in h["lotes"]] == ["2020-01-01", "2021-01-01"]
    assert [round(l["qty"], 6) for l in h["lotes"]] == [66.0, 44.0]
    assert h["lotes"][0]["coste"] / h["lotes"][0]["qty"] == pytest.approx(1000 / 110)
    assert h["coste"] == pytest.approx(1000.0)
    (lb,) = tipo(hechos, "liberadas")
    assert lb["qty"] == 10 and lb["why"] is None


def test_liberadas_sin_acciones_antiguas_quedan_sin_coste_y_no_a_cero():
    movs = [mov(1, "liberadas", 10, 0.0, "2024-07-01"),
            mov(2, "sell", 10, 10.0, "2025-01-01")]
    hechos = hechos_fiscales(movs, Mercado())
    assert tipo(hechos, "liberadas")[0]["why"]
    assert tipo(hechos, "transmision")[0]["resultado"] is None


def test_compute_reparte_las_liberadas_igual_que_el_fifo_fiscal():
    """La identidad de L4 sigue en pie: una transmisión parcial tras unas
    liberadas da el mismo resultado FIFO en la vista de cartera y en el fiscal."""
    movs = [mov(1, "buy", 60, 10.0, "2020-01-01"),
            mov(2, "buy", 40, 20.0, "2021-01-01"),
            mov(3, "liberadas", 10, 0.0, "2024-07-01"),
            mov(4, "sell", 70, 30.0, "2025-01-01"),
            mov(5, "venta_derechos", 50, 0.2, "2025-02-01")]
    (p,) = compute(movs, Mercado())
    assert p["qty"] == pytest.approx(40.0)
    fiscal = sum(h["resultado"] for h in tipo(hechos_fiscales(movs, Mercado()), "transmision"))
    assert p["realized_fifo"] == pytest.approx(round(fiscal, 2))


def test_compute_lee_la_herencia_como_entrada_y_la_donacion_como_salida():
    movs = [mov(1, "herencia_in", 10, 7.0, "2023-05-10"),
            mov(2, "donacion_in", 5, 8.0, "2023-06-10"),
            mov(3, "donacion", 5, 9.0, "2024-01-01")]
    (p,) = compute(movs, Mercado())
    assert p["qty"] == pytest.approx(10.0) and p["oversold"] == 0.0
    # La donación sale a su valor declarado: el resultado del lote (5 × 9 − 5 × 7).
    assert p["realized_fifo"] == pytest.approx(10.0)


# ── R15: DT 9ª, solo detección ────────────────────────────────────────────
def test_lote_de_1990_avisa_de_la_dt_9_sin_calcularla():
    movs = [mov(1, "buy", 10, 1.0, "1990-06-01"),
            mov(2, "sell", 10, 5.0, "2025-01-01")]
    e = ejercicio(hechos_fiscales(movs, Mercado()), 2025)
    (x,) = e["abatimiento"]
    assert x["fecha"] == "1990-06-01" and x["clave"] == "ES0113900J37"
    assert "lote anterior a 1995: puede aplicarse la DT 9ª (coeficientes de abatimiento), " \
           "no calculada" in " ".join(e["avisos"])
    # La ganancia es la de la regla general, sin reducir.
    assert e["exacto"]["ganancias"]["saldo"] == pytest.approx(40.0)


def test_sin_lotes_anteriores_a_1995_no_hay_aviso():
    movs = [mov(1, "buy", 10, 1.0, "1995-01-01"), mov(2, "sell", 10, 5.0, "2025-01-01")]
    e = ejercicio(hechos_fiscales(movs, Mercado()), 2025)
    assert e["abatimiento"] == []
    assert not any("DT 9ª" in a for a in e["avisos"])
