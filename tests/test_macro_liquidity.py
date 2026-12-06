import datetime as dt

import pytest

from macro import liquidity as L


def weekly(start, values, step=7):
    d0 = dt.date.fromisoformat(start)
    return [((d0 + dt.timedelta(days=step * i)).isoformat(), float(v)) for i, v in enumerate(values)]


def monthly(start_year, values):
    out, y, m = [], start_year, 1
    for v in values:
        out.append((f"{y:04d}-{m:02d}-01", float(v)))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def base_data(n=80):
    """Flat world: every actor unchanged, no funding stress."""
    w = "2025-01-01"                      # a Wednesday
    daily = [((dt.date(2025, 1, 1) + dt.timedelta(days=i)).isoformat(), 1.0) for i in range(n * 7)]
    return {
        "WALCL": weekly(w, [7_000_000] * n),          # USD millions
        "WTREGEN": weekly(w, [800_000] * n),          # USD millions
        "RRPONTSYD": weekly(w, [100.0] * n),          # USD billions
        "TOTBKCR": weekly(w, [20_000.0] * n),         # USD billions
        "WRESBAL": weekly(w, [3_000_000] * n),
        "ECBASSETSW": weekly(w, [6_000_000] * n),     # EUR millions
        "JPNASSETS": monthly(2024, [7_000_000] * 30), # 100 million yen
        "DEXUSEU": [(d, 1.1) for d, _ in daily],
        "DEXJPUS": [(d, 150.0) for d, _ in daily],
        "DEXCHUS": [(d, 7.0) for d, _ in daily],
        "DTWEXBGS": [(d, 120.0) for d, _ in daily],
        "SOFR": [(d, 3.90) for d, _ in daily],
        "IORB": [(d, 3.90) for d, _ in daily],
        "CN_M2": monthly(2024, [3_000_000] * 30),     # 100 million yuan
        "CRDQCNAPABIS": [("2023-01-01", 100.0), ("2023-04-01", 100.0), ("2023-07-01", 100.0),
                         ("2023-10-01", 100.0), ("2024-01-01", 100.0), ("2024-04-01", 100.0),
                         ("2024-07-01", 100.0), ("2024-10-01", 100.0), ("2025-01-01", 100.0)],
        "STABLECOINS": [(d, 200.0) for d, _ in daily],
    }


def actor(snap, key):
    return next(a for a in snap["actors"] if a["key"] == key)


def test_net_liquidity_is_fed_minus_tga_minus_rrp_in_usd_billions():
    snap = L.compute(base_data())
    # 7,000,000 M - 800,000 M - 100 bn*1e3 = 6,100,000 M = 6,100 bn
    assert snap["net"]["value_bn"] == pytest.approx(6100.0)


def test_treasury_filling_its_account_drains_and_fed_buying_injects():
    d = base_data()
    d["WTREGEN"][-1] = (d["WTREGEN"][-1][0], 900_000)        # TGA +100 bn
    d["WALCL"][-1] = (d["WALCL"][-1][0], 7_040_000)          # Fed +40 bn
    d["RRPONTSYD"][-1] = (d["RRPONTSYD"][-1][0], 70.0)       # RRP -30 bn -> injects
    snap = L.compute(d)
    assert actor(snap, "tesoro")["chg_4w"] == pytest.approx(-100.0)
    assert actor(snap, "fed")["chg_4w"] == pytest.approx(40.0)
    assert actor(snap, "rrp")["chg_4w"] == pytest.approx(30.0)
    assert snap["net"]["chg_4w_bn"] == pytest.approx(40.0 - 100.0 + 30.0)


def test_foreign_central_banks_are_converted_at_todays_rate_not_moved_by_fx():
    d = base_data()
    d["ECBASSETSW"][-1] = (d["ECBASSETSW"][-1][0], 6_100_000)  # +100,000 M EUR
    d["DEXUSEU"] = [(day, 1.0 if i < len(d["DEXUSEU"]) - 1 else 1.2)
                    for i, (day, _) in enumerate(d["DEXUSEU"])]
    assert actor(L.compute(d), "bce")["chg_4w"] == pytest.approx(100_000 * 1.2 / 1e3)


def test_monthly_unadjusted_series_use_the_pace_of_the_last_year():
    d = base_data()
    vals = [3_000_000 + 10_000 * i for i in range(30)]       # +10,000 per month, steady
    d["CN_M2"] = monthly(2024, vals)
    a = actor(L.compute(d), "china")
    per_month_usd_bn = 10_000 * 1e8 / 7.0 / 1e9
    assert a["chg_4w"] == pytest.approx(per_month_usd_bn)
    assert a["chg_13w"] == pytest.approx(3 * per_month_usd_bn)


def test_stronger_dollar_drains_and_is_reported_in_percent():
    d = base_data()
    d["DTWEXBGS"][-1] = (d["DTWEXBGS"][-1][0], 126.0)        # +5 %
    a = actor(L.compute(d), "dolar")
    assert a["unit"] == "%" and a["chg_4w"] == pytest.approx(-5.0)


def test_tension_when_sofr_trades_above_the_reserve_rate():
    d = base_data()
    d["SOFR"] = [(day, 3.95) for day, _ in d["SOFR"]]
    snap = L.compute(d)
    assert snap["regime"]["key"] == "tension"
    assert snap["tension"]["spread_bp"] == pytest.approx(5.0)


def test_regime_from_where_the_13_week_change_ranks_in_history():
    d = base_data()
    n = len(d["WALCL"])
    d["WALCL"] = [(day, 7_000_000 + (0 if i < n - 13 else 500_000)) for i, (day, _) in enumerate(d["WALCL"])]
    assert L.compute(d)["regime"]["key"] == "expansion"
    d["WALCL"] = [(day, 7_000_000 - (0 if i < n - 13 else 500_000)) for i, (day, _) in enumerate(d["WALCL"])]
    assert L.compute(d)["regime"]["key"] == "contraction"
    assert L.compute(base_data())["regime"]["key"] == "neutral"


def test_china_credit_impulse_is_labelled_unvalidated():
    d = base_data()
    d["CRDQCNAPABIS"] = [(day, 100.0 * 1.02 ** i) for i, (day, _) in enumerate(d["CRDQCNAPABIS"])]
    snap = L.compute(d)
    assert snap["china"]["impulse"] == pytest.approx(0.0, abs=1e-9)   # steady growth: no acceleration
    assert snap["china"]["validated"] is False


def test_snapshot_never_claims_to_score():
    snap = L.compute(base_data())
    assert snap["scored"] is False and "no entra en la puntuación" in snap["disclaimer"]


def test_missing_actor_series_is_skipped_not_fatal():
    d = base_data()
    del d["STABLECOINS"], d["CN_M2"]
    keys = {a["key"] for a in L.compute(d)["actors"]}
    assert "stablecoins" not in keys and "china" not in keys and "fed" in keys


def test_missing_core_series_raises():
    d = base_data()
    del d["WALCL"]
    with pytest.raises(L.LiquidityError):
        L.compute(d)


def test_regime_change_message_is_plain_text():
    prev = {"regime": {"key": "neutral", "label": "Neutral"}}
    now = L.compute(base_data())
    now["regime"] = {"key": "tension", "label": "Tensión", "reason": "SOFR por encima"}
    msg = L.alert_text(prev, now)
    assert msg and "Neutral → Tensión" in msg and "*" not in msg
    assert L.alert_text(now, now) is None
    assert L.alert_text(None, now) is None


def test_a_single_month_end_spike_is_not_tension():
    d = base_data()
    d["SOFR"][-1] = (d["SOFR"][-1][0], 4.10)                 # one day +20 bp
    assert L.compute(d)["regime"]["key"] != "tension"
