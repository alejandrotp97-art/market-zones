import json

import pytest

from macro import sources as S


def em_payload(rows):
    return json.dumps({"result": {"count": len(rows), "data": rows}, "success": True})


def test_eastmoney_m2_parses_month_and_value_sorted():
    text = em_payload([
        {"REPORT_DATE": "2026-10-01 00:00:00", "BASIC_CURRENCY": 3590550.61},
        {"REPORT_DATE": "2026-09-01 00:00:00", "BASIC_CURRENCY": 3550000.0},
    ])
    assert S.parse_eastmoney_m2(text) == [("2026-09-01", 3550000.0), ("2026-10-01", 3590550.61)]


@pytest.mark.parametrize("text", ["<html>blocked</html>",
                                  json.dumps({"result": None, "success": False}),
                                  em_payload([])])
def test_eastmoney_m2_rejects_error_pages(text):
    with pytest.raises(S.SourceError):
        S.parse_eastmoney_m2(text)


def test_eastmoney_m2_skips_rows_without_value():
    text = em_payload([{"REPORT_DATE": "2026-10-01 00:00:00", "BASIC_CURRENCY": None},
                       {"REPORT_DATE": "2026-09-01 00:00:00", "BASIC_CURRENCY": 1.0}])
    assert S.parse_eastmoney_m2(text) == [("2026-09-01", 1.0)]


def test_stablecoins_parses_unix_day_to_usd_billions():
    text = json.dumps([{"date": "1796515200", "totalCirculatingUSD": {"peggedUSD": 278.1e9}},
                       {"date": 1796428800, "totalCirculatingUSD": {"peggedUSD": 277.0e9}}])
    out = S.parse_stablecoins(text)
    assert out == [("2026-12-05", 277.0), ("2026-12-06", 278.1)]


@pytest.mark.parametrize("text", ["{}", "[]", "not json"])
def test_stablecoins_rejects_bad_payload(text):
    with pytest.raises(S.SourceError):
        S.parse_stablecoins(text)


def test_china_m2_and_stablecoins_go_through_the_cache(tmp_path):
    seen = []

    def getter(url):
        seen.append(url)
        if "eastmoney" in url:
            return em_payload([{"REPORT_DATE": "2026-10-01 00:00:00", "BASIC_CURRENCY": 5.0}])
        return json.dumps([{"date": 1796515200, "totalCirculatingUSD": {"peggedUSD": 1e9}}])

    cache = S.Cache(str(tmp_path), getter=getter)
    m2, got = S.china_m2(cache)
    st, _ = S.stablecoins(cache)
    assert m2 == [("2026-10-01", 5.0)] and st == [("2026-12-06", 1.0)]
    assert got.stale is False and len(seen) == 2
    S.china_m2(cache)                       # second call is served from disk
    assert len(seen) == 2


def test_bis_csv_parses_quarters_to_quarter_start_in_billions():
    text = "FREQ,UNIT_MULT,TIME_PERIOD,OBS_VALUE\nQ,6,2026-Q1,15000000\nQ,6,2026-Q2,15132723.957\n"
    assert S.parse_bis_csv(text) == [("2026-01-01", 15000.0), ("2026-04-01", 15132.723957)]


@pytest.mark.parametrize("text", ["<html>nope</html>", "FREQ,TIME_PERIOD\nQ,2026-Q1\n", ""])
def test_bis_csv_rejects_bad_payload(text):
    with pytest.raises(S.SourceError):
        S.parse_bis_csv(text)


def test_ofr_series_parses_dollars_to_billions():
    text = json.dumps([["2026-09-30", 8.4e12], ["2026-10-31", 8473378242355.38]])
    assert S.parse_ofr(text) == [("2026-09-30", 8400.0), ("2026-10-31", 8473.37824235538)]


@pytest.mark.parametrize("text", ["{}", "[]", "nope", json.dumps({"error": "x"})])
def test_ofr_rejects_bad_payload(text):
    with pytest.raises(S.SourceError):
        S.parse_ofr(text)


SNB_CSV = ('﻿"CubeId";"snbbipo"\n"PublishingDate";"2026-11-30 09:00"\n\n"Date";"D0";"Value"\n'
           '"2026-10";"T0";"923212.43364031"\n"2026-09";"T0";"945829.0389919"\n'
           '"2026-09";"T1";"1.0"\n"2026-08";"T0";""\n"2026-02";"T0";"862431.6"\n')


def test_snb_total_assets_are_month_ends_in_chf_millions_sorted():
    assert S.parse_snb_csv(SNB_CSV) == [("2026-02-28", 862431.6), ("2026-09-30", 945829.0389919),
                                        ("2026-10-31", 923212.43364031)]


@pytest.mark.parametrize("text", ['{"code":"404","message":"Table snbbipo not found"}',
                                  '"CubeId";"x"\n\n"Date";"D0";"Value"\n',
                                  '"Date";"D1";"Value"\n"2026-10";"T0";"1"\n', "<html>blocked</html>"])
def test_snb_rejects_error_pages_and_changed_layouts(text):
    with pytest.raises(S.SourceError):
        S.parse_snb_csv(text)


def test_snb_goes_through_the_cache_and_asks_only_for_the_total(tmp_path):
    seen = []

    def getter(url):
        seen.append(url)
        return SNB_CSV

    series, got = S.snb_assets(S.Cache(str(tmp_path), getter=getter))
    assert series[-1] == ("2026-10-31", 923212.43364031) and got.stale is False
    assert "snbbipo" in seen[0] and "dimSel=D0(T0)" in seen[0]
