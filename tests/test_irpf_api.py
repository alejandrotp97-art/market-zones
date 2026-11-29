"""El ejercicio fiscal en el panel: tabla de saldos, migración y rutas.

Mismo patrón que `tests/test_cartera_rendimiento.py`: base temporal y mercado
fijado a mano en el módulo del panel. Nunca toca la base real.
"""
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
    monkeypatch.setattr(D, "PUBLIC_HOST", "")
    return D.app.test_client()


def _post(cli, **body):
    r = cli.post("/api/cartera", json=body, headers=H)
    assert r.status_code == 200, r.get_data(as_text=True)


def _libro_viejo(db, pending):
    """Una base como las de antes de la tabla: solo `portfolio_goal`."""
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE portfolio_goal(id INTEGER PRIMARY KEY CHECK (id = 1), "
              "capital REAL, horizon_years REAL, monthly REAL, pending_losses REAL)")
    c.execute("INSERT INTO portfolio_goal(id, pending_losses) VALUES(1, ?)", (pending,))
    c.commit()
    c.close()


def _saldos(db):
    c = sqlite3.connect(db)
    filas = c.execute("SELECT ano_origen, cajon, importe, origen "
                      "FROM irpf_saldos_pendientes").fetchall()
    c.close()
    return filas


# ── migración de portfolio_goal.pending_losses ───────────────────────────
def test_la_migracion_pasa_el_numero_viejo_a_sin_ano_una_sola_vez(libro, monkeypatch):
    llamadas = []
    monkeypatch.setattr(backup_cartera, "make_backup",
                        lambda *a, **k: llamadas.append(a) or 0)
    _libro_viejo(D.CARTERA_DB, 1234.5)
    D._cartera_conn().close()
    D._cartera_conn().close()
    assert _saldos(D.CARTERA_DB) == [(None, "ganancias", 1234.5, "migracion")]
    assert len(llamadas) == 1
    # la columna vieja sigue ahí, intacta
    c = sqlite3.connect(D.CARTERA_DB)
    assert c.execute("SELECT pending_losses FROM portfolio_goal").fetchone() == (1234.5,)
    c.close()


def test_la_copia_se_hace_antes_de_escribir(libro, monkeypatch):
    vistos = []

    def copia(db, *a, **k):
        c = sqlite3.connect(db)
        tabla = c.execute("SELECT name FROM sqlite_master WHERE name="
                          "'irpf_saldos_pendientes'").fetchone()
        vistos.append(c.execute("SELECT COUNT(*) FROM irpf_saldos_pendientes").fetchone()[0]
                      if tabla else 0)
        c.close()
        return 0

    monkeypatch.setattr(backup_cartera, "make_backup", copia)
    _libro_viejo(D.CARTERA_DB, 100.0)
    D._cartera_conn().close()
    assert vistos == [0]
    assert len(_saldos(D.CARTERA_DB)) == 1


def test_si_la_copia_falla_no_se_migra(libro, monkeypatch):
    monkeypatch.setattr(backup_cartera, "make_backup", lambda *a, **k: 1)
    _libro_viejo(D.CARTERA_DB, 100.0)
    D._cartera_conn().close()
    assert _saldos(D.CARTERA_DB) == []


def test_sin_numero_viejo_no_hay_migracion_ni_copia(libro, monkeypatch):
    llamadas = []
    monkeypatch.setattr(backup_cartera, "make_backup",
                        lambda *a, **k: llamadas.append(a) or 0)
    D._cartera_conn().close()
    assert _saldos(D.CARTERA_DB) == [] and llamadas == []


def test_borrar_el_saldo_migrado_no_lo_resucita(libro, monkeypatch):
    monkeypatch.setattr(backup_cartera, "make_backup", lambda *a, **k: 0)
    _libro_viejo(D.CARTERA_DB, 100.0)
    d = libro.get("/api/cartera/irpf/ejercicio?ano=2025").get_json()
    (s,) = [p for p in d["saldos"] if p["origen"] == "migracion"]
    r = libro.post("/api/cartera/irpf/saldos", json={"id": s["id"], "delete": True}, headers=H)
    assert r.status_code == 200
    D._cartera_conn().close()
    assert _saldos(D.CARTERA_DB) == []


# ── rutas ────────────────────────────────────────────────────────────────
def test_el_ejercicio_sale_del_libro_con_lo_exacto_y_lo_estimado_aparte(libro):
    _post(libro, ticker="IE00B4L5Y983.SG", side="buy", quantity=10, price=100,
          date="2024-01-10", symbol=True)
    _post(libro, ticker="IE00B4L5Y983.DE", side="buy", quantity=10, price=200,
          date="2024-06-10", symbol=True)
    _post(libro, ticker="IE00B4L5Y983.DE", side="sell", quantity=10, price=300,
          date="2025-03-01", symbol=True)
    d = libro.get("/api/cartera/irpf/ejercicio?ano=2025").get_json()
    assert d["exacto"]["ganancias"]["saldo"] == 2000.0      # el lote de .SG
    assert d["estimacion"]["base_liquidable"]["total"] == 2000.0
    assert d["estimacion"]["cuota"]["total"] == pytest.approx(380.0)   # 2000 × 19 %
    (t,) = d["transmisiones"]
    assert t["lotes"][0]["ticker"] == "IE00B4L5Y983.SG"


def test_un_ano_ilegible_es_400(libro):
    assert libro.get("/api/cartera/irpf/ejercicio?ano=abc").status_code == 400


def test_alta_y_baja_de_un_saldo_pendiente_con_su_caducidad(libro):
    r = libro.post("/api/cartera/irpf/saldos",
                   json={"ano_origen": 2022, "cajon": "ganancias", "importe": 300}, headers=H)
    assert r.status_code == 200, r.get_data(as_text=True)
    d = libro.get("/api/cartera/irpf/ejercicio?ano=2025").get_json()
    (p,) = d["arrastre"]["pendientes"]
    assert (p["ano_origen"], p["restante"], p["caduca"]) == (2022, 300.0, 2026)


@pytest.mark.parametrize("cuerpo", [
    {"ano_origen": 2022, "cajon": "otro", "importe": 300},
    {"ano_origen": 2022, "cajon": "ganancias", "importe": -5},
    {"ano_origen": 1800, "cajon": "ganancias", "importe": 5},
    {"ano_origen": "x", "cajon": "ganancias", "importe": 5},
])
def test_un_saldo_ilegible_se_rechaza(libro, cuerpo):
    r = libro.post("/api/cartera/irpf/saldos", json=cuerpo, headers=H)
    assert r.status_code == 400


def test_el_post_de_saldos_exige_la_cabecera_csrf(libro):
    r = libro.post("/api/cartera/irpf/saldos",
                   json={"ano_origen": 2022, "cajon": "ganancias", "importe": 300})
    assert r.status_code == 403


def test_publicada_sin_auth_la_ruta_queda_cerrada(libro, monkeypatch):
    monkeypatch.setattr(D, "PUBLIC_HOST", "example.org")
    monkeypatch.setattr(D, "CARTERA_BEHIND_AUTH", False)
    assert libro.get("/api/cartera/irpf/ejercicio?ano=2025").status_code == 403


def test_guardar_el_plan_sin_tocar_el_numero_no_pisa_un_saldo_fechado(libro, monkeypatch):
    """El formulario del plan manda todos sus campos. Fechar el saldo migrado y
    luego guardar el capital objetivo no puede devolverlo a «sin año»."""
    libro.post("/api/cartera/plan", json={"pending_losses": 500}, headers=H)
    (s,) = libro.get("/api/cartera/irpf/ejercicio?ano=2025").get_json()["saldos"]
    r = libro.post("/api/cartera/irpf/saldos",
                   json={"id": s["id"], "ano_origen": 2023, "cajon": "ganancias",
                         "importe": 500}, headers=H)
    assert r.status_code == 200
    libro.post("/api/cartera/plan", json={"capital": 1000, "pending_losses": 500}, headers=H)
    assert _saldos(D.CARTERA_DB) == [(2023, "ganancias", 500.0, "manual")]


def test_ningun_texto_de_las_rutas_fiscales_es_una_orden(libro):
    """La misma regla que `tests/test_plan.py` aplica a los módulos, sobre lo que
    devuelven las rutas: el ejercicio con avisos y los mensajes de error."""
    from test_plan import VERBOS_DE_ORDEN, _textos

    libro.post("/api/cartera/plan", json={"pending_losses": 50}, headers=H)
    _post(libro, ticker="0P0001CLDK.F", side="sell", quantity=1, price=10,
          date="2025-03-01", symbol=True)
    salidas = [libro.get("/api/cartera/irpf/ejercicio?ano=2025").get_json(),
               libro.get("/api/cartera/irpf/ejercicio?ano=abc").get_json(),
               libro.get("/api/cartera/irpf/ejercicio?ano=1800").get_json()]
    for cuerpo in ({"delete": True}, {"id": "x"}, {"ano_origen": "x"},
                   {"ano_origen": 1800}, {"cajon": "x"}, {"cajon": "ganancias"},
                   {"id": 999, "cajon": "ganancias", "importe": 1}):
        salidas.append(libro.post("/api/cartera/irpf/saldos", json=cuerpo,
                                  headers=H).get_json())
    texto = " ".join(_textos(salidas)).lower()
    assert "sin año" in texto
    for verbo in VERBOS_DE_ORDEN:
        assert verbo not in texto, f"aparece «{verbo}»"


# ── avisos de la revisión de T1+T2 (L7) ──────────────────────────────────
def test_si_la_copia_falla_no_se_reintenta_en_cada_conexion(libro, monkeypatch):
    """Una copia que falla una vez fallará en la siguiente conexión también:
    reintentarla en cada petición solo multiplica el coste. Se intenta una vez
    por proceso y libro, y sin copia sigue sin migrarse."""
    llamadas = []
    monkeypatch.setattr(backup_cartera, "make_backup",
                        lambda *a, **k: llamadas.append(a) or 1)
    _libro_viejo(D.CARTERA_DB, 100.0)
    for _ in range(3):
        D._cartera_conn().close()
    assert len(llamadas) == 1 and _saldos(D.CARTERA_DB) == []


def test_la_migracion_retiene_el_bloqueo_de_escritura_hasta_terminar(libro, monkeypatch):
    """Dos conexiones a la vez no pueden migrar las dos: mientras una copia y
    escribe, la otra no puede abrir una transacción de escritura."""
    bloqueada = []

    def copia(db, *a, **k):
        otra = sqlite3.connect(db, timeout=0)
        try:
            otra.execute("BEGIN IMMEDIATE")
            bloqueada.append(False)
            otra.rollback()
        except sqlite3.OperationalError:
            bloqueada.append(True)
        finally:
            otra.close()
        return 0

    monkeypatch.setattr(backup_cartera, "make_backup", copia)
    _libro_viejo(D.CARTERA_DB, 100.0)
    D._cartera_conn().close()
    assert bloqueada == [True]
    assert len(_saldos(D.CARTERA_DB)) == 1


def test_borrar_un_saldo_que_no_existe_es_404(libro):
    r = libro.post("/api/cartera/irpf/saldos", json={"id": 999, "delete": True}, headers=H)
    assert r.status_code == 404


def test_el_ejercicio_publica_las_perdidas_en_suspenso(libro):
    _post(libro, ticker="IE00B4L5Y983.DE", side="buy", quantity=10, price=100,
          date="2025-01-10", symbol=True)
    _post(libro, ticker="IE00B4L5Y983.DE", side="sell", quantity=10, price=50,
          date="2025-03-10", symbol=True)
    _post(libro, ticker="IE00B4L5Y983.DE", side="buy", quantity=10, price=60,
          date="2025-04-10", symbol=True)
    d = libro.get("/api/cartera/irpf/ejercicio?ano=2025").get_json()
    assert d["exacto"]["ganancias"]["saldo"] == 0.0
    (s,) = d["diferidas"]["en_suspenso"]
    assert (s["importe"], s["hasta"], s["clave"]) == (-500.0, "2025-05-10", "IE00B4L5Y983")
    (t,) = d["transmisiones"]
    assert t["perdida_diferida"]["importe"] == -500.0 and t["computable"] == 0.0
