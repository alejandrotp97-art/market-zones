"""El FIFO fiscal: lotes por valores homogéneos (ISIN), no por ticker.

Sin panel y sin red: el mercado entra por parámetro, igual que en
`tests/test_positions_domain.py`. Plan: docs/PLAN_FISCALIDAD.md, F1 / R5.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from cartera.irpf.lotes import hechos_fiscales
from cartera.positions import compute


class FakeMarket:
    """Mercado fijado a mano. `fx` es EUR por unidad, constante, por divisa."""

    def __init__(self, ccy=None, fx=None):
        self._ccy = ccy or {}
        self._fx = {"EUR": 1.0, **(fx or {})}

    def warm(self, tickers):
        pass

    def currency(self, ticker):
        return self._ccy.get(ticker, "EUR")

    def base_factor(self, ccy):
        return (ccy, 1.0)

    def fx_series(self, ccy):
        return None

    def fx_now(self, ccy):
        return self._fx.get(ccy)

    def last_price(self, ticker):
        return 100.0


def mov(i, side, qty, price, date, ticker="AAA", fee=0.0):
    return {"id": i, "date": date, "ticker": ticker, "side": side,
            "quantity": qty, "price": price, "fee": fee, "name": "", "kind": ""}


def transmisiones(hechos):
    return [h for h in hechos if h["tipo"] == "transmision"]


# ── R5: la cola es del ISIN, no de la bolsa ───────────────────────────────
def test_mismo_isin_en_dos_mic_gasta_el_lote_mas_antiguo_aunque_este_en_el_primero():
    """Literal del plan: dos compras del mismo ISIN en dos MIC, una venta en el
    segundo, y debe gastarse el lote más antiguo, aunque esté en el primero."""
    movs = [mov(1, "buy", 10, 100.0, "2024-01-10", "IE00B4L5Y983.SG"),
            mov(2, "buy", 10, 200.0, "2024-06-10", "IE00B4L5Y983.DE"),
            mov(3, "sell", 10, 300.0, "2025-03-01", "IE00B4L5Y983.DE")]
    (t,) = transmisiones(hechos_fiscales(movs, FakeMarket()))
    assert t["clave"] == "IE00B4L5Y983"
    assert t["homogeneidad"] == "ISIN"
    assert [(l["ticker"], l["fecha"], l["qty"]) for l in t["lotes"]] == \
        [("IE00B4L5Y983.SG", "2024-01-10", 10)]
    assert t["coste"] == pytest.approx(1000.0)
    assert t["importe"] == pytest.approx(3000.0)
    assert t["resultado"] == pytest.approx(2000.0)


def test_un_ticker_sin_isin_conserva_su_cola_y_se_marca_sin_confirmar():
    movs = [mov(1, "buy", 1, 100.0, "2024-01-10", "0P0001CLDK.F"),
            mov(2, "buy", 1, 100.0, "2024-01-11", "0P0001CLDL.F"),
            mov(3, "sell", 1, 150.0, "2025-01-01", "0P0001CLDL.F")]
    (t,) = transmisiones(hechos_fiscales(movs, FakeMarket()))
    assert t["clave"] == "0P0001CLDL.F"
    assert t["homogeneidad"] == "sin confirmar"
    assert t["lotes"][0]["ticker"] == "0P0001CLDL.F"


def test_la_comision_de_venta_resta_del_importe_y_la_de_adquisicion_suma_al_coste():
    """R6 (art. 35): gastos de los dos lados."""
    movs = [mov(1, "buy", 10, 100.0, "2024-01-10", fee=5.0),
            mov(2, "sell", 10, 120.0, "2025-01-10", fee=3.0)]
    (t,) = transmisiones(hechos_fiscales(movs, FakeMarket()))
    assert t["coste"] == pytest.approx(1005.0)
    assert t["importe"] == pytest.approx(1197.0)
    assert t["resultado"] == pytest.approx(192.0)


def test_un_cambio_que_falta_deja_el_hecho_en_null_con_su_motivo():
    """`null` no es cero: sin tipo de cambio no hay importe en euros."""
    m = FakeMarket(ccy={"USX": "USD"}, fx={"USD": None})
    movs = [mov(1, "buy", 10, 100.0, "2024-01-10", "USX"),
            mov(2, "sell", 10, 120.0, "2025-01-10", "USX")]
    (t,) = transmisiones(hechos_fiscales(movs, m))
    assert t["resultado"] is None and t["coste"] is None and t["importe"] is None
    assert t["why"]


def test_el_dividendo_es_rendimiento_bruto_y_la_retencion_va_aparte():
    """Art. 25.1: el rendimiento íntegro es el bruto; la retención es un pago a
    cuenta, no un gasto deducible."""
    movs = [mov(1, "div", 1, 100.0, "2025-05-01", fee=19.0)]
    (d,) = hechos_fiscales(movs, FakeMarket())
    assert d["tipo"] == "dividendo" and d["ano"] == 2025
    assert d["bruto"] == pytest.approx(100.0)
    assert d["retencion"] == pytest.approx(19.0)
    assert d["rendimiento"] == pytest.approx(100.0)
    assert d["cobrado"] == pytest.approx(81.0)


def test_una_transmision_sin_lotes_previos_no_se_inventa_un_coste():
    movs = [mov(1, "sell", 5, 10.0, "2025-01-10")]
    (t,) = transmisiones(hechos_fiscales(movs, FakeMarket()))
    assert t["resultado"] is None and t["sobrevendido"] == pytest.approx(5.0)


# ── identidad con la vista de cartera (L4) ────────────────────────────────
def _realizado_del_ano_por_compute(movs, ano, market):
    """Lo mismo que `dashboard._realized_this_year`: dos pasadas y resta.

    Aquella corta solo por abajo porque pregunta por el año EN CURSO, sin
    movimientos posteriores; para un año pasado hay que cortar también por
    arriba, o se colarían los años siguientes.
    """
    corte, fin = f"{ano}-01-01", f"{ano + 1}-01-01"
    previos = [m for m in movs if m["date"] and m["date"] < corte]
    hasta = [m for m in movs if m["date"] and m["date"] < fin]
    total = sum(p["realized_fifo"] for p in compute(hasta, market))
    antes = sum(p["realized_fifo"] for p in compute(previos, market)) if previos else 0.0
    return round(total - antes, 2)


def test_con_un_ticker_por_isin_el_resultado_por_ano_es_el_de_compute():
    m = FakeMarket(ccy={"US0378331005.MI": "USD"}, fx={"USD": 0.5})
    movs = [mov(1, "buy", 100, 10.0, "2023-01-02", "IE00B4L5Y983.SG", fee=2.0),
            mov(2, "buy", 50, 14.0, "2023-06-02", "IE00B4L5Y983.SG"),
            mov(3, "sell", 80, 20.0, "2024-02-01", "IE00B4L5Y983.SG", fee=1.0),
            mov(4, "sell", 40, 8.0, "2025-02-01", "IE00B4L5Y983.SG"),
            mov(5, "buy", 10, 300.0, "2024-01-05", "US0378331005.MI"),
            mov(6, "sell", 4, 250.0, "2024-07-05", "US0378331005.MI"),
            mov(7, "sell", 6, 400.0, "2025-07-05", "US0378331005.MI"),
            mov(8, "div", 1, 30.0, "2024-07-05", "US0378331005.MI")]
    h = hechos_fiscales(movs, m)
    for ano in (2023, 2024, 2025):
        suma = round(sum(t["resultado"] for t in transmisiones(h) if t["ano"] == ano), 2)
        assert suma == _realizado_del_ano_por_compute(movs, ano, m), ano
