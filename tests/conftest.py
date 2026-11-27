"""Aislamiento común: ningún test habla con OKX de verdad.

La configuración por defecto de OKX apunta al `.env` real de esta máquina, y
desde que el total de la cartera suma los futuros, cualquier test que pida
`/api/cartera/estado` la leería. Cada test parte sin claves y sin caché; el que
necesite OKX pone su propio `.env` falso y parchea `okx.http_get`.
"""
import sys

import pytest


@pytest.fixture(autouse=True)
def _sin_okx_real(monkeypatch, tmp_path):
    monkeypatch.setenv("CARTERA_OKX_ENV", str(tmp_path / "sin-claves.env"))
    d = sys.modules.get("dashboard")
    if d is not None and hasattr(d, "_FUT_CACHE"):
        d._FUT_CACHE.clear()
    yield
