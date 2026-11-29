"""F7 en el panel: movimientos dentro de la cuenta, aportaciones y
disposiciones, y el bloque del ejercicio. Base temporal; nunca la real."""
import os
import sqlite3
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as D

H = {D.CSRF_HEADER: "1"}
ETF = "IE00B4L5Y983.DE"


@pytest.fixture
def libro(tmp_path, monkeypatch):
    db = str(tmp_path / "cartera.db")
    monkeypatch.setattr(D, "CARTERA_DB", db)
    monkeypatch.setattr(D, "_instrument_ccy", lambda s: "EUR")
    monkeypatch.setattr(D, "_fx_series_eur", lambda c: None)
    monkeypatch.setattr(D, "_fx_now", lambda c: 1.0)
    monkeypatch.setattr(D, "_last_price", lambda t: 100.0)
    monkeypatch.setattr(D, "_close_series", lambda t: pd.Series(
        [100.0], index=pd.to_datetime(["2024-12-31"])))
    monkeypatch.setattr(D, "_seed_geo_async", lambda *a, **k: None)
    monkeypatch.setattr(D, "_prefetch", lambda fn, ts: None)
    monkeypatch.setattr(D, "_resolve_symbol", lambda raw: ("", "", ""))
    monkeypatch.setattr(D, "PUBLIC_HOST", "")
    cli = D.app.test_client()
    cli.db = db
    return cli


def _post(cli, url, status=200, **body):
    r = cli.post(url, json=body, headers=H)
    assert r.status_code == status, r.get_data(as_text=True)
    return r.get_json()


def _alta(cli, side, qty, price, date, status=200, **kw):
    return _post(cli, "/api/cartera", status=status, ticker=ETF, side=side, quantity=qty,
                 price=price, date=date, symbol=1, kind="ETF", **kw)


URL = "/api/cartera/irpf/cuenta-fe"


def test_un_movimiento_se_guarda_dentro_de_la_cuenta(libro):
    d = _alta(libro, "buy", 10, 100, "2026-01-02", cuenta="CAIFE")
    assert d["movements"][0]["cuenta"] == "CAIFE"
    fila = sqlite3.connect(libro.db).execute("SELECT cuenta FROM movements").fetchone()
    assert fila == ("CAIFE",)


def test_dentro_de_la_cuenta_no_se_apunta_un_gasto_ni_una_cuenta_desconocida(libro):
    assert "solo se apuntan" in _alta(libro, "gasto", 0, 5, "2026-01-02", status=400,
                                      cuenta="CAIFE")["error"]
    assert "no reconocida" in _alta(libro, "buy", 1, 5, "2026-01-02", status=400,
                                    cuenta="OTRA")["error"]


def test_editar_el_lado_a_uno_no_permitido_dentro_se_rechaza(libro):
    d = _alta(libro, "buy", 10, 100, "2026-01-02", cuenta="CAIFE")
    mid = d["movements"][0]["id"]
    r = libro.patch(f"/api/cartera/{mid}", json={"side": "gasto"}, headers=H)
    assert r.status_code == 400
    r = libro.patch(f"/api/cartera/{mid}", json={"cuenta": ""}, headers=H)
    assert r.status_code == 200 and r.get_json()["movements"][0]["cuenta"] is None


def test_aportacion_por_encima_del_limite_400_y_no_se_guarda(libro):
    _post(libro, URL, tipo="aportacion", fecha="2026-01-01", importe=100_000)
    err = _post(libro, URL, status=400, tipo="aportacion", fecha="2026-02-01", importe=60_000)
    assert "150.000" in err["error"]
    n = sqlite3.connect(libro.db).execute("SELECT COUNT(*) FROM irpf_cuenta_fe").fetchone()
    assert n == (1,)


def test_disposicion_sin_valor_liquidativo_400(libro):
    _post(libro, URL, tipo="aportacion", fecha="2026-01-01", importe=1_000)
    _post(libro, URL, status=400, tipo="disposicion", fecha="2027-01-01", importe=500)


def test_borrar_una_disposicion_que_dejaria_pasar_del_limite_400(libro):
    _post(libro, URL, tipo="aportacion", fecha="2026-01-01", importe=150_000)
    ev = _post(libro, URL, tipo="disposicion", fecha="2027-01-01", importe=60_000,
               valor_liquidativo=300_000)["eventos"]
    _post(libro, URL, tipo="aportacion", fecha="2027-02-01", importe=30_000)
    _post(libro, URL, status=400, id=ev[1]["id"], delete=True)
    _post(libro, URL, status=404, id=999, delete=True)


def test_el_ejercicio_lleva_el_bloque_y_la_disposicion_al_cajon(libro):
    _alta(libro, "buy", 100, 200, "2026-02-01", cuenta="CAIFE")
    _alta(libro, "sell", 100, 300, "2026-03-01", cuenta="CAIFE")
    _post(libro, URL, tipo="aportacion", fecha="2026-01-01", importe=20_000)
    _post(libro, URL, tipo="disposicion", fecha="2026-06-01", importe=30_000,
          valor_liquidativo=30_000)
    e = libro.get("/api/cartera/irpf/ejercicio?ano=2026").get_json()
    # La venta de dentro (+10.000) no integra; la disposición sí, sin exención
    # porque la aportación no tiene cinco años.
    assert e["exacto"]["ganancias"]["saldo"] == pytest.approx(10_000.0)
    assert e["transmisiones"] == []
    b = e["cuenta_fe"]
    assert b["hay"] and b["disposiciones"][0]["computable"] == 10_000.0
    assert b["convalidacion"]["estado"] == "convalidado"
