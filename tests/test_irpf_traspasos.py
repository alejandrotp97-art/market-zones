"""F4: traspasos entre IIC (LIRPF art. 94) y la retención informativa (R9).

Sin panel y sin red: el mercado entra por parámetro, como en
`tests/test_irpf_lotes.py`. Plan: docs/PLAN_FISCALIDAD.md, F4 / R8 / R9.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from cartera.irpf.ejercicio import ejercicio
from cartera.irpf.lotes import hechos_fiscales, publicar
from cartera.positions import compute

A, B = "0P0000AAAA", "0P0000BBBB"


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


def mov(i, side, qty, price, date, ticker=A, tid=None, kind="Fondo"):
    return {"id": i, "date": date, "ticker": ticker, "side": side, "quantity": qty,
            "price": price, "fee": 0.0, "name": "", "kind": kind, "traspaso_id": tid}


def traspaso(i, qty_o, qty_d, date, origen=A, destino=B, tid="t1", nav=10.0):
    return [mov(i, "traspaso_out", qty_o, qty_d * nav / qty_o, date, origen, tid),
            mov(i + 1, "traspaso_in", qty_d, nav, date, destino, tid)]


def tipo(hechos, t):
    return [h for h in hechos if h["tipo"] == t]


def pos(movs, tk):
    return next(p for p in compute(movs, FakeMarket()) if p["ticker"] == tk)


# ── traspaso de una posición entera ───────────────────────────────────────
def test_traspaso_entero_traslada_el_coste_sin_resultado():
    movs = [mov(1, "buy", 10, 100.0, "2020-01-10"), *traspaso(2, 10, 50, "2024-03-01", nav=25.0)]
    a, b = pos(movs, A), pos(movs, B)
    assert a["qty"] == 0 and a["realized"] == 0 and a["realized_fifo"] == 0
    # El coste del destino es el trasladado (1.000), no el valor de mercado (1.250).
    assert b["qty"] == 50 and b["invested"] == pytest.approx(1000.0)
    assert b["lots"] == [{"qty": 50, "unit_cost": 20.0, "date": "2020-01-10"}]
    hechos = hechos_fiscales(movs, FakeMarket())
    assert tipo(hechos, "transmision") == []
    (t,) = tipo(hechos, "traspaso")
    assert (t["origen"], t["destino"], t["qty_origen"], t["qty_destino"]) == (A, B, 10, 50)
    assert t["coste"] == pytest.approx(1000.0)
    assert t["antiguedad"] == "2020-01-10" and t["why"] is None
    assert t["retencion_estimada"]["importe"] == 0.0
    assert "traspaso" in t["retencion_estimada"]["texto"]


def test_tras_el_traspaso_la_identidad_con_compute_se_mantiene():
    movs = [mov(1, "buy", 10, 100.0, "2020-01-10"), *traspaso(2, 10, 50, "2024-03-01"),
            mov(4, "sell", 50, 30.0, "2025-02-01", B)]
    (t,) = tipo(hechos_fiscales(movs, FakeMarket()), "transmision")
    assert t["coste"] == pytest.approx(1000.0)
    assert t["resultado"] == pytest.approx(500.0)
    assert [l["fecha"] for l in t["lotes"]] == ["2020-01-10"]
    assert pos(movs, B)["realized_fifo"] == pytest.approx(t["resultado"])
    assert pos(movs, A)["realized_fifo"] == 0


# ── traspaso parcial: los lotes salen del origen en orden FIFO ────────────
def test_traspaso_parcial_gasta_los_lotes_mas_antiguos_del_origen():
    movs = [mov(1, "buy", 10, 100.0, "2020-01-10"), mov(2, "buy", 10, 200.0, "2021-01-10"),
            *traspaso(3, 15, 30, "2024-03-01")]
    (t,) = tipo(hechos_fiscales(movs, FakeMarket()), "traspaso")
    assert [(l["fecha"], l["qty"]) for l in t["lotes"]] == [("2020-01-10", 10), ("2021-01-10", 5)]
    assert t["coste"] == pytest.approx(2000.0)
    a, b = pos(movs, A), pos(movs, B)
    assert a["qty"] == 5 and a["invested"] == pytest.approx(1000.0)
    # Las participaciones del destino se reparten en proporción: 2 por cada 1.
    assert b["lots"] == [{"qty": 20, "unit_cost": 50.0, "date": "2020-01-10"},
                         {"qty": 10, "unit_cost": 100.0, "date": "2021-01-10"}]
    assert b["invested"] == pytest.approx(2000.0)


# ── el destino con lotes propios más antiguos y más nuevos ────────────────
def test_los_lotes_trasladados_entran_en_su_posicion_por_fecha_original():
    """Literal del plan: «entran en la cola del destino en su posición por fecha
    original, sin reordenarse ni ponerse al final»."""
    movs = [mov(1, "buy", 10, 10.0, "2019-01-01", B),
            mov(2, "buy", 10, 100.0, "2020-06-01"),
            mov(3, "buy", 10, 20.0, "2023-01-01", B),
            *traspaso(4, 10, 20, "2024-03-01"),
            mov(6, "sell", 25, 60.0, "2025-02-01", B)]
    (t,) = tipo(hechos_fiscales(movs, FakeMarket()), "transmision")
    assert [(l["fecha"], l["qty"]) for l in t["lotes"]] == [("2019-01-01", 10), ("2020-06-01", 15)]
    assert t["coste"] == pytest.approx(100.0 + 15 * 50.0)
    assert t["resultado"] == pytest.approx(25 * 60.0 - 850.0)
    b = pos(movs, B)
    assert b["realized_fifo"] == pytest.approx(t["resultado"])
    assert b["lots"] == [{"qty": 5, "unit_cost": 50.0, "date": "2020-06-01"},
                         {"qty": 10, "unit_cost": 20.0, "date": "2023-01-01"}]


def test_la_entrada_se_enlaza_aunque_llegue_antes_en_el_libro():
    """Un CSV puede traer la entrada con un id menor o con fecha posterior: el
    enlace es el `traspaso_id`, no el orden de las filas."""
    movs = [mov(1, "buy", 10, 100.0, "2020-01-10"),
            mov(2, "traspaso_in", 10, 100.0, "2024-03-01", B, "t9"),
            mov(3, "traspaso_out", 10, 100.0, "2024-03-01", A, "t9")]
    assert pos(movs, B)["invested"] == pytest.approx(1000.0)
    (t,) = tipo(hechos_fiscales(movs, FakeMarket()), "traspaso")
    assert t["why"] is None and t["destino"] == B


def test_una_entrada_sin_salida_no_inventa_coste():
    movs = [mov(1, "traspaso_in", 10, 100.0, "2024-03-01", B, "huerfano"),
            mov(2, "sell", 10, 120.0, "2025-01-01", B)]
    b = pos(movs, B)
    assert b["realized_fifo"] is None and b["realized"] is None
    (t,) = tipo(hechos_fiscales(movs, FakeMarket()), "transmision")
    assert t["resultado"] is None and t["why"]


# ── la pérdida diferida viaja con el lote ─────────────────────────────────
def test_la_perdida_diferida_viaja_con_el_lote_trasladado():
    movs = [mov(1, "buy", 10, 100.0, "2023-01-01"),
            mov(2, "sell", 10, 80.0, "2023-06-01"),          # −200
            mov(3, "buy", 10, 80.0, "2023-08-01"),           # recompra en la ventana
            *traspaso(4, 10, 10, "2024-09-01", nav=85.0),
            mov(6, "sell", 10, 90.0, "2025-02-01", B)]
    hechos = hechos_fiscales(movs, FakeMarket())
    perdida, venta = tipo(hechos, "transmision")
    assert perdida["perdida_diferida"]["importe"] == pytest.approx(-200.0)
    assert venta["resultado"] == pytest.approx(100.0)
    (i,) = venta["perdida_integrada"]
    assert i["importe"] == pytest.approx(-200.0) and i["id_origen"] == 2
    assert i["lote"]["fecha"] == "2023-08-01"
    assert venta["computable"] == pytest.approx(-100.0)


# ── retención informativa (R9) ────────────────────────────────────────────
def test_reembolso_de_fondo_retencion_estimada_del_19_por_ciento_de_la_ganancia():
    movs = [mov(1, "buy", 10, 100.0, "2024-01-10"), mov(2, "sell", 10, 150.0, "2025-01-10")]
    (t,) = tipo(hechos_fiscales(movs, FakeMarket()), "transmision")
    r = t["retencion_estimada"]
    assert r["importe"] == pytest.approx(95.0)
    assert "retención estimada del 19 % sobre la ganancia" in r["texto"]
    assert r["etiqueta"] == "estimación"


def test_reembolso_de_fondo_con_perdida_no_tiene_retencion():
    movs = [mov(1, "buy", 10, 100.0, "2024-01-10"), mov(2, "sell", 10, 50.0, "2025-01-10")]
    (t,) = tipo(hechos_fiscales(movs, FakeMarket()), "transmision")
    assert t["retencion_estimada"]["importe"] == 0.0


def test_venta_de_etf_sin_retencion():
    etf = "IE00B4L5Y983.DE"
    movs = [mov(1, "buy", 10, 100.0, "2024-01-10", etf, kind="ETF"),
            mov(2, "sell", 10, 150.0, "2025-01-10", etf, kind="ETF")]
    (t,) = tipo(hechos_fiscales(movs, FakeMarket()), "transmision")
    assert t["retencion_estimada"]["importe"] == 0.0
    assert "sin retención" in t["retencion_estimada"]["texto"]
    assert publicar(t)["retencion_estimada"]["importe"] == 0.0


# ── el ejercicio ──────────────────────────────────────────────────────────
def test_el_ejercicio_lista_el_traspaso_y_no_lo_integra():
    movs = [mov(1, "buy", 10, 100.0, "2020-01-10"), *traspaso(2, 10, 50, "2024-03-01")]
    e = ejercicio(hechos_fiscales(movs, FakeMarket()), 2024)
    assert e["exacto"]["ganancias"]["n"] == 0 and e["exacto"]["rendimientos"]["n"] == 0
    assert e["exacto"]["rendimientos"]["sin_valor"] == 0 and e["completo"]
    (t,) = e["traspasos"]
    assert (t["origen"], t["destino"], t["coste_trasladado"], t["antiguedad"]) == \
        (A, B, 1000.0, "2020-01-10")


VERBOS_DE_ORDEN = ("deberías", "compra", "vende", "recomend", "conviene",
                   "aprovecha", "es momento")


def _textos(x):
    if isinstance(x, dict):
        return [t for k, v in x.items() for t in (str(k), *_textos(v))]
    if isinstance(x, (list, tuple)):
        return [t for v in x for t in _textos(v)]
    return [x] if isinstance(x, str) else []


def test_ningun_texto_del_traspaso_es_una_orden():
    from cartera.irpf import traspasos as T
    movs = [mov(1, "buy", 10, 100.0, "2020-01-10"), *traspaso(2, 10, 50, "2024-03-01"),
            mov(4, "sell", 10, 30.0, "2024-05-01", B)]
    hechos = hechos_fiscales(movs, FakeMarket())
    salida = [publicar(h) for h in hechos] + [ejercicio(hechos, 2024)["traspasos"]]
    salida += [T.validar("IE00B4L5Y983.DE", "ETF", B, "Fondo"),
               T.validar(A, "Fondo", "AAPL", ""),
               T.validar("0P0000LUXX", "Fondo", B, "Fondo", isin_origen="LU0996182563")]
    # Los tickers son datos, no textos: se quitan antes de buscar.
    texto = " ".join(t for t in _textos(salida) if t not in (A, B)).lower()
    for verbo in VERBOS_DE_ORDEN:
        assert verbo not in texto, f"aparece «{verbo}»"
