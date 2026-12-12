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
        "WDTGAL": weekly(w, [800_000] * n),          # USD millions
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
    d["WDTGAL"][-1] = (d["WDTGAL"][-1][0], 900_000)        # TGA +100 bn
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


def test_main_avisa_solo_si_cambia_el_regimen(monkeypatch):
    prev = L.compute(base_data())                          # neutral
    d = base_data()
    d["SOFR"] = [(day, 3.95) for day, _ in d["SOFR"]]
    now = L.snapshot(d, [])                                  # tension
    sent = []
    monkeypatch.setattr(L, "read_snapshot", lambda path=None: prev)
    monkeypatch.setattr(L, "refresh", lambda cache=None: now)
    monkeypatch.setattr(L, "notify", sent.append)
    assert L.main() == 0 and len(sent) == 1 and "Neutral → Tensión" in sent[0]
    monkeypatch.setattr(L, "read_snapshot", lambda path=None: now)
    assert L.main() == 0 and len(sent) == 1


def test_notify_sin_credenciales_no_sale_a_la_red(monkeypatch, capsys):
    monkeypatch.delenv("MZ_TELEGRAM_TOKEN", raising=False)
    monkeypatch.delenv("MZ_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.setattr(L.urllib.request, "urlopen", lambda *a, **k: pytest.fail("red"))
    L.notify("hola")
    assert "hola" in capsys.readouterr().out


def test_main_sin_series_basicas_sale_con_1(monkeypatch):
    monkeypatch.setattr(L, "read_snapshot", lambda path=None: None)

    def roto(cache=None):
        raise L.LiquidityError("Faltan series básicas: WALCL")

    monkeypatch.setattr(L, "refresh", roto)
    assert L.main() == 1


def test_las_unidades_de_systemd_ejecutan_el_modulo_a_diario():
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    svc = open(os.path.join(root, "market-zones-liquidez.service"), encoding="utf-8").read()
    tmr = open(os.path.join(root, "market-zones-liquidez.timer"), encoding="utf-8").read()
    assert "-m macro.liquidity" in svc and "MZ_TELEGRAM_TOKEN=..." in svc
    assert "OnCalendar=*-*-* 16:15 Europe/Madrid" in tmr and "Persistent=true" in tmr


def test_history_keeps_20_years_for_the_range_selector():
    d = base_data(n=1200)                                    # ~23 years of weeks
    hist = L.compute(d)["net"]["history"]
    first, last = dt.date.fromisoformat(hist[0][0]), dt.date.fromisoformat(hist[-1][0])
    assert (last - first).days >= 20 * 365 and len(hist) < 1200


def quarterly(values, start_year=2024):
    out = []
    for i, v in enumerate(values):
        y, q = start_year + i // 4, i % 4
        out.append((f"{y:04d}-{q * 3 + 1:02d}-01", float(v)))
    return out


def with_sectors(d):
    """Z.1 levels in USD millions; every series flat at 1,000,000 except where set."""
    for sid in L.Z1_IDS:
        d[sid] = quarterly([1_000_000] * 8)
    return d


def test_liquid_assets_by_sector_add_deposits_and_money_funds():
    d = with_sectors(base_data())
    d["CDCABSHNO"] = quarterly([1_000_000] * 4 + [2_000_000] * 4)   # households' cash doubles
    h = L.compute(d)["holders"]
    fam = next(s for s in h["sectors"] if s["key"] == "hogares")
    # households: checkable+currency 2,000 bn + time&savings 1,000 bn + MMF 1,000 bn
    assert fam["deposits_bn"] == pytest.approx(3000.0) and fam["mmf_bn"] == pytest.approx(1000.0)
    assert fam["total_bn"] == pytest.approx(4000.0)
    assert fam["yoy_pct"] == pytest.approx(100 * (4000 / 3000 - 1))
    assert h["total_bn"] == pytest.approx(sum(s["total_bn"] for s in h["sectors"]))
    assert sum(s["share_pct"] for s in h["sectors"]) == pytest.approx(100.0)
    assert {s["key"] for s in h["sectors"]} == {"hogares", "empresas", "estados", "federal", "exterior"}
    assert h["as_of"] == "2025-10-01"


def test_federal_government_has_no_money_funds():
    h = L.compute(with_sectors(base_data()))["holders"]
    fed = next(s for s in h["sectors"] if s["key"] == "federal")
    assert fed["mmf_bn"] == 0.0


def test_without_z1_there_is_no_sector_block():
    assert L.compute(base_data())["holders"] is None


def test_bis_dollar_credit_outside_the_us_is_an_actor():
    d = base_data()
    d["BIS_USD"] = quarterly([14_000, 14_100, 14_200, 14_300, 14_400, 14_500, 14_600, 14_900])
    a = actor(L.compute(d), "dolares_fuera")
    assert a["chg_13w"] == pytest.approx(300.0) and a["chg_4w"] == pytest.approx(100.0)
    assert a["freq"] == "trimestral"


def test_money_funds_block_reports_total_and_changes_but_is_not_an_actor():
    d = base_data()
    d["MMF_TOTAL"] = monthly(2025, [8000 + 10 * i for i in range(14)])
    snap = L.compute(d)
    m = snap["money_funds"]
    assert m["total_bn"] == pytest.approx(8130.0)
    assert m["chg_1m_bn"] == pytest.approx(10.0) and m["chg_3m_bn"] == pytest.approx(30.0)
    assert m["yoy_pct"] == pytest.approx(100 * (8130 / 8010 - 1))
    assert "fondos" not in {a["key"] for a in snap["actors"]}


def test_collect_en_modo_web_no_toca_la_red_para_el_pboc(tmp_path, monkeypatch):
    from macro import sources as S
    pedidas = []

    def getter(url):
        pedidas.append(url)
        raise OSError("sin red")

    monkeypatch.setattr(L, "FRED_IDS", [])
    for fn in ("china_m2", "stablecoins", "snb_assets"):
        monkeypatch.setattr(S, fn, lambda cache: (_ for _ in ()).throw(OSError("fuera de alcance")))
    monkeypatch.setattr(S, "bis_gli", lambda key, cache: (_ for _ in ()).throw(OSError("x")))
    monkeypatch.setattr(S, "ofr", lambda key, cache: (_ for _ in ()).throw(OSError("x")))
    data, status = L.collect(S.Cache(str(tmp_path), getter=getter), pboc_offline=True)
    assert not any("pbc.gov.cn" in u for u in pedidas)
    assert "PBOC_ASSETS" not in data
    assert next(s for s in status if s["id"] == "PBOC_ASSETS")["ok"] is False
