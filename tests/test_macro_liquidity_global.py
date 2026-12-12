"""Bloque `global` de la foto de liquidez: rejilla de miércoles, cambios por banco y total."""
import datetime as dt
from unittest import mock

import pytest

from macro import liquidity as L
from macro import liquidity_global as G

NOW = dt.datetime(2026, 12, 12, 12, tzinfo=dt.UTC).timestamp()
LAST_WED = dt.date(2026, 12, 9)


def weekly_to(last, values, step=7):
    n = len(values)
    return [((last - dt.timedelta(days=step * (n - 1 - i))).isoformat(), float(v))
            for i, v in enumerate(values)]


def daily(start, end, value):
    days = (end - start).days + 1
    return [((start + dt.timedelta(days=i)).isoformat(), value) for i in range(days)]


def month_labels(last_year, last_month, values):
    """Etiquetas AAAA-MM-01 (como FRED) terminando en el mes dado."""
    out = []
    n = len(values)
    for i, v in enumerate(values):
        idx = last_year * 12 + (last_month - 1) - (n - 1 - i)
        out.append((f"{idx // 12:04d}-{idx % 12 + 1:02d}-01", float(v)))
    return out


def world(**over):
    """Mundo plano: Fed 7.000 mil M$, BCE 6.000 mil M€ a 1,10, BoJ 7.000.000 (100 M¥) a 150 ¥/$."""
    start = dt.date(2015, 1, 1)
    d = {
        "WALCL": weekly_to(LAST_WED, [7_000_000] * 600),
        "WDTGAL": weekly_to(LAST_WED, [800_000] * 600),
        "RRPONTSYD": weekly_to(LAST_WED, [100.0] * 600),
        "ECBASSETSW": weekly_to(dt.date(2026, 12, 4), [6_000_000] * 600),      # viernes
        "JPNASSETS": month_labels(2026, 11, [7_000_000] * 130),
        "DEXUSEU": daily(start, dt.date(2026, 12, 11), 1.10),
        "DEXJPUS": daily(start, dt.date(2026, 12, 11), 150.0),
    }
    d.update(over)
    return d


def bank(g, key):
    return next(b for b in g["banks"] if b["key"] == key)


def glob(data):
    return G.compute_global(data, NOW)


def usd_history(data, key):
    """Historial interno en USD de un banco (no se publica): {miércoles: USD}."""
    ref = dt.datetime.fromtimestamp(NOW, dt.UTC).date()
    grid = G._wednesdays(G._grid_end(data, ref), G.HISTORY_WEEKS + 52)
    spec = next(s for s in G.BANKS if s["key"] == key)
    return G._bank(spec, data, grid, ref)[1]["hist"]


# --- rejilla y arrastre -----------------------------------------------------------

def test_the_grid_ends_on_the_last_wednesday_of_the_weekly_banks():
    g = glob(world())
    assert g["as_of"] == "2026-12-09"
    assert g["unit"] == "usd_bn" and g["dead_band_pct"] == 0.25 and g["windows"] == ["13w", "26w", "52w"]
    assert dt.date.fromisoformat(g["as_of"]).weekday() == 2
    assert all(dt.date.fromisoformat(d).weekday() == 2 for d, _ in g["total"]["history"])
    assert g["total"]["as_of"] == g["as_of"] == g["total"]["history"][-1][0]
    assert all("history" not in b for b in g["banks"])


def test_friday_data_is_carried_forward_to_the_next_wednesday():
    ecb = weekly_to(dt.date(2026, 12, 4), [6_000_000] * 600)
    ecb[-1] = (ecb[-1][0], 6_100_000.0)                          # viernes 4 dic
    ecb[-2] = (ecb[-2][0], 6_050_000.0)                          # viernes 27 nov
    g = glob(world(ECBASSETSW=ecb))
    hist = usd_history(world(ECBASSETSW=ecb), "ecb")
    assert hist["2026-12-09"] == pytest.approx(6100.0 * 1.10)    # el del viernes 4
    assert hist["2026-12-02"] == pytest.approx(6050.0 * 1.10)    # el del viernes 27
    assert hist["2026-11-25"] == pytest.approx(6000.0 * 1.10)    # el del viernes 20
    assert bank(g, "ecb")["data_date"] == "2026-12-04" and bank(g, "ecb")["as_of"] == "2026-12-09"


def test_fed_is_total_assets_in_usd_billions_not_net_liquidity():
    g = glob(world())
    fed = bank(g, "fed")
    assert fed["assets_local"] == pytest.approx(7000.0) and fed["assets_usd_bn"] == pytest.approx(7000.0)
    assert fed["fx"] == 1.0 and fed["currency"] == "USD" and fed["country"] == "US"
    # la liquidez neta de EE. UU. (6.100) nunca se suma al total
    assert g["total"]["value_bn"] == pytest.approx(7000.0 + 6600.0 + 700_000.0 / 150.0)


# --- identidad y unidades -----------------------------------------------------------

def test_qty_plus_fx_equals_usd_for_every_bank_and_window():
    walcl = weekly_to(LAST_WED, [7_000_000] * 599 + [7_070_000])
    ecb = weekly_to(dt.date(2026, 12, 4), [5_800_000 + 1_000 * i for i in range(600)])
    eur = [(d, 1.0 + 0.0003 * i) for i, (d, _) in enumerate(daily(dt.date(2015, 1, 1), dt.date(2026, 12, 11), 0))]
    jpy = [(d, 100.0 + 0.01 * i) for i, (d, _) in enumerate(daily(dt.date(2015, 1, 1), dt.date(2026, 12, 11), 0))]
    boj = month_labels(2026, 11, [6_000_000 + 5_000 * i for i in range(130)])
    g = glob(world(WALCL=walcl, ECBASSETSW=ecb, DEXUSEU=eur, DEXJPUS=jpy, JPNASSETS=boj))
    for b in g["banks"]:
        if b["status"] != "ok":                          # SNB y PBoC no tienen datos en este mundo
            continue
        for w in g["windows"]:
            c = b["chg"][w]
            assert c["usd_bn"] is not None
            assert c["qty_bn"] + c["fx_bn"] == pytest.approx(c["usd_bn"], abs=1e-9)
    for w in g["windows"]:
        c = g["total"]["chg"][w]
        assert c["qty_bn"] + c["fx_bn"] == pytest.approx(c["usd_bn"], abs=1e-9)


def test_the_fx_effect_is_the_end_balance_times_the_rate_move_at_each_endpoint_date():
    eur = daily(dt.date(2015, 1, 1), dt.date(2026, 12, 11), 1.00)
    t0 = (LAST_WED - dt.timedelta(weeks=13)).isoformat()
    eur = [(d, 1.10 if d > t0 else 1.00) for d, _ in eur]       # sube justo después de t0
    ecb = weekly_to(dt.date(2026, 12, 4), [6_000_000] * 599 + [6_300_000])
    g = glob(world(DEXUSEU=eur, ECBASSETSW=ecb))
    c = bank(g, "ecb")["chg"]["13w"]
    # A0 = 6.000, A1 = 6.300 (bn€), S0 = 1,00, S1 = 1,10
    assert c["qty_bn"] == pytest.approx(300.0)
    assert c["fx_bn"] == pytest.approx(6300.0 * 0.10)
    assert c["usd_bn"] == pytest.approx(6300.0 * 1.10 - 6000.0 * 1.00)
    assert c["qty_pct"] == pytest.approx(5.0)


def test_boj_converts_hundred_million_yen_and_inverts_the_dollar_yen_rate():
    g = glob(world())
    boj = bank(g, "boj")
    assert boj["assets_local"] == pytest.approx(700_000.0)          # bn¥
    assert boj["fx"] == pytest.approx(1 / 150.0)
    assert boj["assets_usd_bn"] == pytest.approx(700_000.0 / 150.0)


# --- bancos mensuales -------------------------------------------------------------

def test_monthly_banks_snap_to_the_month_ends_actually_observed():
    boj = month_labels(2026, 11, [5_000_000 + 100_000 * i for i in range(130)])   # +100.000 por mes
    g = glob(world(JPNASSETS=boj))
    b = bank(g, "boj")
    assert b["data_date"] == "2026-11-30" and b["as_of"] == "2026-12-09" and b["age_days"] == 12
    # +100.000 (100 M¥) = +10.000 mil M¥ por mes, a 150 ¥/$ sin cambio de divisa
    for w, months in (("13w", 3), ("26w", 6), ("52w", 12)):
        c = b["chg"][w]
        assert c["qty_bn"] == pytest.approx(10_000.0 * months / 150.0)
        assert c["fx_bn"] == pytest.approx(0.0, abs=1e-9)


def test_monthly_change_is_null_when_the_start_month_end_was_not_observed():
    boj = month_labels(2026, 11, [7_000_000] * 130)
    boj = [p for p in boj if p[0] != "2026-08-01"]                  # falta agosto: no hay t0 a 3 meses
    g = glob(world(JPNASSETS=boj))
    c = bank(g, "boj")["chg"]
    # la señal de política exige fines de mes observados; la aportación de la rejilla no
    assert c["13w"]["qty_pct"] is None and c["13w"]["state"] is None and c["13w"]["policy_from"] is None
    assert c["13w"]["usd_bn"] is not None
    assert c["26w"]["qty_pct"] is not None and c["26w"]["policy_from"] == "2026-05-31"   # mayo sí existe


def test_monthly_data_is_carried_across_the_weeks_between_month_ends():
    boj = month_labels(2026, 11, [7_000_000] * 129 + [7_100_000])
    hist = usd_history(world(JPNASSETS=boj), "boj")
    assert hist["2026-11-25"] == pytest.approx(700_000.0 / 150.0)   # noviembre aún no cerrado
    assert hist["2026-12-02"] == pytest.approx(710_000.0 / 150.0)


# --- estados -----------------------------------------------------------------------

@pytest.mark.parametrize("pct, state", [(0.30, "adding"), (-0.30, "draining"),
                                        (0.25, "flat"), (-0.25, "flat"), (0.0, "flat")])
def test_dead_band_decides_adding_draining_or_flat(pct, state):
    a0 = 6_000_000
    ecb = weekly_to(dt.date(2026, 12, 4), [a0] * 599 + [a0 * (1 + pct / 100)])
    g = glob(world(ECBASSETSW=ecb))
    assert bank(g, "ecb")["chg"]["13w"]["state"] == state


def test_state_uses_the_banks_own_balance_not_the_fx():
    eur = daily(dt.date(2015, 1, 1), dt.date(2026, 12, 11), 1.0)
    eur = [(d, 1.0 if d < "2026-10-01" else 1.5) for d, _ in eur]    # el euro se dispara
    g = glob(world(DEXUSEU=eur))
    c = bank(g, "ecb")["chg"]["13w"]
    assert c["state"] == "flat" and c["qty_pct"] == pytest.approx(0.0)
    assert c["fx_bn"] > 0 and c["qty_bn"] == pytest.approx(0.0)


# --- obsolescencia y total ---------------------------------------------------------

def test_a_stale_bank_is_listed_but_leaves_the_total():
    ecb = weekly_to(dt.date(2026, 11, 13), [6_000_000] * 600)         # 29 días
    g = glob(world(ECBASSETSW=ecb))
    b = bank(g, "ecb")
    assert b["stale"] is True and b["age_days"] == 29
    assert b["assets_local"] == pytest.approx(6000.0)                   # el nivel se arrastra
    assert all(b["chg"][w]["state"] == "stale" and b["chg"][w]["usd_bn"] is None for w in g["windows"])
    assert "ecb" in g["total"]["excluded_stale"] and g["total"]["coverage"] == ["fed", "boj"]
    assert g["total"]["value_bn"] == pytest.approx(7000.0 + 700_000.0 / 150.0)


def test_staleness_thresholds_are_14_days_weekly_and_75_monthly():
    fresh = weekly_to(dt.date(2026, 11, 28), [6_000_000] * 600)         # justo 14 días
    assert bank(glob(world(ECBASSETSW=fresh)), "ecb")["stale"] is False
    old = weekly_to(dt.date(2026, 11, 27), [6_000_000] * 600)           # 15 días
    assert bank(glob(world(ECBASSETSW=old)), "ecb")["stale"] is True
    ok = month_labels(2026, 9, [7_000_000] * 130)                       # 30 sep -> 73 días
    assert bank(glob(world(JPNASSETS=ok)), "boj")["stale"] is False
    gone = month_labels(2026, 8, [7_000_000] * 130)                     # 31 ago -> 103 días
    assert bank(glob(world(JPNASSETS=gone)), "boj")["stale"] is True


def test_total_reconciles_exactly_with_the_included_banks():
    walcl = weekly_to(LAST_WED, [7_000_000 + 2_000 * i for i in range(600)])
    ecb = weekly_to(dt.date(2026, 12, 4), [5_000_000 + 1_500 * i for i in range(600)])
    g = glob(world(WALCL=walcl, ECBASSETSW=ecb))
    inc = [b for b in g["banks"] if b["status"] == "ok"]
    assert g["total"]["value_bn"] == pytest.approx(sum(b["assets_usd_bn"] for b in inc))
    for w in g["windows"]:
        for f in ("usd_bn", "qty_bn", "fx_bn"):
            assert g["total"]["chg"][w][f] == pytest.approx(sum(b["chg"][w][f] for b in inc))
    last_date, last_val = g["total"]["history"][-1]
    assert last_date == g["as_of"] and last_val == round(g["total"]["value_bn"], 1)


@pytest.mark.parametrize("window, weeks", [("13w", 13), ("26w", 26), ("52w", 52)])
def test_header_sparkline_and_bars_reconcile_by_construction(window, weeks):
    """Σ usd de los bancos == cambio del total == historial[t1] − historial[t0]."""
    walcl = weekly_to(LAST_WED, [7_000_000 + 2_000 * i for i in range(600)])
    ecb = weekly_to(dt.date(2026, 12, 4), [5_000_000 + 1_500 * i for i in range(600)])
    eur = [(d, 1.0 + 0.0003 * i) for i, (d, _) in enumerate(daily(dt.date(2015, 1, 1), dt.date(2026, 12, 11), 0))]
    boj = month_labels(2026, 11, [6_000_000 + 5_000 * i for i in range(130)])
    data = world(WALCL=walcl, ECBASSETSW=ecb, DEXUSEU=eur, JPNASSETS=boj)
    g = glob(data)
    inc = [b for b in g["banks"] if b["status"] == "ok"]
    assert len(inc) == 3
    t = g["total"]
    t1 = dt.date.fromisoformat(g["as_of"])
    t0 = (t1 - dt.timedelta(weeks=weeks)).isoformat()
    hist = dict(usd_history_total(data))
    delta = hist[g["as_of"]] - hist[t0]
    assert sum(b["chg"][window]["usd_bn"] for b in inc) == pytest.approx(t["chg"][window]["usd_bn"], abs=1e-9)
    assert t["chg"][window]["usd_bn"] == pytest.approx(delta, abs=1e-6)
    assert t["chg"][window]["pct"] == pytest.approx(delta / hist[t0] * 100)
    assert t["value_bn"] == pytest.approx(hist[g["as_of"]])
    # y el historial publicado, redondeado a 1 decimal, dice lo mismo a 0,1 de error
    pub = dict(t["history"])
    assert pub[g["as_of"]] - pub[t0] == pytest.approx(delta, abs=0.11)


def usd_history_total(data):
    keys = ("fed", "ecb", "boj")
    hs = [usd_history(data, k) for k in keys]
    return [(d, sum(h[d] for h in hs)) for d in sorted(hs[0]) if all(d in h for h in hs)]


def test_total_pct_is_relative_to_the_total_at_the_window_start():
    walcl = weekly_to(LAST_WED, [7_000_000] * 587 + [7_700_000] * 13)   # +10 % de la Fed en 13 semanas
    g = glob(world(WALCL=walcl, ECBASSETSW=[], JPNASSETS=[]))
    c = g["total"]["chg"]["13w"]
    assert g["total"]["coverage"] == ["fed"]
    assert c["usd_bn"] == pytest.approx(700.0) and c["pct"] == pytest.approx(10.0)


# --- nulos y fuentes caídas ---------------------------------------------------------

def test_a_missing_source_leaves_a_stale_null_row_and_the_rest_still_compute():
    d = world()
    del d["ECBASSETSW"]
    g = glob(d)
    b = bank(g, "ecb")
    assert b["status"] == "unavailable" and b["as_of"] is None and b["assets_usd_bn"] is None
    assert b["chg"]["13w"] == {"usd_bn": None, "qty_bn": None, "fx_bn": None, "qty_pct": None,
                                "state": None, "policy_from": None, "policy_to": None}
    assert g["total"]["coverage"] == ["fed", "boj"] and "ecb" in g["total"]["banks_missing"]
    assert g["total"]["partial"] is True and "ecb" not in g["total"]["excluded_stale"]


def test_a_bank_without_fx_is_excluded_and_keeps_its_local_level():
    d = world()
    del d["DEXUSEU"]
    b = bank(glob(d), "ecb")
    assert b["status"] == "unavailable" and b["assets_local"] == pytest.approx(6000.0)
    assert b["fx"] is None and b["assets_usd_bn"] is None and "Sin tipo de cambio" in b["note"]


def test_a_short_history_gives_null_windows_not_invented_numbers():
    walcl = weekly_to(LAST_WED, [7_000_000] * 20)                      # sólo 20 semanas
    g = glob(world(WALCL=walcl, ECBASSETSW=[], JPNASSETS=[]))
    fed = bank(g, "fed")["chg"]
    assert fed["13w"]["usd_bn"] == pytest.approx(0.0)
    assert fed["26w"]["usd_bn"] is None and fed["52w"]["usd_bn"] is None
    assert g["total"]["chg"]["52w"]["usd_bn"] is None and g["total"]["chg"]["13w"]["usd_bn"] == pytest.approx(0.0)


def test_non_finite_and_missing_points_are_ignored():
    ecb = weekly_to(dt.date(2026, 12, 4), [6_000_000] * 600)
    ecb[-1] = (ecb[-1][0], float("nan"))
    g = glob(world(ECBASSETSW=ecb))
    assert bank(g, "ecb")["data_date"] == "2026-11-27"


def test_nothing_at_all_gives_no_block():
    assert G.compute_global({}, NOW) is None


def test_published_history_is_three_years_weekly_with_one_decimal_and_no_bank_history():
    g = glob(world())
    hist = g["total"]["history"]
    assert len(hist) == 156 and hist[-1][0] == "2026-12-09" and hist[0][0] == "2023-12-20"
    assert all(len(p) == 2 and p[1] == round(p[1], 1) for p in hist)
    assert all("history" not in b for b in g["banks"])


def test_a_bank_row_has_the_agreed_contract():
    g = glob(world())
    for b in g["banks"]:
        assert b["status"] in ("ok", "stale", "unavailable")
        assert set(b["chg"]) == set(g["windows"])
        assert all(set(c) == {"usd_bn", "qty_bn", "fx_bn", "qty_pct", "state", "policy_from", "policy_to"}
                   for c in b["chg"].values())


def test_policy_window_of_a_weekly_bank_is_the_grid_and_of_a_monthly_bank_the_real_month_ends():
    g = glob(world())
    assert bank(g, "ecb")["chg"]["13w"]["policy_from"] == "2026-09-09"
    assert bank(g, "ecb")["chg"]["13w"]["policy_to"] == "2026-12-09"
    c = bank(g, "boj")["chg"]
    assert (c["13w"]["policy_from"], c["13w"]["policy_to"]) == ("2026-08-31", "2026-11-30")
    assert (c["52w"]["policy_from"], c["52w"]["policy_to"]) == ("2025-11-30", "2026-11-30")
    assert bank(g, "boj")["data_date"] == "2026-11-30"


def test_the_grid_contribution_of_a_monthly_bank_uses_wednesdays_not_month_ends():
    boj = month_labels(2026, 11, [5_000_000 + 100_000 * i for i in range(130)])   # +100.000 por mes
    c = bank(glob(world(JPNASSETS=boj)), "boj")["chg"]["13w"]
    # en la rejilla: 2026-09-09 (nivel de agosto) -> 2026-12-09 (nivel de noviembre)
    assert c["qty_bn"] == pytest.approx(30_000.0 / 150.0)
    assert c["policy_from"] == "2026-08-31" and c["qty_pct"] > 0


def test_partial_total_lists_every_bank_that_is_not_in_it():
    g = glob(world())                                     # SNB y PBoC sin datos
    t = g["total"]
    assert t["partial"] is True and t["banks_missing"] == ["snb", "pboc"]
    assert bank(g, "snb")["status"] == "unavailable"
    full = world(SNB_ASSETS=snb_series(2026, 10, [900_000.0] * 130), PBOC_ASSETS=snb_series(2026, 10, [480_000.0] * 130),
                 DEXSZUS=daily(dt.date(2015, 1, 1), dt.date(2026, 12, 11), 0.8),
                 DEXCHUS=daily(dt.date(2015, 1, 1), dt.date(2026, 12, 11), 7.0))
    t = glob(full)["total"]
    assert t["partial"] is False and t["banks_missing"] == [] and t["excluded_stale"] == []


def test_a_stale_bank_makes_the_total_partial_and_is_listed_as_stale():
    g = glob(world(ECBASSETSW=weekly_to(dt.date(2026, 11, 13), [6_000_000] * 600)))
    assert bank(g, "ecb")["status"] == "stale" and bank(g, "ecb")["stale"] is True
    assert "ecb" in g["total"]["banks_missing"] and g["total"]["excluded_stale"] == ["ecb"]


# --- integración con compute() ------------------------------------------------------

def test_compute_adds_global_and_leaves_the_existing_keys_untouched():
    d = world(TOTBKCR=weekly_to(LAST_WED, [20_000.0] * 600))
    with mock.patch.object(L.G, "compute_global", return_value=None):
        before = L.compute(d, NOW)
    after = L.compute(d, NOW)
    assert before["global"] is None and after["global"]["banks"]
    for key in ("actors", "net", "regime", "tension", "china", "holders", "money_funds", "offshore",
                "as_of", "scored", "disclaimer"):
        assert after[key] == before[key]


def test_a_crash_inside_global_does_not_break_the_snapshot():
    with mock.patch.object(L.G, "compute_global", side_effect=RuntimeError("boom")):
        snap = L.compute(world(), NOW)
    assert snap["global"] is None and snap["regime"]["key"]


def test_snapshot_is_json_serialisable_and_small():
    import json
    snap = L.compute(world(), NOW)
    text = json.dumps(snap["global"])
    assert len(text) < 400_000


# --- SNB ----------------------------------------------------------------------------

def snb_series(last_year, last_month, values):
    out = []
    n = len(values)
    for i, v in enumerate(values):
        idx = last_year * 12 + (last_month - 1) - (n - 1 - i)
        out.append((G._month_end(f"{idx // 12:04d}-{idx % 12 + 1:02d}-01"), float(v)))
    return out


def test_snb_is_monthly_chf_millions_with_the_franc_rate_inverted():
    snb = snb_series(2026, 10, [900_000 + 1_000 * i for i in range(130)])
    d = world(SNB_ASSETS=snb, DEXSZUS=daily(dt.date(2015, 1, 1), dt.date(2026, 12, 11), 0.80))
    b = bank(glob(d), "snb")
    assert b["country"] == "CH" and b["currency"] == "CHF" and b["freq"] == "monthly"
    assert b["data_date"] == "2026-10-31" and b["age_days"] == 42 and b["stale"] is False
    assert b["assets_local"] == pytest.approx(1_029.0)                  # bn CHF
    assert b["fx"] == pytest.approx(1 / 0.80) and b["assets_usd_bn"] == pytest.approx(1_029.0 / 0.80)
    # rejilla: 2026-09-09 (nivel de agosto) -> 2026-12-09 (nivel de octubre) = +2.000 M CHF
    assert b["chg"]["13w"]["qty_bn"] == pytest.approx(2.0 / 0.80)
    assert b["chg"]["13w"]["policy_from"] == "2026-07-31" and b["chg"]["13w"]["policy_to"] == "2026-10-31"


def test_snb_without_its_source_does_not_break_the_others():
    g = glob(world())
    b = bank(g, "snb")
    assert b["status"] == "unavailable" and b["assets_usd_bn"] is None
    assert "snb" in g["total"]["banks_missing"] and g["total"]["coverage"] == ["fed", "ecb", "boj"]


# --- PBoC ---------------------------------------------------------------------------

def test_pboc_is_low_confidence_monthly_with_yuan_inverted_and_hundred_million_units():
    pboc = snb_series(2026, 10, [480_000 + 1_000 * i for i in range(130)])   # 100 M CNY
    d = world(PBOC_ASSETS=pboc, DEXCHUS=daily(dt.date(2015, 1, 1), dt.date(2026, 12, 11), 7.0))
    b = bank(glob(d), "pboc")
    assert b["country"] == "CN" and b["currency"] == "CNY" and b["confidence"] == "low"
    assert b["freq"] == "monthly" and b["data_date"] == "2026-10-31" and b["stale"] is False
    assert b["assets_local"] == pytest.approx((480_000 + 129_000) * 0.1)      # bn CNY
    assert b["assets_usd_bn"] == pytest.approx(b["assets_local"] / 7.0)
    assert "retraso" in b["note"]


def test_banks_come_in_the_agreed_order():
    assert [b["key"] for b in G.BANKS] == ["fed", "ecb", "boj", "snb", "pboc"]
    assert [b["country"] for b in G.BANKS] == ["US", "EA", "JP", "CH", "CN"]


def test_a_stale_pboc_table_leaves_the_total_but_stays_listed():
    pboc = snb_series(2026, 8, [480_000] * 130)                                # 31 ago: 103 días
    d = world(PBOC_ASSETS=pboc, DEXCHUS=daily(dt.date(2015, 1, 1), dt.date(2026, 12, 11), 7.0))
    g = glob(d)
    assert bank(g, "pboc")["stale"] is True and "pboc" in g["total"]["excluded_stale"]
    assert bank(g, "pboc")["assets_usd_bn"] == pytest.approx(48_000.0 / 7.0)
