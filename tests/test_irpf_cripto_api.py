"""F5 en el panel: alta de una recompensa, la vista de cartera y el ejercicio.

Base temporal y mercado fijado a mano. Nunca toca la base real.
"""
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as D

H = {D.CSRF_HEADER: "1"}


@pytest.fixture
def libro(tmp_path, monkeypatch):
    db = str(tmp_path / "cartera.db")
    monkeypatch.setattr(D, "CARTERA_DB", db)
    monkeypatch.setattr(D, "_instrument_ccy", lambda s: "EUR")
    monkeypatch.setattr(D, "_fx_series_eur", lambda c: None)
    monkeypatch.setattr(D, "_fx_now", lambda c: 1.0)
    monkeypatch.setattr(D, "_last_price", lambda t: 3000.0)
    monkeypatch.setattr(D, "_close_series", lambda t: None)
    monkeypatch.setattr(D, "_seed_geo_async", lambda *a, **k: None)
    monkeypatch.setattr(D, "_prefetch", lambda fn, ts: None)
    monkeypatch.setattr(D, "_resolve_symbol", lambda raw: ("", "", ""))
    monkeypatch.setattr(D, "PUBLIC_HOST", "")
    cli = D.app.test_client()
    cli.db = db
    return cli


def _post(cli, status=200, **body):
    r = cli.post("/api/cartera", json=body, headers=H)
    assert r.status_code == status, r.get_data(as_text=True)
    return r.get_json()


def test_recompensa_se_apunta_y_suma_unidades_en_la_cartera(libro):
    _post(libro, ticker="ETH-EUR", side="buy", quantity=1, price=2000, date="2024-01-01",
          symbol=1, kind="Cripto")
    d = _post(libro, ticker="ETH-EUR", side="recompensa", quantity=0.5, price=2000,
              date="2024-05-01", symbol=1, kind="Cripto")
    p = next(x for x in d["positions"] if x["ticker"] == "ETH-EUR")
    assert p["qty"] == pytest.approx(1.5) and p["oversold"] == 0.0
    assert p["invested"] == pytest.approx(3000.0)
    fila = sqlite3.connect(libro.db).execute(
        "SELECT side, quantity, fee FROM movements WHERE side='recompensa'").fetchone()
    assert fila == ("recompensa", 0.5, 0.0)


def test_recompensa_de_algo_que_no_es_cripto_se_rechaza(libro):
    d = _post(libro, 400, ticker="IE00B4L5Y983.DE", side="recompensa", quantity=1,
              price=10, date="2024-05-01", symbol=1, kind="ETF")
    assert "criptomoneda" in d["error"]


def test_el_ejercicio_trae_el_bloque_de_cripto_y_los_saldos(libro):
    _post(libro, ticker="ETH-EUR", side="recompensa", quantity=0.5, price=2000,
          date="2024-05-01", symbol=1, kind="Cripto")
    e = libro.get("/api/cartera/irpf/ejercicio?ano=2024").get_json()
    assert e["cripto"]["recompensas"]["total"] == pytest.approx(1000.0)
    (s,) = e["cripto"]["saldos"]
    assert (s["moneda"], s["custodio"], s["qty"]) == ("ETH", "sin custodio", 0.5)
    assert s["valor_31_12"] is None and s["why"]


def test_la_recompensa_se_importa_por_csv_con_su_codigo(libro):
    csv = (b"fecha,ticker,tipo,cantidad,precio\n"
           b"2024-05-01,ETH-EUR,recompensa,0.5,2000\n")
    rows, errors, _ = D._parse_upload("x.csv", csv)
    assert errors == [] and rows[0]["side"] == "recompensa"
