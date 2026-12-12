"""F0 gate: does the change in liquidity predict SPX / NDX / BTC returns?

The criteria live in research/liquidity/gate.md and were committed before the
first run (4a4c2d4). This script only applies them; it does not tune anything.

Run:  .venv/bin/python research/liquidity/study.py
Writes research/liquidity/results.json and prints one line per cell.
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from macro import sources as S  # noqa: E402
from zones import fetch_daily  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
LOOKBACKS = (4, 13)
ASSETS = {"SPX": "^GSPC", "NDX": "^NDX", "BTC": "BTC-USD"}
START, IS_END = "2009-01-01", "2019-12-31"
N_PLACEBO, MIN_SHIFT, SEED = 1000, 52, 7


def fred(sid: str, cache: S.Cache) -> pd.Series:
    rows, _ = S.fred(sid, cache, start="2002-01-01")
    s = pd.Series({pd.Timestamp(d): v for d, v in rows}, dtype=float).sort_index()
    return s[~s.index.duplicated()]


def asof(s: pd.Series, dates: pd.DatetimeIndex, lag_days: int = 0) -> pd.Series:
    """Last value public at each date: the observation must be <= date - lag."""
    shifted = s.copy()
    shifted.index = shifted.index + pd.Timedelta(days=lag_days)
    return shifted.reindex(shifted.index.union(dates)).ffill().reindex(dates)


def liquidity(cache: S.Cache) -> pd.DataFrame:
    walcl = fred("WALCL", cache)
    weds = walcl.index[walcl.index >= "2003-01-01"]
    tga = asof(fred("WTREGEN", cache), weds)
    rrp = asof(fred("RRPONTSYD", cache), weds).fillna(0.0) * 1e3   # billions -> millions
    nl_us = walcl.reindex(weds) - tga - rrp
    ecb = asof(fred("ECBASSETSW", cache), weds, 7) * asof(fred("DEXUSEU", cache), weds, 7)
    boj = asof(fred("JPNASSETS", cache), weds, 35) * 1e2 / asof(fred("DEXJPUS", cache), weds, 35)
    return pd.DataFrame({"NL_US": nl_us, "NL_GLB": nl_us + ecb + boj}).dropna()


def friday_closes(symbol: str, dates: pd.DatetimeIndex) -> pd.Series:
    d = fetch_daily(symbol, years=25)
    c = pd.Series(d["close"].to_numpy(float),
                  index=pd.DatetimeIndex(d["date"]).tz_localize(None).normalize())
    entry = dates + pd.Timedelta(days=2)                            # Friday after Wednesday
    pos = c.index.searchsorted(entry, side="left")                  # first close >= Friday
    ok = pos < len(c)
    out = pd.Series(np.nan, index=dates)
    out[ok] = c.to_numpy()[pos[ok]]
    # a stale match (holiday gaps > 4 days) is not an entry
    gap = np.full(len(dates), np.inf)
    gap[ok] = (c.index[pos[ok]] - entry[ok]).days
    out[gap > 4] = np.nan
    return out


def ic(x: np.ndarray, y: np.ndarray) -> float:
    m = np.isfinite(x) & np.isfinite(y)
    return float(spearmanr(x[m], y[m])[0]) if m.sum() > 30 else float("nan")


def partial_ic(x, y, z) -> float:
    """Spearman IC of x and y after removing the rank-linear effect of z from both."""
    m = np.isfinite(x) & np.isfinite(y) & np.isfinite(z)
    if m.sum() <= 30:
        return float("nan")
    r = [pd.Series(v[m]).rank().to_numpy() for v in (x, y, z)]
    zz = np.c_[np.ones(m.sum()), r[2]]
    res = [a - zz @ np.linalg.lstsq(zz, a, rcond=None)[0] for a in r[:2]]
    return float(np.corrcoef(*res)[0, 1])


def placebo_p(x: np.ndarray, y: np.ndarray, real: float, rng) -> float:
    m = np.isfinite(x) & np.isfinite(y)
    xs, ys = x[m], y[m]
    n = len(xs)
    shifts = rng.integers(MIN_SHIFT, n - MIN_SHIFT, N_PLACEBO)
    null = np.array([spearmanr(np.roll(xs, k), ys)[0] for k in shifts])
    return float((np.abs(null) >= abs(real)).mean())


def cell(liq: pd.Series, price: pd.Series, L: int, rng) -> dict:
    sig = np.log(liq).diff(L)
    fwd = np.log(price).shift(-L) - np.log(price)
    past = np.log(price) - np.log(price).shift(L)
    df = pd.DataFrame({"x": sig, "y": fwd, "z": past}).loc[START:]
    df = df[np.isfinite(df["x"]) & np.isfinite(df["y"])]
    is_, oos = df.loc[:IS_END], df.loc[IS_END:].iloc[1:]
    x, y = df["x"].to_numpy(), df["y"].to_numpy()
    t = np.arange(len(df), dtype=float)
    out = {
        "n_is": len(is_), "n_oos": len(oos),
        "ic_is": ic(is_["x"].to_numpy(), is_["y"].to_numpy()),
        "ic_oos": ic(oos["x"].to_numpy(), oos["y"].to_numpy()),
        "ic_full": ic(x, y),
        "clock": float(np.corrcoef(x, t)[0, 1]),
        "partial_oos": partial_ic(oos["x"].to_numpy(), oos["y"].to_numpy(), oos["z"].to_numpy()),
    }
    out["placebo_p"] = placebo_p(x, y, out["ic_full"], rng)
    out["checks"] = {
        "ic": out["ic_is"] > 0 and out["ic_oos"] >= 0.05,
        "placebo": out["placebo_p"] < 0.01,
        "clock": abs(out["clock"]) < 0.3,
        "momentum": out["partial_oos"] >= 0.03,
    }
    out["pass"] = all(out["checks"].values())
    return out


def main() -> int:
    rng = np.random.default_rng(SEED)
    liq = liquidity(S.Cache())
    prices = {a: friday_closes(sym, liq.index) for a, sym in ASSETS.items()}
    cells = []
    for pred in ("NL_US", "NL_GLB"):
        for L in LOOKBACKS:
            for a in ASSETS:
                r = cell(liq[pred], prices[a], L, rng)
                r.update(predictor=pred, weeks=L, asset=a)
                cells.append(r)
                print(f"{pred:6} {L:>2}w {a:3}  IC is {r['ic_is']:+.3f} oos {r['ic_oos']:+.3f}  "
                      f"p {r['placebo_p']:.3f}  clock {r['clock']:+.2f}  "
                      f"partial {r['partial_oos']:+.3f}  {'PASS' if r['pass'] else 'fail'}")
    n_pass = sum(c["pass"] for c in cells)
    spx = any(c["pass"] and c["asset"] == "SPX" for c in cells)
    verdict = "score" if n_pass >= 4 and spx else "context-only"
    last = liq.index[-1]
    summary = {"cells": cells, "n_pass": n_pass, "verdict": verdict,
               "data_through": str(last.date()),
               "latest": {k: float(liq[k].iloc[-1]) for k in liq}}
    with open(os.path.join(HERE, "results.json"), "w") as f:
        json.dump(summary, f, indent=1, default=float)
    print(f"\n{n_pass}/12 cells pass -> {verdict} (data through {last.date()})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
