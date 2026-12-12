"""F0c gate: global M2 with China (current and constant FX) and China's credit impulse.

Criteria live in research/liquidity/gate_china.md, committed before the first
run (a5bf795). This script only applies them.

Run:  .venv/bin/python research/liquidity/study_china.py
Writes research/liquidity/results_china.json.
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import study_m2 as m2mod  # noqa: E402
from study_m2 import _get, at_or_after, base, cell, closes, month_end, monthly  # noqa: E402

from macro import sources as S  # noqa: E402

EM_URL = ("https://datacenter-web.eastmoney.com/api/data/v1/get?reportName="
          "RPT_ECONOMY_CURRENCY_SUPPLY&columns=REPORT_DATE,BASIC_CURRENCY&pageSize=500"
          "&sortColumns=REPORT_DATE&sortTypes=-1")
NBS_URL = "https://api.db.nomics.world/v22/series/NBS/M_A0D01/A0D0101?observations=1"
M2_LAG = pd.Timedelta(days=35)
BIS_LAG = pd.Timedelta(days=250)
HOLD = m2mod.HOLD
FX_BASE = "2009-01-31"
SEED = 13


def china_m2() -> pd.Series:
    rows = json.loads(_get(EM_URL))["result"]["data"]
    s = pd.Series([float(r["BASIC_CURRENCY"]) for r in rows],
                  index=month_end([r["REPORT_DATE"][:7] for r in rows])).sort_index()
    nbs = json.loads(_get(NBS_URL))["series"]["docs"][0]
    off = pd.Series(nbs["value"], index=month_end(nbs["period"]), dtype=float).dropna()
    both = pd.concat([s, off], axis=1, join="inner").dropna()
    gap = (both.iloc[:, 0] / both.iloc[:, 1] - 1).abs().max()
    if len(both) < 6 or gap > 1e-3:
        raise SystemExit(f"Eastmoney vs NBS mismatch: {len(both)} months, max gap {gap:.4%}")
    print(f"China M2 cross-check vs NBS: {len(both)} months, max gap {gap:.5%}")
    return s                                                          # 100 million yuan


def levels(cache: S.Cache) -> pd.DataFrame:
    df = m2mod.m2(cache)
    fx = {k: monthly(base.fred(k, cache)) for k in ("DEXUSEU", "DEXJPUS", "DEXUSUK", "DEXCHUS")}
    cn_lc = china_m2()
    df["CN"] = cn_lc * 1e8 / fx["DEXCHUS"] / 1e9                       # USD billions
    df = df.loc["2008":]
    df["GLB_CN"] = df[["M2_US", "EZ", "JP", "UK", "CN"]].sum(axis=1, min_count=5)
    f0 = {k: v.loc[FX_BASE] for k, v in fx.items()}
    # back to local currency, then to USD at the frozen 2009-01 rates
    ez = df["EZ"] / fx["DEXUSEU"] * f0["DEXUSEU"]
    jp = df["JP"] * fx["DEXJPUS"] / f0["DEXJPUS"]
    uk = df["UK"] / fx["DEXUSUK"] * f0["DEXUSUK"]
    cn = df["CN"] * fx["DEXCHUS"] / f0["DEXCHUS"]
    df["GLB_CN_CFX"] = pd.concat([df["M2_US"], ez, jp, uk, cn], axis=1).sum(axis=1, min_count=5)
    return df


def impulse(cache: S.Cache) -> pd.Series:
    c = base.fred("CRDQCNAPABIS", cache)
    q_end = pd.DatetimeIndex(c.index).to_period("Q").to_timestamp(how="end").normalize()
    g = np.log(pd.Series(c.to_numpy(), index=q_end)).diff(4)
    return (g - g.shift(4)).dropna()


def frame(sig: pd.Series, lag: pd.Timedelta, c: pd.Series, months: pd.DatetimeIndex) -> pd.DataFrame:
    """sig indexed by period end; observed at period end + lag; sampled monthly."""
    public = sig.copy()
    public.index = public.index + lag
    entry_t = months + M2_LAG                                         # monthly decision grid
    x = public.reindex(public.index.union(entry_t)).ffill().reindex(entry_t).to_numpy()
    entry = at_or_after(c, entry_t)
    exit_ = at_or_after(c, entry_t + HOLD)
    past = at_or_after(c, entry_t - HOLD)
    exit_[(entry_t + HOLD) > c.index[-1]] = np.nan
    entry[entry_t < c.index[0]] = np.nan
    past[(entry_t - HOLD) < c.index[0]] = np.nan
    df = pd.DataFrame({"x": x, "y": np.log(exit_ / entry), "z": np.log(entry / past)},
                      index=entry_t)
    return df.loc[m2mod.START:].dropna(subset=["x", "y"])


def main() -> int:
    rng = np.random.default_rng(SEED)
    cache = S.Cache()
    lv = levels(cache)
    months = lv["GLB_CN"].dropna().index
    sigs = {
        "GLB_CN": (np.log(lv["GLB_CN"].dropna()).diff(12).dropna(), M2_LAG),
        "GLB_CN_CFX": (np.log(lv["GLB_CN_CFX"].dropna()).diff(12).dropna(), M2_LAG),
        "CN_IMPULSE": (impulse(cache), BIS_LAG),
    }
    px = {a: closes(sym) for a, sym in m2mod.ASSETS.items()}
    cells = []
    for pred, (sig, lag) in sigs.items():
        for a in m2mod.ASSETS:
            r = cell(frame(sig, lag, px[a], months), rng)
            r.update(predictor=pred, asset=a)
            cells.append(r)
            print(f"{pred:10} {a:3}  n {r['n_is']:>3}/{r['n_oos']:>2}  IC is {r['ic_is']:+.3f} "
                  f"oos {r['ic_oos']:+.3f}  p {r['placebo_p']:.3f}  clock {r['clock']:+.2f}  "
                  f"partial {r['partial_oos']:+.3f}  {'PASS' if r['pass'] else 'fail'}")
    n_pass = sum(c["pass"] for c in cells)
    spx = any(c["pass"] and c["asset"] == "SPX" for c in cells)
    verdict = "score" if n_pass >= 3 and spx else "context-only"
    latest = {k: round(float(lv[k].dropna().iloc[-1])) for k in ("M2_US", "EZ", "JP", "UK", "CN", "GLB_CN")}
    with open(os.path.join(HERE, "results_china.json"), "w") as f:
        json.dump({"cells": cells, "n_pass": n_pass, "verdict": verdict,
                   "latest_usd_bn": latest,
                   "last_month": str(lv["CN"].dropna().index[-1].date()),
                   "impulse_last": [str(sigs["CN_IMPULSE"][0].index[-1].date()),
                                    float(sigs["CN_IMPULSE"][0].iloc[-1])]},
                  f, indent=1, default=float)
    print(f"\n{n_pass}/9 cells pass -> {verdict}")
    print("latest USD bn:", latest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
