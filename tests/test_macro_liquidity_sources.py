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


# --- PBoC: balance de la autoridad monetaria ------------------------------------------

PBOC_INDEX = ('<a href="/diaochatongjisi/116219/116319/2026ntjsj/index.html">2026年统计数据</a>'
              '<a href="/diaochatongjisi/116219/116319/5570903/index.html">2025年统计数据</a>'
              '<a href="/diaochatongjisi/116219/116319/3013637/index.html">2016年统计数据</a>'
              '<a href="/diaochatongjisi/116219/116319/2161324/index.html">2015年统计数据</a>'
              '<a href="/other.html">更多&gt;&gt;</a>')


def pboc_year_page(prefix):
    return (f'<a href="{prefix}/shrz/index.html">社会融资规模 Aggregate Financing to the Real Economy</a>'
            f'<a href="{prefix}/hbtjgl/index.html">货币统计概览 Money and Banking Statistics</a>')


def pboc_money_page(htm):
    return ('<div class="titp20">官方储备资产<br>Official reserve assets</div>'
            '<a href="/x/reserves.htm">htm</a><a href="/x/reserves.xlsx">xls</a>'
            '<div class="titp20">货币当局资产负债表<br>Balance Sheet of Monetary Authority</div>'
            f'<td><a href="{htm}" target="_blank">htm</a></td><td><a href="/x/b.xlsx">xls</a></td>')


def pboc_table(year, assets, unit="Unit: 100 Million Yuan"):
    """HTML tipo Excel del PBoC: una columna por mes y el resto de filas alrededor."""
    head = "".join(f"<td>{year}.{m:02d}</td>" for m in range(1, 13))
    vals = "".join(f"<td>{v}</td>" for v in assets) + "<td></td>" * (12 - len(assets))
    return ("<table><tr><td>资产负债表</td></tr><tr><td></td><td></td><td>" + unit + "</td></tr>"
            f"<tr><td>项 目&nbsp; Item</td>{head}<td></td></tr>"
            f"<tr><td>国外资产&nbsp; Foreign Assets</td>{'<td>1</td>' * 12}</tr>"
            f"<tr><td>总资产&nbsp; Total Assets</td>{vals}</tr>"
            f"<tr><td>总负债&nbsp; Total&nbsp; Liabilities</td>{'<td>9</td>' * 12}</tr></table>")


def test_pboc_year_index_maps_each_year_to_its_page():
    years = S.parse_pboc_years(PBOC_INDEX)
    assert years[2026].endswith("2026ntjsj/index.html") and set(years) == {2026, 2025, 2016, 2015}


def test_pboc_balance_takes_the_total_assets_row_by_month():
    out = S.parse_pboc_balance(pboc_table(2026, ["493,189.91", "499862.79", "491398.71"]))
    assert out == [("2026-01-31", 493189.91), ("2026-02-28", 499862.79), ("2026-03-31", 491398.71)]


def test_pboc_balance_skips_months_not_yet_published_and_leap_february():
    out = S.parse_pboc_balance(pboc_table(2024, [1, 2]))
    assert out == [("2024-01-31", 1.0), ("2024-02-29", 2.0)]


@pytest.mark.parametrize("text", ["<html>blocked</html>", pboc_table(2026, [1], unit="Unit: 1 Million Yuan"),
                                  pboc_table(2026, []),
                                  "<tr><td>Item</td></tr><tr><td>Unit: 100 Million Yuan</td></tr>"])
def test_pboc_balance_rejects_a_changed_or_empty_table(text):
    with pytest.raises(S.SourceError):
        S.parse_pboc_balance(text)


def test_pboc_links_are_found_by_their_english_labels():
    assert S.parse_pboc_money_link(pboc_year_page("/a")) == "/a/hbtjgl/index.html"
    assert S.parse_pboc_balance_link(pboc_money_page("/m/2026.htm")) == "/m/2026.htm"
    with pytest.raises(S.SourceError):
        S.parse_pboc_money_link("<a href='/x'>nada</a>")
    with pytest.raises(S.SourceError):
        S.parse_pboc_balance_link("<a href='/x.htm'>htm</a>")


def pboc_site(failing=()):
    """Un PBoC de mentira: índice, página de año, Money and Banking y tabla de cuatro años."""
    year_pages = {2026: "2026ntjsj", 2025: "5570903", 2016: "3013637", 2015: "2161324"}
    pages = {S.PBOC_STATS_URL: PBOC_INDEX}
    for year, node in year_pages.items():
        prefix = f"/y{str(year)[2:]}"
        pages[f"{S.PBOC_ROOT}/diaochatongjisi/116219/116319/{node}/index.html"] = pboc_year_page(prefix)
        pages[f"{S.PBOC_ROOT}{prefix}/hbtjgl/index.html"] = pboc_money_page(f"{prefix}/t.htm")
        months = [100, 101, 102] if year == 2026 else [year + 0.1 * m for m in range(1, 13)]
        pages[f"{S.PBOC_ROOT}{prefix}/t.htm"] = pboc_table(year, months)
    seen = []

    def getter(url):
        seen.append(url)
        if any(f in url for f in failing) or url not in pages:
            raise OSError("caído")
        return pages[url]

    return getter, seen


def test_pboc_assets_walks_the_year_pages_and_merges_ten_years_of_months(tmp_path):
    getter, seen = pboc_site()
    series, got = S.pboc_assets(S.Cache(str(tmp_path), getter=getter))
    assert series[0][0] == "2016-01-31" and series[-1] == ("2026-03-31", 102.0)
    assert len(series) == 12 + 12 + 3                            # 2015 queda fuera: son 11 años contando el actual
    assert got.stale is False
    assert not any("y15" in u for u in seen)


def test_pboc_assets_survive_a_missing_old_year(tmp_path):
    getter, _ = pboc_site(failing=("y16",))
    series, _ = S.pboc_assets(S.Cache(str(tmp_path / "a"), getter=getter))
    assert series[0][0] == "2025-01-31"


def test_pboc_year_rollover_does_not_raise_when_the_newest_year_has_no_table_yet(tmp_path):
    getter, _ = pboc_site(failing=("y26",))              # enero: el año nuevo aún no tiene tabla
    series, _ = S.pboc_assets(S.Cache(str(tmp_path / "a"), getter=getter))
    assert series[-1] == ("2025-12-31", pytest.approx(2025.0 + 1.2))
    getter, _ = pboc_site(failing=("y25",))              # falta el anterior pero el actual está
    series, _ = S.pboc_assets(S.Cache(str(tmp_path / "b"), getter=getter))
    assert series[-1] == ("2026-03-31", 102.0)


def test_pboc_assets_raise_only_when_neither_of_the_two_newest_years_parses(tmp_path):
    getter, _ = pboc_site(failing=("y26", "y25"))
    with pytest.raises(S.SourceError):
        S.pboc_assets(S.Cache(str(tmp_path), getter=getter))


def test_pboc_assets_serve_the_disk_copy_when_the_site_falls(tmp_path):
    getter, _ = pboc_site()
    t = [0.0]
    cache = S.Cache(str(tmp_path), ttl=10, getter=getter, now=lambda: t[0])
    S.pboc_assets(cache)
    t[0] = 100.0                                                  # caducada la copia de los dos años recientes
    broken, _ = pboc_site(failing=("pbc.gov.cn",))
    series, got = S.pboc_assets(S.Cache(str(tmp_path), ttl=10, getter=broken, now=lambda: t[0]))
    assert got.stale is True and series[-1] == ("2026-03-31", 102.0)


def test_scraped_links_are_resolved_with_urljoin_and_must_stay_on_the_official_https_host():
    base = S.PBOC_ROOT + "/diaochatongjisi/116219/116319/2026ntjsj/index.html"
    assert S.pboc_url(base, "/a/b.htm") == "https://www.pbc.gov.cn/a/b.htm"
    assert S.pboc_url(base, "../x/t.htm") == "https://www.pbc.gov.cn/diaochatongjisi/116219/116319/x/t.htm"
    assert S.pboc_url(base, "t.htm") == "https://www.pbc.gov.cn/diaochatongjisi/116219/116319/2026ntjsj/t.htm"
    assert S.pboc_url(base, "https://www.pbc.gov.cn/z.htm") == "https://www.pbc.gov.cn/z.htm"
    for bad in ("http://www.pbc.gov.cn/z.htm", "https://evil.example/z.htm", "//evil.example/z.htm",
                "https://www.pbc.gov.cn.evil.example/z.htm", "https://user@www.pbc.gov.cn@evil.example/z.htm",
                "https://www.pbc.gov.cn:8443/z.htm", "ftp://www.pbc.gov.cn/z.htm", "javascript:alert(1)"):
        with pytest.raises(S.SourceError):
            S.pboc_url(base, bad)


def test_a_year_page_linking_off_site_never_gets_requested(tmp_path):
    getter, seen = pboc_site()
    pages = {"https://www.pbc.gov.cn/diaochatongjisi/116219/116319/2026ntjsj/index.html":
             '<a href="https://evil.example/hbtjgl/index.html">货币统计概览 Money and Banking Statistics</a>'}

    def hostile(url):
        if url in pages:
            seen.append(url)
            return pages[url]
        return getter(url)

    series, _ = S.pboc_assets(S.Cache(str(tmp_path), getter=hostile))
    assert not any("evil" in u for u in seen)
    assert series[-1][0] == "2025-12-31"                  # 2026 se descartó; 2025 sigue


def test_the_balance_link_is_the_first_htm_before_the_next_table_label():
    page = ('<div class="titp20">货币当局资产负债表<br>Balance Sheet of Monetary Authority</div>'
            '<td>sin enlace aquí</td>'
            '<div class="titp20">其他存款性公司<br>Balance Sheet of Other Depository Corporations</div>'
            '<td><a href="/other.htm">htm</a></td>')
    with pytest.raises(S.SourceError):
        S.parse_pboc_balance_link(page)
    page = page.replace("<td>sin enlace aquí</td>", '<td><a href="/mine.htm">htm</a></td>')
    assert S.parse_pboc_balance_link(page) == "/mine.htm"
    far = ('<div class="titp20">Balance Sheet of Monetary Authority</div>' + " " * 3000
           + '<a href="/far.htm">htm</a>')
    assert S.parse_pboc_balance_link(far) == "/far.htm"          # sin ventana fija de caracteres


def test_pboc_offline_reads_only_the_disk_and_never_the_network(tmp_path):
    getter, _ = pboc_site()
    S.pboc_assets(S.Cache(str(tmp_path), getter=getter))          # el timer deja las copias
    t = [10 ** 9]                                                 # todo caducado: da igual
    seen = []

    def red(url):
        seen.append(url)
        raise AssertionError("red")

    series, got = S.pboc_assets(S.Cache(str(tmp_path), getter=red, now=lambda: t[0]), offline=True)
    assert seen == [] and series[-1] == ("2026-03-31", 102.0) and got.stale is False


def test_pboc_offline_without_a_disk_copy_fails_cleanly(tmp_path):
    seen = []
    with pytest.raises(S.SourceError):
        S.pboc_assets(S.Cache(str(tmp_path), getter=lambda u: seen.append(u)), offline=True)
    assert seen == []


def test_pboc_chain_has_an_overall_deadline(tmp_path, monkeypatch):
    getter, seen = pboc_site()
    clock = [0.0]
    monkeypatch.setattr(S.time, "monotonic", lambda: clock[0])

    def slow(url):
        clock[0] += 50.0                                          # cada petición tarda 50 s
        return getter(url)

    with pytest.raises(S.SourceError):                            # 120 s: no alcanza para los años recientes
        S.pboc_assets(S.Cache(str(tmp_path), getter=slow), deadline_s=120)
    assert len(seen) <= 4


def test_pboc_default_fetcher_uses_a_10s_timeout_and_gb18030(tmp_path, monkeypatch):
    timeouts = []
    raw = "<html>总资产 blocked</html>".encode("gb2312")

    class Resp:
        def read(self, n=-1):
            return raw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout):
        timeouts.append(timeout)
        return Resp()

    monkeypatch.setattr(S.urllib.request, "urlopen", urlopen)
    with pytest.raises(S.SourceError):                            # el índice no es el esperado, pero se decodificó
        S.pboc_assets(S.Cache(str(tmp_path)))
    assert timeouts == [S.PBOC_REQUEST_TIMEOUT] and S.PBOC_REQUEST_TIMEOUT == 10


class Resp:
    def __init__(self, raw):
        self.raw = raw

    def read(self, n=-1):
        return self.raw if n < 0 else self.raw[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_http_get_gb18030_is_opt_in(monkeypatch):
    raw = "总资产 Total Assets 493189.91".encode("gb2312")
    monkeypatch.setattr(S.urllib.request, "urlopen", lambda req, timeout: Resp(raw))
    text = S.http_get("http://x", gb18030=True)
    assert text.endswith("Total Assets 493189.91") and "总资产" in text
    with pytest.raises(UnicodeDecodeError):                       # otras fuentes: no se traga bytes basura
        S.http_get("http://x")
    monkeypatch.setattr(S.urllib.request, "urlopen", lambda req, timeout: Resp("ñ".encode()))
    assert S.http_get("http://x") == "ñ" and S.http_get("http://x", gb18030=True) == "ñ"


def test_a_non_utf8_body_from_another_source_serves_the_disk_copy(tmp_path, monkeypatch):
    t = [0.0]
    cache = S.Cache(str(tmp_path), ttl=10, now=lambda: t[0])
    monkeypatch.setattr(S.urllib.request, "urlopen", lambda req, timeout: Resp(b"ok"))
    assert cache.get("k", "http://x", lambda x: x).text == "ok"
    t[0] = 100.0
    monkeypatch.setattr(S.urllib.request, "urlopen", lambda req, timeout: Resp(b"\xff\xfe\xfa"))
    got = cache.get("k", "http://x", lambda x: x)
    assert got.stale is True and got.text == "ok"


def test_http_get_caps_the_response_size(monkeypatch):
    monkeypatch.setattr(S.urllib.request, "urlopen",
                        lambda req, timeout: Resp(b"a" * (S.MAX_BYTES + 1)))
    with pytest.raises(S.SourceError):
        S.http_get("http://x")
    monkeypatch.setattr(S.urllib.request, "urlopen", lambda req, timeout: Resp(b"a" * S.MAX_BYTES))
    assert len(S.http_get("http://x")) == S.MAX_BYTES
