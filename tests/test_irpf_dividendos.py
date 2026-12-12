"""Dividendos, gastos deducibles y doble imposición internacional (fase F3).

Reglas del plan (docs/PLAN_FISCALIDAD.md): R10 (art. 25.1 y 26.1 a LIRPF) y
R11 (art. 80 LIRPF). Sin panel y sin red: el mercado entra por parámetro, como
en `tests/test_irpf_lotes.py`. Todas las cifras van en euros y a cambio 1, para
que cada caso se pueda comprobar con lápiz.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from cartera.irpf import dividendos as DV
from cartera.irpf.ejercicio import ejercicio
from cartera.irpf.lotes import hechos_fiscales, publicar
from cartera.parsing import norm_side, side_es
from cartera.positions import compute


class FakeMarket:
    def warm(self, tickers):
        pass

    def currency(self, ticker):
        return "EUR"

    def base_factor(self, ccy):
        return (ccy, 1.0)

    def fx_series(self, ccy):
        return None

    def fx_now(self, ccy):
        return 1.0

    def last_price(self, ticker):
        return 100.0


def mov(i, side, qty, price, date, ticker="AAA", fee=0.0, pais=None,
        ret_origen=None, ret_es=None):
    return {"id": i, "date": date, "ticker": ticker, "side": side,
            "quantity": qty, "price": price, "fee": fee, "name": "", "kind": "",
            "div_pais": pais, "ret_origen": ret_origen, "ret_es": ret_es}


def ej(movs, ano=2025):
    return ejercicio(hechos_fiscales(movs, FakeMarket()), ano)


def pais(e, codigo):
    (p,) = [p for p in e["dividendos"]["doble_imposicion"]["paises"] if p["pais"] == codigo]
    return p


# ── el hecho fiscal del dividendo ─────────────────────────────────────────
def test_el_dividendo_desglosado_lleva_bruto_retencion_en_origen_y_espanola():
    (d,) = hechos_fiscales([mov(1, "div", 1, 100.0, "2025-05-01", fee=15.0, pais="US",
                                ret_origen=15.0, ret_es=0.0)], FakeMarket())
    assert d["pais"] == "US"
    assert d["bruto"] == pytest.approx(100.0)
    assert d["ret_origen"] == pytest.approx(15.0)
    assert d["ret_es"] == pytest.approx(0.0)
    assert d["why_desglose"] is None


def test_un_dividendo_antiguo_solo_con_fee_no_se_inventa_el_reparto():
    """Lo apuntado antes de F3: `fee` es la retención TOTAL, sin desglosar."""
    (d,) = hechos_fiscales([mov(1, "div", 1, 100.0, "2025-05-01", fee=19.0)], FakeMarket())
    assert d["retencion"] == pytest.approx(19.0)
    assert d["ret_origen"] is None and d["ret_es"] is None
    assert "sin desglosar" in d["why_desglose"]


def test_un_dividendo_espanol_sin_desglose_es_todo_retencion_espanola():
    """Con el país en ES no hay impuesto extranjero que repartir."""
    (d,) = hechos_fiscales([mov(1, "div", 1, 100.0, "2025-05-01", fee=19.0, pais="ES")],
                           FakeMarket())
    assert d["ret_es"] == pytest.approx(19.0) and d["ret_origen"] == pytest.approx(0.0)
    assert d["why_desglose"] is None


def test_compute_cobra_lo_mismo_con_y_sin_desglose():
    """Regresión: lo cobrado en la vista de cartera sigue siendo bruto − fee."""
    viejo = compute([mov(1, "div", 1, 100.0, "2025-05-01", fee=19.0)], FakeMarket())
    nuevo = compute([mov(1, "div", 1, 100.0, "2025-05-01", fee=19.0, pais="US",
                         ret_origen=15.0, ret_es=4.0)], FakeMarket())
    assert viejo[0]["income"] == nuevo[0]["income"] == 81.0
    assert viejo[0]["withheld"] == nuevo[0]["withheld"] == 19.0


# ── gastos deducibles (art. 26.1 a) ──────────────────────────────────────
def test_el_vocabulario_del_gasto():
    for v in ("gasto", "Gastos de custodia", "Cargo custodia", "custodia"):
        assert norm_side(v, 1) == "gasto", v
    assert side_es("gasto") == "gasto"
    assert norm_side("Abono dividendo", 1) == "div"      # la renta sigue mandando


def test_el_gasto_de_custodia_resta_del_cajon_de_rendimientos_de_su_ano():
    e = ej([mov(1, "div", 1, 100.0, "2025-05-01"),
            mov(2, "gasto", 0, 12.0, "2025-12-31")])
    r = e["exacto"]["rendimientos"]
    assert r["positivos"] == 100.0
    assert r["gastos_deducibles"] == 12.0
    assert r["saldo"] == 88.0
    assert e["estimacion"]["base_liquidable"]["rendimientos"] == 88.0


def test_un_gasto_de_otro_ano_no_toca_este():
    e = ej([mov(1, "div", 1, 100.0, "2025-05-01"),
            mov(2, "gasto", 0, 12.0, "2024-12-31")])
    assert e["exacto"]["rendimientos"]["gastos_deducibles"] == 0.0
    assert e["exacto"]["rendimientos"]["saldo"] == 100.0


def test_el_gasto_no_mueve_ninguna_posicion():
    """Cantidad 0 por convenio: ni títulos, ni coste, ni posición nueva."""
    pos = compute([mov(1, "buy", 10, 10.0, "2025-01-01"),
                   mov(2, "gasto", 0, 12.0, "2025-02-01")], FakeMarket())
    (p,) = pos
    assert p["qty"] == 10.0 and p["invested"] == 100.0 and p["fees"] == 0.0
    assert compute([mov(1, "gasto", 0, 12.0, "2025-02-01", ticker="ZZZ")], FakeMarket()) == []
    (g,) = hechos_fiscales([mov(1, "gasto", 0, 12.0, "2025-02-01")], FakeMarket())
    assert g["tipo"] == "gasto" and g["importe"] == pytest.approx(12.0)
    assert publicar(g)["importe"] == 12.0


# ── tipo medio efectivo (art. 80.2: «con dos decimales») ─────────────────
def test_el_tipo_medio_se_expresa_con_dos_decimales():
    # 7.000 € en 2025: 6.000 × 19 % + 1.000 × 21 % = 1.350 € → 19,2857 % → 19,29
    assert DV.tipo_medio(1350.0, 7000.0) == 19.29
    assert DV.tipo_medio(19.0, 100.0) == 19.0
    assert DV.tipo_medio(0.0, 0.0) is None and DV.tipo_medio(None, 100.0) is None


# ── deducción por doble imposición (art. 80) ─────────────────────────────
def test_eeuu_100_brutos_15_retenidos_deduce_lo_pagado():
    e = ej([mov(1, "div", 1, 100.0, "2025-05-01", fee=15.0, pais="US",
                ret_origen=15.0, ret_es=0.0)])
    ddi = e["dividendos"]["doble_imposicion"]
    assert ddi["tipo_medio"] == 19.0
    us = pais(e, "US")
    # min(15 pagados, 15 % × 100 del convenio; 19,00 % × 100 = 19)
    assert us["pagado"] == 15.0 and us["limite_convenio"] == 15.0
    assert us["limite_tipo_medio"] == 19.0 and us["deduccion"] == 15.0
    assert us["recuperable_en_origen"] == 0.0
    assert us["convenio"]["fuente"].startswith("BOE-A-1990-30940")
    assert ddi["deduccion"] == 15.0


def test_eeuu_con_30_retenidos_deduce_15_y_el_resto_es_recuperable_en_origen():
    e = ej([mov(1, "div", 1, 100.0, "2025-05-01", fee=30.0, pais="US",
                ret_origen=30.0, ret_es=0.0)])
    us = pais(e, "US")
    assert us["deduccion"] == 15.0
    assert us["recuperable_en_origen"] == 15.0
    assert "recuperable en origen, no deducible aquí" in us["marcas"]


def test_un_pais_sin_convenio_cargado_limita_solo_el_tipo_medio():
    e = ej([mov(1, "div", 1, 100.0, "2025-05-01", fee=30.0, pais="BR",
                ret_origen=30.0, ret_es=0.0)])
    br = pais(e, "BR")
    assert br["convenio"] is None and br["limite_convenio"] is None
    assert br["recuperable_en_origen"] is None
    assert br["deduccion"] == 19.0                       # min(30, 19,00 % × 100)
    assert "sin tipo de convenio" in br["marcas"]


def test_un_tipo_de_convenio_sin_verificar_se_dice(monkeypatch):
    monkeypatch.setitem(DV.CONVENIOS, "XX", {"tipo": 0.10, "fuente": "sin fuente",
                                             "verificado": False, "nota": ""})
    e = ej([mov(1, "div", 1, 100.0, "2025-05-01", fee=10.0, pais="XX",
                ret_origen=10.0, ret_es=0.0)])
    assert "tipo de convenio pendiente de verificar" in pais(e, "XX")["marcas"]


def test_todos_los_convenios_cargados_tienen_fuente_del_boe():
    for k, c in DV.CONVENIOS.items():
        assert len(k) == 2 and k.isupper()
        assert c["fuente"].startswith("BOE-A-"), k
        assert isinstance(c["verificado"], bool)
        assert 0 <= c["tipo"] < 1


def test_la_retencion_espanola_va_aparte_de_la_deduccion():
    """Lo retenido en España es pago a cuenta (resta de la cuota diferencial);
    lo retenido fuera alimenta el art. 80. Nunca se suman."""
    e = ej([mov(1, "div", 1, 100.0, "2025-03-01", fee=19.0, pais="ES",
                ret_origen=0.0, ret_es=19.0),
            mov(2, "div", 1, 100.0, "2025-05-01", fee=15.0, pais="US",
                ret_origen=15.0, ret_es=0.0)])
    d, est = e["dividendos"], e["estimacion"]
    assert d["retenciones_es"]["importe"] == 19.0 and d["retenciones_es"]["completas"]
    assert d["doble_imposicion"]["deduccion"] == 15.0
    assert est["cuota"]["total"] == 38.0
    assert est["cuota_tras_deduccion"] == 23.0            # 38 − 15
    assert est["resultado_ahorro"] == 4.0                 # 23 − 19 retenidos
    assert "solo la parte del ahorro" in est["resultado_etiqueta"]


def test_la_deduccion_nunca_deja_la_cuota_en_negativo():
    """100 de EE. UU. y una pérdida de 100: el 25 % baja la base a 75 y la cuota
    a 14,25; la deducción (15) se queda en la cuota."""
    e = ej([mov(1, "div", 1, 100.0, "2025-05-01", fee=15.0, pais="US",
                ret_origen=15.0, ret_es=0.0),
            mov(2, "buy", 1, 200.0, "2025-01-01", ticker="BBB"),
            mov(3, "sell", 1, 100.0, "2025-06-01", ticker="BBB")])
    assert e["estimacion"]["cuota"]["total"] == 14.25
    ddi = e["dividendos"]["doble_imposicion"]
    assert ddi["deduccion_sin_limite"] == 15.0
    assert ddi["deduccion"] == 14.25 and ddi["limitada_a_cuota"]
    assert e["estimacion"]["cuota_tras_deduccion"] == 0.0


def test_un_dividendo_sin_desglose_deja_el_resultado_sin_calcular():
    e = ej([mov(1, "div", 1, 100.0, "2025-05-01", fee=19.0)])
    d = e["dividendos"]
    assert d["retenciones_es"]["importe"] is None
    assert d["retenciones_es"]["sin_desglose"] == 1
    assert e["estimacion"]["resultado_ahorro"] is None
    assert e["estimacion"]["resultado_why"]
    assert any("sin desglosar" in a for a in e["avisos"])
    # Lo que sí se sabe sigue ahí: el bruto integra la base igual.
    assert e["exacto"]["rendimientos"]["saldo"] == 100.0
