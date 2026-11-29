"""Probabilidad de que EE. UU. esté en recesión (NBER), no la fase del reloj.

POR QUÉ HACE FALTA
------------------
El reloj de la OCDE mide el ciclo de CRECIMIENTO. Su cuadrante «arriba y
cayendo» es una desaceleración, y contra el NBER (2000-2025) salía en el 40 %
de los meses de expansión; cuando Desaceleración + Crisis sumaban ≥ 0,9, sólo
el 30 % de esos meses eran recesión. Sus probabilidades dicen dónde está el
reloj, no si hay recesión.

EL MODELO
---------
Una logística con regularización L2 sobre tres datos, uno por familia:

    sahm       — mercado laboral (regla de Sahm en tiempo real)
    cli_lvl    — indicador adelantado (CLI OCDE − 100)
    composite  — termómetro compuesto de los pilares (crédito, riesgo, actividad…)

Se eligieron pocos a propósito: en 2000-2025 hay TRES recesiones (28 meses) y
con más datos el modelo memoriza episodios. Validado dejando fuera un bloque
entero cada vez (2000-04, 2005-12, 2013-hoy, cada uno con una recesión):
Brier 0,047 frente a 0,084 de decir siempre la tasa base.

Se reentrena en cada foto con el USREC de FRED, salvo los últimos
`UNDATED_MONTHS`: el NBER fecha las recesiones con ~1 año de retraso y FRED
rellena esos meses con 0 provisional.

Limitaciones: tres episodios son pocos; los datos son la añada revisada, no la
que se publicó en cada momento; y el pilar de crédito no tiene high yield antes
de 2023 (FRED sólo sirve tres años de ICE BofA).
"""
from __future__ import annotations

import numpy as np

FEATURES = ("sahm", "cli_lvl", "composite")
LAMBDA = 1.0
UNDATED_MONTHS = 12
BLOCKS = (("2000-06", "2004-12"), ("2005-01", "2012-12"), ("2013-01", "9999-12"))


def _shift_month(month: str, k: int) -> str:
    y, m = int(month[:4]), int(month[5:7]) - k
    while m < 1:
        y, m = y - 1, m + 12
    return f"{y:04d}-{m:02d}"


def row(h: dict) -> dict:
    """Los datos del modelo a partir de un mes del historial del ciclo."""
    lvl = h.get("level")
    return {"sahm": h.get("sahm"), "cli_lvl": None if lvl is None else lvl - 100,
            "composite": h.get("composite")}


def _fit(X: np.ndarray, y: np.ndarray, lam: float = LAMBDA) -> np.ndarray:
    """Newton-Raphson; el término independiente casi no se penaliza."""
    w = np.zeros(X.shape[1])
    pen = lam * np.r_[1e-6, np.ones(X.shape[1] - 1)]
    for _ in range(100):
        p = 1 / (1 + np.exp(-np.clip(X @ w, -50, 50)))
        g = X.T @ (p - y) + pen * w
        H = X.T @ (X * (p * (1 - p))[:, None]) + np.diag(pen)
        step = np.linalg.solve(H, g)
        w -= step
        if np.abs(step).max() < 1e-9:
            break
    return w


def _design(X: np.ndarray, mu: np.ndarray, sd: np.ndarray) -> np.ndarray:
    return np.c_[np.ones(len(X)), (X - mu) / sd]


def _train(X: np.ndarray, y: np.ndarray):
    mu, sd = X.mean(0), X.std(0)
    sd = np.where(sd > 0, sd, 1.0)
    return mu, sd, _fit(_design(X, mu, sd), y)


def _predict(model, X: np.ndarray) -> np.ndarray:
    mu, sd, w = model
    return 1 / (1 + np.exp(-np.clip(_design(X, mu, sd) @ w, -50, 50)))


def estimate(history: list[dict], usrec, now: dict) -> dict | None:
    """Probabilidad de recesión hoy, o None si no hay con qué estimarla."""
    if not usrec or any(now.get(f) is None for f in FEATURES):
        return None
    rec = {d[:7]: v for d, v in usrec}
    last = _shift_month(max(rec), UNDATED_MONTHS)
    rows = [(h["month"], r, rec[h["month"]]) for h in history
            if h["month"] <= last and h["month"] in rec
            and all((r := row(h))[f] is not None for f in FEATURES)]
    if not rows:
        return None
    months = [m for m, _, _ in rows]
    X = np.array([[r[f] for f in FEATURES] for _, r, _ in rows], dtype=float)
    y = np.array([v for _, _, v in rows], dtype=float)
    if y.sum() == 0 or y.sum() == len(y):
        return None

    # Fuera de muestra: cada bloque lo predice un modelo entrenado sin él.
    pred, blocks = np.full(len(y), np.nan), []
    for a, b in BLOCKS:
        te = np.array([a <= m <= b for m in months])
        tr = ~te
        if not te.any() or y[tr].sum() == 0:
            continue
        pred[te] = _predict(_train(X[tr], y[tr]), X[te])
        blocks.append({"from": a, "to": min(b, last), "n": int(te.sum()), "positives": int(y[te].sum())})
    ok = ~np.isnan(pred)
    model = _train(X, y)
    p = float(_predict(model, np.array([[now[f] for f in FEATURES]], dtype=float))[0])
    return {
        "prob": p,
        "features": {f: now[f] for f in FEATURES},
        "trained_through": last,
        "n": len(y),
        "positives": int(y.sum()),
        "brier_oos": float(np.mean((pred[ok] - y[ok]) ** 2)) if ok.any() else None,
        "brier_base": float(np.mean((y.mean() - y) ** 2)),
        "blocks": blocks,
    }

