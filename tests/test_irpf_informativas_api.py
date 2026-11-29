"""F6 en el panel: alta de los lados nuevos, entidades, declaraciones 720/721,
importación y exportación, y el ejercicio.

Base temporal y mercado fijado a mano. Nunca toca la base real.
"""
import os
import sqlite3
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import alertas_cartera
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
        [100.0], index=pd.to_datetime(["2024-12-31"])) if t == ETF else None)
    monkeypatch.setattr(D, "_seed_geo_async", lambda *a, **k: None)
    monkeypatch.setattr(D, "_prefetch", lambda fn, ts: None)
    monkeypatch.setattr(D, "_resolve_symbol", lambda raw: ("", "", ""))
    monkeypatch.setattr(D, "PUBLIC_HOST", "")
    cli = D.app.test_client()
    cli.db = db
    return cli


def _post(cli, url="/api/cartera", status=200, **body):
    r = cli.post(url, json=body, headers=H)
    assert r.status_code == status, r.get_data(as_text=True)
    return r.get_json()


def _alta(cli, side, qty, price, date, ticker=ETF, **kw):
    return _post(cli, ticker=ticker, side=side, quantity=qty, price=price, date=date,
                 symbol=1, kind="ETF", **kw)


def test_liberadas_se_guardan_sin_precio_y_reparten_el_coste(libro):
    _alta(libro, "buy", 100, 10, "2024-01-01")
    d = _alta(libro, "liberadas", 10, 99, "2024-06-01", fee=3)
    p = next(x for x in d["positions"] if x["ticker"] == ETF)
    assert p["qty"] == pytest.approx(110.0) and p["invested"] == pytest.approx(1000.0)
    fila = sqlite3.connect(libro.db).execute(
        "SELECT side, price, fee FROM movements WHERE side='liberadas'").fetchone()
    assert fila == ("liberadas", 0.0, 0.0)
    assert alertas_cartera.open_positions(libro.db) == [ETF]


def test_donacion_y_derechos_llegan_al_ejercicio(libro):
    _alta(libro, "buy", 10, 5, "2020-01-01")
    _alta(libro, "buy", 10, 12, "2021-01-01")
    _alta(libro, "venta_derechos", 20, 0.5, "2024-03-01")
    _alta(libro, "donacion", 20, 8, "2024-04-01")
    e = libro.get("/api/cartera/irpf/ejercicio?ano=2024").get_json()
    assert e["exacto"]["ganancias"]["saldo"] == pytest.approx(30.0 + 10.0)
    (dn,) = e["lucrativas"]["donaciones"]
    assert dn["resultado"] == pytest.approx(-10.0) and dn["computable"] == pytest.approx(30.0)
    assert e["lucrativas"]["derechos"][0]["retencion_estimada"] == pytest.approx(1.9)
    (dt,) = [h for h in e["transmisiones"] if h.get("donacion")]
    assert [x["computable"] for x in dt["donacion"]["lotes"]] == [30.0, 0.0]


def test_herencia_entra_con_su_valor_y_avisa_del_pacto(libro):
    _alta(libro, "herencia_in", 10, 7, "2024-05-10")
    e = libro.get("/api/cartera/irpf/ejercicio?ano=2024").get_json()
    assert e["lucrativas"]["recibidas"][0]["valor"] == pytest.approx(70.0)
    assert e["completo"] is True


def test_entidad_y_declarado_cambian_el_720(libro):
    _alta(libro, "buy", 600, 80, "2024-03-01")
    b = lambda: next(x for x in libro.get("/api/cartera/irpf/ejercicio?ano=2024").get_json()
                     ["informativas"]["bloques"] if x["bloque"] == "valores")
    assert b()["obligacion"] == "indeterminado" and b()["sin_entidad"] == [ETF]
    r = _post(libro, "/api/cartera/irpf/entidades", clave=ETF.lower(), entidad="Broker",
              pais="de")
    assert r["entidades"] == [{"clave": ETF, "entidad": "Broker", "pais": "DE"}]
    assert b()["valor"] == pytest.approx(60000.0) and b()["obligacion"] == "sí"
    _post(libro, "/api/cartera/irpf/entidades", clave=ETF, entidad="Banco", pais="ES")
    assert b()["obligacion"] == "no"
    _post(libro, "/api/cartera/irpf/entidades", clave=ETF, delete=True)
    _post(libro, "/api/cartera/irpf/entidades", status=404, clave=ETF, delete=True)
    _post(libro, "/api/cartera/irpf/entidades", status=400, clave=ETF, pais="Alemania")
    r = _post(libro, "/api/cartera/irpf/declarado", ano=2023, modelo="720", bloque="valores",
              valor=50000)
    assert r["declarados"] == [{"ano": 2023, "modelo": "720", "bloque": "valores",
                                "valor": 50000.0}]
    _post(libro, "/api/cartera/irpf/entidades", clave="custodio:OKX", entidad="OKX", pais="MT")
    _post(libro, "/api/cartera/irpf/entidades", clave=ETF, entidad="Broker", pais="DE")
    assert b()["ultimo_declarado"] == {"ano": 2023, "valor": 50000.0}
    assert b()["obligacion"] == "no"          # +10.000 € respecto de 2023
    _post(libro, "/api/cartera/irpf/declarado", status=400, ano=2023, modelo="720",
          bloque="otro", valor=1)
    _post(libro, "/api/cartera/irpf/declarado", ano=2023, modelo="720", bloque="valores",
          delete=True)
    e = libro.get("/api/cartera/irpf/ejercicio?ano=2024").get_json()
    assert e["declarados"] == [] and {x["clave"] for x in e["entidades"]} == {ETF, "custodio:OKX"}


# ── importación y exportación ────────────────────────────────────────────
def test_los_codigos_nuevos_salen_y_vuelven_a_entrar(libro):
    _alta(libro, "buy", 100, 10, "2024-01-01")
    _alta(libro, "liberadas", 10, 0, "2024-02-01")
    _alta(libro, "venta_derechos", 100, 0.1, "2024-03-01")
    _alta(libro, "herencia_in", 5, 9, "2024-04-01")
    _alta(libro, "donacion_in", 5, 9, "2024-04-02")
    _alta(libro, "donacion", 5, 9, "2024-05-01")
    csv = libro.get("/api/cartera/export").data.decode("utf-8-sig")
    for t in ("acciones_liberadas", "venta_derechos", "herencia", "donacion_recibida",
              "donacion_entregada"):
        assert f",{t}," in csv, t
    rows, errores, _ = D._parse_upload("c.csv", csv.encode("utf-8-sig"))
    assert errores == []
    assert [r["side"] for r in rows] == ["buy", "liberadas", "venta_derechos", "herencia_in",
                                         "donacion_in", "donacion"]


def test_un_csv_de_antes_con_palabras_de_extracto_entra_igual(libro):
    """«Derechos» o «Acciones liberadas» sueltas siguen yendo por el signo, y
    la cabecera de ocho columnas de antes de F3 sigue contando como propia."""
    texto = ("fecha,ticker,nombre,tipo,cantidad,precio,comision,nota\n"
             "2024-01-01,AAA,,compra,10,5,0,'=1\n"
             "2024-02-01,AAA,,Derechos,-10,0.2,0,\n"
             "2024-02-02,AAA,,Acciones liberadas,1,0,0,\n"
             "2024-02-03,AAA,,acciones_liberadas,1,,0,\n")
    rows, errores, _ = D._parse_upload("c.csv", texto.encode())
    assert errores == [] and rows[0]["note"] == "=1"
    assert [r["side"] for r in rows] == ["buy", "sell", "buy", "liberadas"]
    assert rows[3]["price"] == 0.0


def test_las_etiquetas_de_los_lados_nuevos():
    from cartera import plan
    js = open("static/cartera-movs.js", encoding="utf-8").read()
    for side in ("donacion", "herencia_in", "donacion_in", "liberadas", "venta_derechos"):
        assert side in plan.SIDE_TXT
        assert f"{side}:" in js, side
