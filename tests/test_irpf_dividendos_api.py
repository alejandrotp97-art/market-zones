"""F3 en el panel: columnas nuevas del dividendo, el gasto deducible, la
importación y exportación, y el bloque de doble imposición del ejercicio.

Base temporal y mercado fijado a mano, como `tests/test_irpf_api.py`. Nunca
toca la base real.
"""
import io
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import backup_cartera
import dashboard as D

H = {D.CSRF_HEADER: "1"}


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
    monkeypatch.setattr(D, "_resolve_symbol", lambda raw: ("", "", ""))
    monkeypatch.setattr(D, "PUBLIC_HOST", "")
    return D.app.test_client()


def _post(cli, status=200, **body):
    r = cli.post("/api/cartera", json=body, headers=H)
    assert r.status_code == status, r.get_data(as_text=True)
    return r.get_json()


def _filas(db):
    c = sqlite3.connect(db)
    try:
        return c.execute("SELECT side, quantity, price, fee, div_pais, ret_origen, ret_es "
                         "FROM movements ORDER BY id").fetchall()
    finally:
        c.close()


def _upload(cli, texto, nombre="m.csv"):
    data = {"file": (io.BytesIO(texto.encode("utf-8")), nombre)}
    r = cli.post("/api/cartera/upload", data=data, headers=H,
                 content_type="multipart/form-data")
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


# ── migración ─────────────────────────────────────────────────────────────
def test_la_migracion_solo_anade_columnas_y_deja_null_lo_apuntado(tmp_path, monkeypatch):
    db = str(tmp_path / "viejo.db")
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE movements(id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, "
              "ticker TEXT, side TEXT, quantity REAL, price REAL, fee REAL, note TEXT, "
              "created TEXT DEFAULT CURRENT_TIMESTAMP)")
    c.execute("INSERT INTO movements(date,ticker,side,quantity,price,fee,note) "
              "VALUES('2025-05-01','AAA','div',1,100,19,'')")
    c.commit()
    c.close()
    monkeypatch.setattr(D, "CARTERA_DB", db)
    llamadas = []
    monkeypatch.setattr(backup_cartera, "make_backup", lambda *a, **k: llamadas.append(a))
    for _ in range(2):                                    # idempotente
        D._cartera_conn().close()
    assert _filas(db) == [("div", 1.0, 100.0, 19.0, None, None, None)]
    assert llamadas == []                                 # nada reescrito: sin copia


# ── alta ──────────────────────────────────────────────────────────────────
def test_el_alta_guarda_el_desglose_y_la_retencion_total_es_su_suma(libro):
    _post(libro, ticker="AAA", side="div", price=100, div_pais="us",
          ret_origen=15, ret_es=0, date="2025-05-01", symbol=1)
    assert _filas(D.CARTERA_DB) == [("div", 1.0, 100.0, 15.0, "US", 15.0, 0.0)]


def test_un_pais_ilegible_se_rechaza(libro):
    r = _post(libro, status=400, ticker="AAA", side="div", price=100,
              div_pais="Estados Unidos", ret_origen=15, symbol=1)
    assert "ISO" in r["error"]
    assert libro.get("/api/cartera").get_json()["movements"] == []


def test_una_retencion_total_que_no_cuadra_con_el_desglose_se_rechaza(libro):
    r = _post(libro, status=400, ticker="AAA", side="div", price=100, fee=20,
              div_pais="US", ret_origen=15, ret_es=0, symbol=1)
    assert "no cuadra" in r["error"]


def test_el_desglose_no_se_guarda_en_una_compra(libro):
    _post(libro, ticker="AAA", side="buy", quantity=1, price=100, fee=1,
          div_pais="US", ret_origen=15, symbol=1)
    assert _filas(D.CARTERA_DB) == [("buy", 1.0, 100.0, 1.0, None, None, None)]


def test_el_gasto_se_guarda_con_cantidad_cero_y_no_crea_posicion(libro):
    p = _post(libro, ticker="AAA", side="gasto", price=12, date="2025-12-31", symbol=1)
    assert _filas(D.CARTERA_DB) == [("gasto", 0.0, 12.0, 0.0, None, None, None)]
    assert p["positions"] == []


# ── edición ───────────────────────────────────────────────────────────────
def test_editar_el_desglose_recalcula_la_retencion_total(libro):
    _post(libro, ticker="AAA", side="div", price=100, fee=19, date="2025-05-01", symbol=1)
    (mid,) = [m["id"] for m in libro.get("/api/cartera").get_json()["movements"]]
    r = libro.patch(f"/api/cartera/{mid}", json={"div_pais": "DE", "ret_origen": 26.375,
                                                 "ret_es": 0}, headers=H)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert _filas(D.CARTERA_DB) == [("div", 1.0, 100.0, 26.375, "DE", 26.375, 0.0)]
    # Dejar de ser dividendo borra el desglose: en una venta no significa nada.
    r = libro.patch(f"/api/cartera/{mid}", json={"side": "sell", "quantity": 1}, headers=H)
    assert _filas(D.CARTERA_DB)[0][4:] == (None, None, None)


# ── importación y exportación ────────────────────────────────────────────
VIEJO = ("fecha,ticker,tipo,cantidad,precio,comision,nota\n"
         "2024-01-15,SPY,compra,10,450.20,1.5,ejemplo\n"
         "2024-07-10,SPY,dividendo,6,1.75,1.58,retención 15%\n")


def test_un_csv_antiguo_se_importa_igual_que_antes(libro):
    _upload(libro, VIEJO)
    assert _filas(D.CARTERA_DB) == [("buy", 10.0, 450.2, 1.5, None, None, None),
                                    ("div", 6.0, 1.75, 1.58, None, None, None)]


def test_un_csv_con_desglose_lo_guarda_solo_en_los_dividendos(libro):
    _upload(libro, "fecha,ticker,tipo,cantidad,precio,comision,pais_div,ret_origen,ret_es\n"
                   "2025-01-15,SPY,compra,1,100,1,US,9,9\n"
                   "2025-07-10,SPY,dividendo,1,100,15,us,15,0\n"
                   "2025-12-31,SPY,gasto,,12,,,,\n")
    assert _filas(D.CARTERA_DB) == [("buy", 1.0, 100.0, 1.0, None, None, None),
                                    ("div", 1.0, 100.0, 15.0, "US", 15.0, 0.0),
                                    ("gasto", 0.0, 12.0, 0.0, None, None, None)]


def test_la_exportacion_lleva_el_desglose_y_vuelve_a_entrar(libro):
    _post(libro, ticker="AAA", side="div", price=100, div_pais="US",
          ret_origen=15, ret_es=0, date="2025-05-01", symbol=1)
    _post(libro, ticker="AAA", side="gasto", price=12, date="2025-12-31", symbol=1)
    csv = libro.get("/api/cartera/export").data.decode("utf-8-sig")
    assert csv.splitlines()[0].endswith(",pais_div,ret_origen,ret_es")
    rows, errores, _ = D._parse_upload("c.csv", csv.encode("utf-8-sig"))
    assert errores == []
    assert [(r["side"], r["div_pais"], r["ret_origen"], r["ret_es"]) for r in rows] == [
        ("div", "US", 15.0, 0.0), ("gasto", None, None, None)]


# ── el ejercicio ─────────────────────────────────────────────────────────
def test_el_ejercicio_trae_el_bloque_de_dividendos(libro):
    _post(libro, ticker="AAA", side="div", price=100, div_pais="US",
          ret_origen=30, ret_es=0, date="2025-05-01", symbol=1)
    _post(libro, ticker="AAA", side="gasto", price=10, date="2025-12-31", symbol=1)
    e = libro.get("/api/cartera/irpf/ejercicio?ano=2025").get_json()
    assert e["exacto"]["rendimientos"]["gastos_deducibles"] == 10.0
    assert e["exacto"]["rendimientos"]["saldo"] == 90.0
    (us,) = e["dividendos"]["doble_imposicion"]["paises"]
    assert us["deduccion"] == 15.0 and us["recuperable_en_origen"] == 15.0
    assert e["estimacion"]["cuota_tras_deduccion"] == round(90 * 0.19 - 15, 2)
    assert [h["tipo"] for h in e["rendimientos"]] == ["dividendo", "gasto"]


def test_una_exportacion_de_antes_de_f3_se_sigue_reconociendo_como_propia():
    """El apóstrofo que escapa una fórmula solo se quita en NUESTRO fichero; un
    export de ocho columnas (antes del desglose) tiene que seguir contando."""
    viejo = (b"fecha,ticker,nombre,tipo,cantidad,precio,comision,nota\n"
             b"2024-01-15,SPY,,compra,1,100,0,'=SUMA(A1)\n")
    rows, errores, _ = D._parse_upload("cartera_2024.csv", viejo)
    assert errores == [] and rows[0]["note"] == "=SUMA(A1)"
