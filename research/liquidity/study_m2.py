"""F0b gate: does M2 (US and global ex-China) predict SPX / NDX / BTC returns?

Criteria live in research/liquidity/gate_m2.md, committed before the first run
(d3b9f13). This script only applies them.

Run:  .venv/bin/python research/liquidity/study_m2.py
Writes research/liquidity/results_m2.json.
"""
from __future__ import annotations

import csv
import io
import json
import os
import sys
import urllib.request

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import study as base  # noqa: E402  (shares ic / partial_ic / fred / ROOT on sys.path)

from macro import sources as S  # noqa: E402
from zones import fetch_daily  # noqa: E402

ECB_URL = ("https://data-api.ecb.europa.eu/service/data/BSI/"
           "M.U2.Y.V.M20.X.1.U2.2300.Z01.E?format=csvdata")
BOJ_URL = ("https://www.stat-search.boj.or.jp/api/v1/getDataCode?format=json&lang=en"
           "&db=MD02&code=MAM1NAM2M2MO&startDate=200001")
BOE_URL = ("https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp"
           "?csv.x=yes&Datefrom=01/Jan/2000&Dateto=now&SeriesCodes=LPMVWYW&CSVF=TN&UsingCodes=Y")
PUBLIC_LAG = pd.Timedelta(days=35)
HOLD = pd.Timedelta(days=91)
LEADS = {"lead0": pd.Timedelta(0), "lead91": pd.Timedelta(days=91)}
ASSETS = base.ASSETS
START, IS_END = "2009-01-01", "2019-12-31"
N_PLACEBO, MIN_SHIFT, SEED = 1000, 12, 11


def _get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8")


def month_end(idx) -> pd.DatetimeIndex:
    return pd.DatetimeIndex(idx).to_period("M").to_timestamp() + pd.offsets.MonthEnd(0)


def ecb_m2() -> pd.Series:
    rows = list(csv.DictReader(io.StringIO(_get(ECB_URL))))
    return pd.Series([float(r["OBS_VALUE"]) for r in rows],
                     index=month_end([r["TIME_PERIOD"] for r in rows]))       # EUR millions


def boj_m2() -> pd.Series:
    v = json.loads(_get(BOJ_URL))["RESULTSET"][0]["VALUES"]
    idx = month_end([f"{d[:4]}-{d[4:6]}" for d in map(str, v["SURVEY_DATES"])])
    return pd.Series([float(x) if x is not None else np.nan for x in v["VALUES"]], index=idx)


def boe_m2() -> pd.Series:
    rows = list(csv.reader(io.StringIO(_get(BOE_URL))))[1:]
    return pd.Series([float(r[1]) for r in rows if r and r[1]],
                     index=month_end(pd.to_datetime([r[0] for r in rows if r and r[1]],
                                                    format="%d %b %Y")))     # GBP millions


def monthly(s: pd.Series) -> pd.Series:
    """Daily/weekly FRED series -> month-end value of each month."""
    return s.resample("ME").last()


def m2(cache: S.Cache) -> pd.DataFrame:
    us = base.fred("M2SL", cache)
    us.index = month_end(us.index)                                   # USD billions
    eur, jpy, gbp = (monthly(base.fred(k, cache)) for k in ("DEXUSEU", "DEXJPUS", "DEXUSUK"))
    ez = ecb_m2() * eur / 1e3
    jp = boj_m2() * 1e8 / jpy / 1e9
    uk = boe_m2() * gbp / 1e3
    df = pd.DataFrame({"M2_US": us, "EZ": ez, "JP": jp, "UK": uk}).loc["2003":]
    df["M2_GLB"] = df[["M2_US", "EZ", "JP", "UK"]].sum(axis=1, min_count=4)
    return df


def closes(symbol: str) -> pd.Series:
    d = fetch_daily(symbol, years=25)
    return pd.Series(d["close"].to_numpy(float),
                     index=pd.DatetimeIndex(d["date"]).tz_localize(None).normalize())


def at_or_after(c: pd.Series, when: pd.DatetimeIndex) -> np.ndarray:
    pos = c.index.searchsorted(when, side="left")
    out = np.full(len(when), np.nan)
    ok = pos < len(c)
    out[ok] = c.to_numpy()[pos[ok]]
    return out


def frame(level: pd.Series, c: pd.Series, lead: pd.Timedelta) -> pd.DataFrame:
    sig = np.log(level).diff(3).dropna()
    public = sig.index + PUBLIC_LAG
    entry_t = public + lead
    entry = at_or_after(c, entry_t)
    exit_ = at_or_after(c, entry_t + HOLD)
    past = at_or_after(c, entry_t - HOLD)
    exit_[(entry_t + HOLD) > c.index[-1]] = np.nan                    # unfinished window
    # before the asset existed, at_or_after would return its FIRST close: not an entry
    entry[entry_t < c.index[0]] = np.nan
    past[(entry_t - HOLD) < c.index[0]] = np.nan
    df = pd.DataFrame({"x": sig.to_numpy(), "y": np.log(exit_ / entry),
                       "z": np.log(entry / past)}, index=entry_t)
    return df.loc[START:].dropna(subset=["x", "y"])


def cell(df: pd.DataFrame, rng) -> dict:
    is_, oos = df.loc[:IS_END], df.loc[IS_END:].iloc[1:]
    x, y = df["x"].to_numpy(), df["y"].to_numpy()
    out = {
        "n_is": len(is_), "n_oos": len(oos),
        "ic_is": base.ic(is_["x"].to_numpy(), is_["y"].to_numpy()),
        "ic_oos": base.ic(oos["x"].to_numpy(), oos["y"].to_numpy()),
        "ic_full": base.ic(x, y),
        "clock": float(np.corrcoef(x, np.arange(len(x)))[0, 1]),
        "partial_oos": base.partial_ic(oos["x"].to_numpy(), oos["y"].to_numpy(),
                                       oos["z"].to_numpy()),
    }
    base.MIN_SHIFT, base.N_PLACEBO = MIN_SHIFT, N_PLACEBO
    out["placebo_p"] = base.placebo_p(x, y, out["ic_full"], rng)
    out["checks"] = {"ic": out["ic_is"] > 0 and out["ic_oos"] >= 0.05,
                     "placebo": out["placebo_p"] < 0.01,
                     "clock": abs(out["clock"]) < 0.3,
                     "momentum": out["partial_oos"] >= 0.03}
    out["pass"] = all(out["checks"].values())
    return out


def main() -> int:
    rng = np.random.default_rng(SEED)
    df = m2(S.Cache())
    px = {a: closes(sym) for a, sym in ASSETS.items()}
    cells = []
    for pred in ("M2_US", "M2_GLB"):
        level = df[pred].dropna()
        for lead_name, lead in LEADS.items():
            for a in ASSETS:
                r = cell(frame(level, px[a], lead), rng)
                r.update(predictor=pred, lead=lead_name, asset=a)
                cells.append(r)
                print(f"{pred:6} {lead_name:6} {a:3}  n {r['n_is']:>3}/{r['n_oos']:>2}  "
                      f"IC is {r['ic_is']:+.3f} oos {r['ic_oos']:+.3f}  p {r['placebo_p']:.3f}  "
                      f"clock {r['clock']:+.2f}  partial {r['partial_oos']:+.3f}  "
                      f"{'PASS' if r['pass'] else 'fail'}")
    n_pass = sum(c["pass"] for c in cells)
    spx = any(c["pass"] and c["asset"] == "SPX" for c in cells)
    verdict = "score" if n_pass >= 4 and spx else "context-only"
    last = {k: str(df[k].dropna().index[-1].date()) for k in ("M2_US", "EZ", "JP", "UK")}
    with open(os.path.join(HERE, "results_m2.json"), "w") as f:
        json.dump({"cells": cells, "n_pass": n_pass, "verdict": verdict,
                   "last_month": last,
                   "latest_usd_bn": {k: float(df[k].dropna().iloc[-1]) for k in df}},
                  f, indent=1, default=float)
    print(f"\n{n_pass}/12 cells pass -> {verdict}; last months {last}")
    print("latest USD bn:", {k: round(float(df[k].dropna().iloc[-1])) for k in df})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
