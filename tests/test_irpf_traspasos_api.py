"""F4 en el panel: alta de un traspaso entre IIC, su validación (R8), la
importación y exportación, las alertas y el ejercicio.

Base temporal y mercado fijado a mano, como `tests/test_irpf_dividendos_api.py`.
Nunca toca la base real.
"""
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import alertas_cartera
import dashboard as D

H = {D.CSRF_HEADER: "1"}
A, B, ETF = "0P0000AAAA", "0P0000BBBB", "IE00B4L5Y983.DE"


@pytest.fixture
def libro(tmp_path, monkeypatch):
    db = str(tmp_path / "cartera.db")
    monkeypatch.setattr(D, "CARTERA_DB", db)
    monkeypatch.setattr(D, "_instrument_ccy", lambda s: "EUR")
    monkeypatch.setattr(D, "_fx_series_eur", lambda c: None)
    monkeypatch.setattr(D, "_fx_now", lambda c: 1.0)
    monkeypatch.setattr(D, "_last_price", lambda t: 120.0)
    monkeypatch.setattr(D, "_seed_geo_async", lambda *a, **k: None)
    monkeypatch.setattr(D, "_prefetch", lambda fn, ts: None)
    monkeypatch.setattr(D, "_resolve_symbol", lambda raw: (
        ("0P0000LUXX", "Fondo Lux", "Fondo") if raw == "LU0996182563" else ("", "", "")))
    monkeypatch.setattr(D, "PUBLIC_HOST", "")
    cli = D.app.test_client()
    cli.db = db
    return cli


def _post(cli, status=200, **body):
    r = cli.post("/api/cartera", json=body, headers=H)
    assert r.status_code == status, r.get_data(as_text=True)
    return r.get_json()


def _traspaso(cli, status=200, **body):
    base = {"origen": A, "qty": 10, "destino": B, "qty_destino": 50,
            "precio_destino": 25, "date": "2024-03-01"}
    r = cli.post("/api/cartera/traspaso", json={**base, **body}, headers=H)
    assert r.status_code == status, r.get_data(as_text=True)
    return r.get_json()


def _filas(db):
    c = sqlite3.connect(db)
    try:
        return c.execute("SELECT ticker, side, quantity, price, traspaso_id "
                         "FROM movements ORDER BY id").fetchall()
    finally:
        c.close()


def _alta_origen(cli, tk=A, kind="Fondo"):
    _post(cli, ticker=tk, side="buy", quantity=10, price=100, date="2020-01-10",
          symbol=1, kind=kind)


def test_alta_de_un_traspaso_apunta_dos_movimientos_enlazados(libro):
    _alta_origen(libro)
    d = _traspaso(libro)
    filas = _filas(libro.db)[1:]
    assert [(f[0], f[1], f[2]) for f in filas] == [(A, "traspaso_out", 10.0),
                                                   (B, "traspaso_in", 50.0)]
    assert filas[0][4] and filas[0][4] == filas[1][4]
    # Sin precio de origen, el valor trasladado es el del destino: 50 × 25.
    assert filas[0][3] == pytest.approx(125.0)
    b = next(p for p in d["positions"] if p["ticker"] == B)
    assert b["invested"] == pytest.approx(1000.0) and b["qty"] == 50
    assert d["avisos"] == []


def test_origen_etf_se_rechaza(libro):
    _alta_origen(libro, ETF, "ETF")
    e = _traspaso(libro, 400, origen=ETF)["error"]
    assert "ETF" in e and "94" in e


def test_destino_etf_se_rechaza(libro):
    _alta_origen(libro)
    e = _traspaso(libro, 400, destino=ETF)["error"]
    assert "ETF" in e and "destino" in e


def test_un_valor_que_no_es_fondo_se_rechaza(libro):
    _alta_origen(libro, "AAPL", "Acción")
    assert "no es un fondo" in _traspaso(libro, 400, origen="AAPL")["error"]


def test_mas_participaciones_de_las_que_hay_se_rechaza(libro):
    _alta_origen(libro)
    e = _traspaso(libro, 400, qty=11)["error"]
    assert "10" in e
    assert len(_filas(libro.db)) == 1


def test_fondo_extranjero_avisa_sin_rechazar(libro):
    _post(libro, ticker="LU0996182563", side="buy", quantity=10, price=100,
          date="2020-01-10")
    d = _traspaso(libro, origen="LU0996182563")
    (aviso,) = d["avisos"]
    assert "CNMV" in aviso and "LU" in aviso and "94.1 a" in aviso


def test_un_traspaso_no_se_edita_y_se_borra_entero(libro):
    _alta_origen(libro)
    _traspaso(libro)
    ids = [r[0] for r in sqlite3.connect(libro.db).execute("SELECT id FROM movements")]
    r = libro.patch(f"/api/cartera/{ids[1]}", json={"price": 1}, headers=H)
    assert r.status_code == 400
    assert libro.delete(f"/api/cartera/{ids[2]}", headers=H).status_code == 200
    assert [f[1] for f in _filas(libro.db)] == ["buy"]


def test_el_ejercicio_lista_el_traspaso_y_la_retencion_del_reembolso(libro):
    _alta_origen(libro)
    _traspaso(libro)
    _post(libro, ticker=B, side="sell", quantity=50, price=30, date="2024-06-01", symbol=1)
    d = libro.get("/api/cartera/irpf/ejercicio?ano=2024").get_json()
    (t,) = d["traspasos"]
    assert (t["origen"], t["destino"], t["coste_trasladado"]) == (A, B, 1000.0)
    assert all(h["tipo"] != "traspaso" for h in d["rendimientos"])
    (v,) = d["transmisiones"]
    assert v["resultado"] == 500.0 and v["retencion_estimada"]["importe"] == 95.0


# ── CSV ───────────────────────────────────────────────────────────────────
def test_la_exportacion_lleva_el_enlace_y_vuelve_a_entrar(libro):
    _alta_origen(libro)
    _traspaso(libro)
    csv = libro.get("/api/cartera/export").data.decode("utf-8-sig")
    assert csv.splitlines()[0].endswith(",pais_div,ret_origen,ret_es,traspaso_id")
    assert ",traspaso_salida," in csv and ",traspaso_entrada," in csv
    rows, errores, _ = D._parse_upload("c.csv", csv.encode("utf-8-sig"))
    assert errores == []
    assert [r["side"] for r in rows] == ["buy", "traspaso_out", "traspaso_in"]
    assert rows[1]["traspaso_id"] == rows[2]["traspaso_id"] and rows[1]["traspaso_id"]


def test_un_csv_de_antes_entra_igual(libro):
    """Las palabras de un extracto («Traspaso salida») siguen leyéndose como
    antes: solo el código propio con su enlace es un traspaso."""
    texto = ("fecha,ticker,tipo,cantidad,precio\n"
             "2024-01-01,AAA,compra,10,5\n2024-02-01,AAA,Traspaso salida,4,6\n"
             "2024-02-01,BBB,Traspaso entrada,4,6\n")
    rows, errores, _ = D._parse_upload("c.csv", texto.encode())
    assert errores == []
    assert [(r["side"], r.get("traspaso_id")) for r in rows] == [
        ("buy", None), ("sell", None), ("buy", None)]


def test_un_traspaso_importado_sin_enlace_o_con_etf_es_un_error(libro):
    texto = ("fecha,ticker,tipo,cantidad,precio,traspaso_id\n"
             f"2024-02-01,{A},traspaso_salida,4,6,\n"
             f"2024-02-01,{ETF},traspaso_entrada,4,6,x1\n")
    rows, errores, _ = D._parse_upload("c.csv", texto.encode())
    assert rows == [] and len(errores) == 2


# ── las alertas no cuentan dos veces ──────────────────────────────────────
def test_alertas_el_traspaso_mueve_la_posicion_al_destino(libro):
    _alta_origen(libro)
    _traspaso(libro)
    assert alertas_cartera.open_positions(libro.db) == [B]


def test_la_cabecera_de_exportacion_anterior_se_sigue_reconociendo(libro):
    """El escape de fórmulas solo se deshace en un fichero propio: la cabecera
    de antes de F4 (sin `traspaso_id`) tiene que seguir contando como propia."""
    texto = ("fecha,ticker,nombre,tipo,cantidad,precio,comision,nota,pais_div,ret_origen,ret_es\n"
             "2024-01-01,AAA,,compra,1,5,0,'=1+1,,,\n")
    rows, errores, _ = D._parse_upload("c.csv", texto.encode())
    assert errores == [] and rows[0]["note"] == "=1+1"


def test_plan_titula_las_dos_patas_del_traspaso():
    from cartera import plan
    assert plan.SIDE_TXT["traspaso_out"] == "Traspaso (salida)"
    assert plan.SIDE_TXT["traspaso_in"] == "Traspaso (entrada)"
    js = open("static/cartera-movs.js", encoding="utf-8").read()
    assert 'traspaso_out: "Traspaso (salida)"' in js and 'traspaso_in: "Traspaso (entrada)"' in js
