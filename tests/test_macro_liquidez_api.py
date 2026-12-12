"""El endpoint `/api/cartera/liquidez`: foto fresca sin recalcular; si el
recálculo falla, la vieja marcada como vieja, o un error claro si no hay ninguna."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dashboard as D
from macro import liquidity as L
from macro import liquidity_global as G
from macro import web as W


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "SNAPSHOT_PATH", str(tmp_path / "liquidez.json"))
    monkeypatch.setattr(W, "_liq_last_fail", 0.0)
    return D.app.test_client()


def test_foto_fresca_se_sirve_sin_recalcular(cliente, monkeypatch):
    L.write_snapshot({"regime": {"key": "neutral"}, "generated_at": W.time.time()})
    monkeypatch.setattr(L, "refresh", lambda **kw: pytest.fail("no debía recalcular"))
    r = cliente.get("/api/cartera/liquidez")
    assert r.status_code == 200 and r.get_json()["regime"]["key"] == "neutral"
    assert "stale" not in r.get_json()
    assert r.headers["Cache-Control"] == "private, max-age=300"


def test_foto_de_mas_de_un_dia_se_recalcula(cliente, monkeypatch):
    L.write_snapshot({"regime": {"key": "neutral"}, "generated_at": W.time.time() - 27 * 3600})
    monkeypatch.setattr(L, "refresh", lambda **kw: L.write_snapshot(
        {"regime": {"key": "tension"}, "generated_at": W.time.time()}))
    assert cliente.get("/api/cartera/liquidez").get_json()["regime"]["key"] == "tension"


def test_si_el_recalculo_falla_sirve_la_vieja_marcada(cliente, monkeypatch):
    L.write_snapshot({"regime": {"key": "neutral"}, "generated_at": 1.0})

    def roto(**kw):
        raise OSError("red caída")

    monkeypatch.setattr(L, "refresh", roto)
    r = cliente.get("/api/cartera/liquidez")
    assert r.status_code == 200 and r.get_json()["stale"] is True


def test_sin_foto_y_recalculo_roto_da_error_claro(cliente, monkeypatch):
    def roto(**kw):
        raise L.LiquidityError("faltan series")

    monkeypatch.setattr(L, "refresh", roto)
    r = cliente.get("/api/cartera/liquidez")
    assert r.status_code == 502 and "liquidez" in r.get_json()["error"]


def test_el_ciclo_sigue_en_su_ruta(cliente):
    assert "/api/cartera/ciclo" in {r.rule for r in D.app.url_map.iter_rules()}


def test_el_endpoint_sirve_el_bloque_global(cliente):
    import json

    from test_macro_liquidity_global import NOW, world

    snap = L.snapshot(world(), [{"id": "WALCL", "ok": True, "stale": False, "fetched_at": NOW}],
                      now=W.time.time())
    L.write_snapshot(snap)
    r = cliente.get("/api/cartera/liquidez")
    g = r.get_json()["global"]
    assert r.status_code == 200 and g["unit"] == "usd_bn" and g["windows"] == ["13w", "26w", "52w"]
    assert [b["key"] for b in g["banks"]] == [b["key"] for b in G.BANKS]
    assert set(g["total"]) == {"value_bn", "as_of", "coverage", "excluded_stale", "partial",
                               "banks_missing", "chg", "history"}
    assert set(g["banks"][0]) == {"key", "country", "bank", "currency", "freq", "status", "as_of",
                                  "data_date", "age_days", "stale", "confidence", "note", "assets_local",
                                  "assets_usd_bn", "fx", "fx_as_of", "chg"}
    assert set(g["banks"][0]["chg"]["13w"]) == {"usd_bn", "qty_bn", "fx_bn", "qty_pct", "state",
                                                "policy_from", "policy_to"}
    assert len(g["total"]["history"]) == 156
    assert r.get_json()["regime"]["key"] and len(json.dumps(g)) < 400_000


def test_la_peticion_web_recalcula_con_el_pboc_solo_de_disco(cliente, monkeypatch):
    L.write_snapshot({"regime": {"key": "neutral"}, "generated_at": W.time.time() - 27 * 3600})
    seen = {}

    def falso(**kw):
        seen.update(kw)
        return L.write_snapshot({"regime": {"key": "tension"}, "generated_at": W.time.time()})

    monkeypatch.setattr(L, "refresh", falso)
    assert cliente.get("/api/cartera/liquidez").status_code == 200
    assert seen == {"pboc_offline": True}
