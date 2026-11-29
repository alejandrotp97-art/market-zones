"""F7: la Cuenta de Ahorro e Inversión Financia Europa (art. 95 ter LIRPF).

Cada regla con su caso numérico, sacado del texto del BOE (RDL 29/2026,
BOE-A-2026-20823), no de un resumen. Sin panel y sin red.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from cartera.irpf import cuenta_fe as C
from cartera.irpf.ejercicio import ejercicio
from cartera.irpf.lotes import hechos_fiscales

ISIN = "IE00B4L5Y983.DE"


class FakeMarket:
    """Mercado fijado a mano: todo en euros y a 100."""

    def warm(self, tickers): pass
    def currency(self, ticker): return "EUR"
    def base_factor(self, ccy): return (ccy, 1.0)
    def fx_series(self, ccy): return None
    def fx_now(self, ccy): return 1.0
    def last_price(self, ticker): return 100.0


def mov(i, side, qty, price, date, ticker="AAA", fee=0.0):
    return {"id": i, "date": date, "ticker": ticker, "side": side,
            "quantity": qty, "price": price, "fee": fee, "name": "", "kind": ""}


def ap(i, fecha, importe):
    return {"id": i, "tipo": "aportacion", "fecha": fecha, "importe": importe,
            "valor_liquidativo": None}


def disp(i, fecha, importe, vl):
    return {"id": i, "tipo": "disposicion", "fecha": fecha, "importe": importe,
            "valor_liquidativo": vl}


def dentro(m):
    return {**m, "cuenta": C.CUENTA}


def _una(eventos):
    r = C.calcular(eventos)
    assert r["errores"] == [], r["errores"]
    return r


# ── 95 ter.3: lo de dentro no se integra hasta la disposición ─────────────
def test_una_transmision_dentro_de_la_cuenta_no_llega_al_cajon_de_ganancias():
    movs = [dentro(mov(1, "buy", 100, 200.0, "2026-02-01", ISIN)),
            dentro(mov(2, "sell", 100, 300.0, "2027-03-01", ISIN))]
    h = hechos_fiscales(movs, FakeMarket())
    assert [x["tipo"] for x in h] == ["transmision_cuenta"]
    assert h[0]["resultado"] == pytest.approx(10_000.0)   # se conoce, pero no integra
    e = ejercicio(h, 2027)
    assert e["exacto"]["ganancias"]["saldo"] == 0.0
    assert e["exacto"]["ganancias"]["n"] == 0


# ── 95 ter.5: no son homogéneos con los de fuera ─────────────────────────
def test_el_mismo_isin_dentro_y_fuera_lleva_colas_separadas():
    movs = [mov(1, "buy", 10, 100.0, "2026-01-01", ISIN),
            dentro(mov(2, "buy", 10, 200.0, "2026-02-01", ISIN)),
            mov(3, "sell", 10, 150.0, "2026-03-01", ISIN)]
    (t,) = [x for x in hechos_fiscales(movs, FakeMarket()) if x["tipo"] == "transmision"]
    # Con una sola cola el lote gastado sería el de fuera igualmente; la
    # prueba de verdad es la siguiente transmisión de dentro.
    assert t["resultado"] == pytest.approx(500.0)
    movs.append(dentro(mov(4, "sell", 10, 150.0, "2026-04-01", ISIN)))
    h = hechos_fiscales(movs, FakeMarket())
    (tc,) = [x for x in h if x["tipo"] == "transmision_cuenta"]
    assert tc["resultado"] == pytest.approx(-500.0)        # coste 200, no 100
    assert tc["clave"] != t["clave"]


# ── 95 ter.7: el dividendo tributa fuera del régimen ─────────────────────
def test_el_dividendo_de_dentro_va_al_cajon_de_rendimientos_de_su_ano():
    movs = [dentro(mov(1, "buy", 10, 100.0, "2026-01-01", ISIN)),
            dentro(mov(2, "div", 1, 40.0, "2026-06-01", ISIN))]
    h = hechos_fiscales(movs, FakeMarket())
    e = ejercicio(h, 2026)
    assert e["exacto"]["rendimientos"]["saldo"] == pytest.approx(40.0)


# ── 95 ter.3 a): disposición total ────────────────────────────────────────
def test_disposicion_total_tras_seis_anos_exenta_hasta_10000():
    # 20.000 aportados, valor liquidativo 30.000: ganancia 10.000, toda de una
    # aportación con más de cinco años → 100 % exento hasta 10.000.
    r = _una([ap(1, "2026-01-01", 20_000), disp(2, "2032-01-02", 30_000, 30_000)])
    (h,) = r["hechos"]
    assert h["tipo"] == "disposicion_cuenta" and h["total"] is True
    assert h["resultado"] == pytest.approx(10_000.0)
    assert h["exencion_100"] == pytest.approx(10_000.0)
    assert h["exencion_20"] == pytest.approx(0.0)
    assert h["computable"] == pytest.approx(0.0)
    assert r["pendientes"] == pytest.approx(0.0)


def test_disposicion_total_con_ganancia_por_encima_del_tope_aplica_el_20():
    # Ganancia 20.000: 10.000 al 100 % y el 20 % de los otros 10.000 = 2.000.
    r = _una([ap(1, "2026-01-01", 20_000), disp(2, "2032-01-02", 40_000, 40_000)])
    (h,) = r["hechos"]
    assert h["exencion_100"] == pytest.approx(10_000.0)
    assert h["exencion_20"] == pytest.approx(2_000.0)
    assert h["computable"] == pytest.approx(8_000.0)


def test_antes_de_cinco_anos_la_ganancia_tributa_entera():
    r = _una([ap(1, "2026-01-01", 20_000), disp(2, "2029-06-01", 30_000, 30_000)])
    (h,) = r["hechos"]
    assert h["computable"] == pytest.approx(10_000.0)
    assert h["exencion_100"] == 0.0 and h["exencion_20"] == 0.0


def test_mas_de_cinco_anos_es_estricto_el_aniversario_no_basta():
    r = _una([ap(1, "2026-01-01", 20_000), disp(2, "2031-01-01", 30_000, 30_000)])
    assert r["hechos"][0]["computable"] == pytest.approx(10_000.0)
    r = _una([ap(1, "2026-01-01", 20_000), disp(2, "2031-01-02", 30_000, 30_000)])
    assert r["hechos"][0]["computable"] == pytest.approx(0.0)


# ── 95 ter.3 b): disposición parcial, fórmula del BOE ─────────────────────
def test_disposicion_parcial_usa_la_proporcion_del_valor_liquidativo():
    # G = 10.000 × (40.000 − 20.000) / 40.000 = 5.000; recuperado 5.000.
    r = _una([ap(1, "2026-01-01", 20_000), disp(2, "2027-01-01", 10_000, 40_000)])
    (h,) = r["hechos"]
    assert h["total"] is False
    assert h["resultado"] == pytest.approx(5_000.0)
    assert h["aportaciones_recuperadas"] == pytest.approx(5_000.0)
    assert r["pendientes"] == pytest.approx(15_000.0)


# ── 95 ter.4: antigüedad, las aportaciones más antiguas primero ───────────
def test_las_recuperadas_son_las_mas_antiguas_y_la_exencion_es_proporcional():
    # Recuperado 30.000 × 20.000/40.000 = 15.000: 10.000 de la de 2026 (más
    # de 5 años) y 5.000 de la de 2030. G = 15.000; atribuible a lo antiguo
    # 10/15 → 10.000 exentos al 100 %; los otros 5.000 tributan.
    r = _una([ap(1, "2026-01-01", 10_000), ap(2, "2030-01-01", 10_000),
              disp(3, "2032-01-02", 30_000, 40_000)])
    (h,) = r["hechos"]
    assert h["resultado"] == pytest.approx(15_000.0)
    assert h["atribuible_mas_5_anos"] == pytest.approx(10_000.0)
    assert h["exencion_100"] == pytest.approx(10_000.0)
    assert h["computable"] == pytest.approx(5_000.0)
    assert [t["pendiente"] for t in r["tramos"]] == pytest.approx([0.0, 5_000.0])


def test_el_tope_de_10000_es_de_por_vida_entre_disposiciones():
    # D1: G = 12.000 × (40.000 − 20.000)/40.000 = 6.000, exento entero.
    # D2 total: G = 22.000 − 14.000 = 8.000; quedan 4.000 al 100 % y el
    # 20 % de 4.000 = 800 → tributan 3.200.
    r = _una([ap(1, "2026-01-01", 20_000), disp(2, "2032-01-02", 12_000, 40_000),
              disp(3, "2033-01-03", 22_000, 22_000)])
    h1, h2 = r["hechos"]
    assert h1["computable"] == pytest.approx(0.0) and h1["exencion_100"] == pytest.approx(6_000.0)
    assert h2["resultado"] == pytest.approx(8_000.0)
    assert h2["exencion_100"] == pytest.approx(4_000.0)
    assert h2["exencion_20"] == pytest.approx(800.0)
    assert h2["computable"] == pytest.approx(3_200.0)
    assert r["exencion_usada"] == pytest.approx(10_000.0)


# ── 95 ter.3 c): la pérdida de una parcial espera ─────────────────────────
def test_la_perdida_de_una_parcial_no_integra_y_minora_la_siguiente_ganancia():
    # D1: G = 8.000 × (16.000 − 20.000)/16.000 = −2.000 → pendiente;
    # recuperado 8.000 × 20/16 = 10.000. D2 total: 15.000 − 10.000 = 5.000,
    # menos la pérdida pendiente → 3.000, antes de cinco años.
    r = _una([ap(1, "2026-01-01", 20_000), disp(2, "2027-01-01", 8_000, 16_000),
              disp(3, "2028-01-01", 15_000, 15_000)])
    h1, h2 = r["hechos"]
    assert h1["resultado"] == pytest.approx(-2_000.0) and h1["computable"] == 0.0
    assert h2["perdida_aplicada"] == pytest.approx(2_000.0)
    assert h2["computable"] == pytest.approx(3_000.0)
    assert r["perdida_pendiente"] == pytest.approx(0.0)


def test_la_disposicion_total_integra_la_perdida_sin_exencion():
    r = _una([ap(1, "2026-01-01", 20_000), disp(2, "2032-01-02", 15_000, 15_000)])
    (h,) = r["hechos"]
    assert h["computable"] == pytest.approx(-5_000.0)
    assert h["exencion_100"] == 0.0
    e = ejercicio(r["hechos"], 2032)
    assert e["exacto"]["ganancias"]["saldo"] == pytest.approx(-5_000.0)


def test_lo_que_tributa_de_una_disposicion_va_al_cajon_de_ganancias_de_su_ano():
    r = _una([ap(1, "2026-01-01", 20_000), disp(2, "2029-06-01", 30_000, 30_000)])
    e = ejercicio(r["hechos"], 2029)
    assert e["exacto"]["ganancias"]["saldo"] == pytest.approx(10_000.0)
    assert ejercicio(r["hechos"], 2028)["exacto"]["ganancias"]["saldo"] == 0.0


# ── 95 ter.1 f): 150.000 € pendientes de recuperación ─────────────────────
def test_una_aportacion_por_encima_de_150000_pendientes_es_un_error():
    r = C.calcular([ap(1, "2026-01-01", 100_000), ap(2, "2026-02-01", 60_000)])
    assert r["errores"] and "150.000" in r["errores"][0]["error"]
    assert r["errores"][0]["id"] == 2


def test_lo_recuperado_libera_cupo_para_aportar_de_nuevo():
    # Parcial: recuperado 60.000 × 150.000/300.000 = 30.000 → pendientes 120.000.
    r = _una([ap(1, "2026-01-01", 150_000), disp(2, "2027-01-01", 60_000, 300_000),
              ap(3, "2027-02-01", 30_000)])
    assert r["pendientes"] == pytest.approx(150_000.0)


def test_una_disposicion_sin_valor_liquidativo_o_mayor_que_el_es_un_error():
    assert C.calcular([ap(1, "2026-01-01", 1_000), disp(2, "2027-01-01", 500, None)])["errores"]
    assert C.calcular([ap(1, "2026-01-01", 1_000), disp(2, "2027-01-01", 900, 800)])["errores"]


# ── avisos del bloque del ejercicio ───────────────────────────────────────
def test_el_bloque_del_ano_lista_disposiciones_antiguedad_y_estado_legal():
    eventos = [ap(1, "2026-01-01", 20_000), disp(2, "2032-01-02", 40_000, 40_000)]
    b = C.del_ano(eventos, [], 2032, FakeMarket(), hoy="2032-06-01")
    assert b["convalidacion"]["boe"] == "BOE-A-2026-23755"
    assert b["limite"] == 150_000.0 and b["pendientes"] == 0.0
    assert b["tramos"][0]["cumple_5_anos"] == "2031-01-01"
    (d,) = b["disposiciones"]
    assert d["computable"] == 8_000.0
    assert b["exencion_usada"] == 10_000.0
    assert any("95 ter.10" in x for x in b["lagunas"])


def test_renta_diferida_estimada_con_precio_y_none_sin_el():
    eventos = [ap(1, "2026-01-01", 20_000)]
    movs = [dentro(mov(1, "buy", 100, 150.0, "2026-02-01", ISIN))]
    # 100 títulos a 100 (FakeMarket) + 5.000 de efectivo − 20.000 aportados.
    b = C.del_ano(eventos, movs, 2026, FakeMarket(), hoy="2026-06-01")
    assert b["valor_liquidativo_estimado"] == pytest.approx(15_000.0)
    assert b["renta_diferida_estimada"] == pytest.approx(-5_000.0)

    class SinPrecio(FakeMarket):
        def last_price(self, t):
            return None
    b = C.del_ano(eventos, movs, 2026, SinPrecio(), hoy="2026-06-01")
    assert b["renta_diferida_estimada"] is None and b["why_renta_diferida"]


def test_una_adquisicion_dentro_en_la_ventana_de_una_perdida_de_fuera_avisa():
    movs = [mov(1, "buy", 10, 100.0, "2026-01-01", ISIN),
            mov(2, "sell", 10, 80.0, "2026-03-01", ISIN),
            dentro(mov(3, "buy", 10, 80.0, "2026-03-15", ISIN))]
    h = hechos_fiscales(movs, FakeMarket())
    b = C.del_ano([ap(1, "2026-03-10", 1_000)], movs, 2026, FakeMarket(),
                  hoy="2026-06-01", hechos=h)
    assert any("33.5" in x for x in b["avisos"])


# ── identidad con compute() (L4), con su alcance explícito ────────────────
def test_identidad_con_compute_si_la_cuenta_no_comparte_ticker_con_fuera():
    """`compute()` agrupa por ticker y no sabe de la cuenta. La identidad de L4
    se mantiene sumando las transmisiones de dentro y de fuera mientras ningún
    ticker esté a la vez dentro y fuera; si lo está, la vista de cartera mezcla
    las dos colas y el FIFO fiscal no (95 ter.5), y la identidad no aplica."""
    from cartera.positions import compute
    movs = [mov(1, "buy", 10, 100.0, "2026-01-01", ISIN),
            mov(2, "sell", 4, 130.0, "2026-05-01", ISIN),
            dentro(mov(3, "buy", 5, 50.0, "2026-01-05", "US0378331005.MI")),
            dentro(mov(4, "sell", 5, 70.0, "2026-06-01", "US0378331005.MI"))]
    h = hechos_fiscales(movs, FakeMarket())
    fiscal = sum(x["resultado"] for x in h if x["tipo"] in ("transmision", "transmision_cuenta"))
    assert fiscal == pytest.approx(sum(p["realized_fifo"] for p in compute(movs, FakeMarket())))
