"""Descarga de series macro: FRED (CSV público) y OCDE (SDMX), sin clave de API.

Ninguna de las dos pide clave para estos puntos de acceso:

- FRED `fredgraph.csv?id=X&cosd=AAAA-MM-DD` devuelve `observation_date,X`. Con
  VARIOS ids a la vez devuelve un ZIP, así que se pide una serie por petición.
  Los días sin dato llegan con el valor vacío (antes era un punto): ambos se
  descartan, nunca se leen como cero.
- OCDE `DSD_STES@DF_CLI` es el indicador compuesto adelantado (CLI), ajustado
  en amplitud: la tendencia de largo plazo vale 100. Las filas llegan SIN orden.

Cada respuesta se guarda en disco. Si la red falla se sirve la última copia,
por vieja que sea, y se dice que es vieja: un panel con el dato de ayer es útil;
uno en blanco porque FRED tardó, no.
"""
from __future__ import annotations

import contextlib
import csv
import datetime as dt
import html
import io
import json
import os
import re
import tempfile
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={start}"
OECD_CLI_URL = ("https://sdmx.oecd.org/public/rest/data/OECD.SDD.STES,DSD_STES@DF_CLI,"
                "/{areas}.M.LI...AA...H?startPeriod={start}&format=csv")
USER_AGENT = "market-zones/ciclo (+https://fred.stlouisfed.org)"
DEFAULT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "data", "macro")

Series = list[tuple[str, float]]          # [(fecha ISO, valor)], ordenada por fecha


class SourceError(RuntimeError):
    """Ni la red ni la caché tienen la serie."""


def atomic_write_text(path: str, text: str) -> None:
    """Escribe y renombra encima. El temporal es ÚNICO por escritor: el timer y
    las tres instancias del panel pueden escribir a la vez, y con un nombre fijo
    (`.parcial`) uno truncaba el fichero del otro antes del `os.replace`."""
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=os.path.basename(path) + ".", suffix=".parcial")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


MAX_BYTES = 8 * 1024 * 1024          # tope de lectura por respuesta


def http_get(url: str, timeout: float = 30, gb18030: bool = False) -> str:
    """GET de texto. `gb18030=True` (sólo los fetchers del PBoC) admite páginas en
    GB2312; el resto de fuentes siguen fallando con un cuerpo que no sea UTF-8,
    y `Cache` sirve entonces la copia de disco."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise SourceError(f"respuesta de más de {MAX_BYTES // (1024 * 1024)} MB")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        if not gb18030:
            raise
        # Las tablas del Banco Popular de China vienen en GB2312; las etiquetas en
        # inglés y las cifras son ASCII, así que basta con no romper por el resto.
        return raw.decode("gb18030", errors="replace")


def parse_fred_csv(text: str) -> Series:
    rows = csv.reader(io.StringIO(text))
    header = next(rows, None)
    if not header or header[0] != "observation_date":
        raise SourceError("FRED no devolvió un CSV de serie")
    out = []
    for row in rows:
        if len(row) < 2 or row[1] in ("", "."):
            continue
        try:
            out.append((row[0], float(row[1])))
        except ValueError:
            continue
    out.sort()
    return out


def parse_oecd_csv(text: str) -> dict[str, Series]:
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or "OBS_VALUE" not in reader.fieldnames:
        raise SourceError("La OCDE no devolvió un CSV SDMX")
    out: dict[str, Series] = {}
    for row in reader:
        try:
            v = float(row["OBS_VALUE"])
        except (TypeError, ValueError):
            continue
        # El periodo mensual llega como AAAA-MM; se fija al día 1 para que
        # compare con las fechas diarias de FRED.
        out.setdefault(row["REF_AREA"], []).append((row["TIME_PERIOD"] + "-01", v))
    for s in out.values():
        s.sort()
    return out


@dataclass
class Fetched:
    text: str
    fetched_at: float          # epoch de la descarga que produjo `text`
    stale: bool                # True: la red falló y esto es la copia de disco


class Cache:
    """Caché de texto en disco con caducidad; sirve la copia vieja si la red falla."""

    def __init__(self, directory: str = DEFAULT_DIR, ttl: float = 6 * 3600,
                 getter: Callable[[str], str] = http_get, now: Callable[[], float] = time.time):
        self.dir, self.ttl, self.getter, self.now = directory, ttl, getter, now

    def _path(self, key: str) -> str:
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in key)
        return os.path.join(self.dir, safe + ".json")

    def _read(self, key: str) -> Fetched | None:
        try:
            with open(self._path(key), encoding="utf-8") as f:
                d = json.load(f)
            return Fetched(d["text"], float(d["fetched_at"]), False)
        except (OSError, ValueError, KeyError):
            return None

    def get(self, key: str, url: str, validate: Callable[[str], object],
            offline: bool = False) -> Fetched:
        """`offline=True`: sólo disco, de cualquier edad y sin tocar la red."""
        cached = self._read(key)
        if offline:
            if cached is None:
                raise SourceError(f"{key}: sin copia en disco")
            return cached
        if cached and self.now() - cached.fetched_at < self.ttl:
            return cached
        try:
            text = self.getter(url)
            validate(text)                 # una página de error no pisa la copia buena
        except Exception as e:
            if cached:
                cached.stale = True
                return cached
            raise SourceError(f"{key}: {e}") from e
        try:
            atomic_write_text(self._path(key), json.dumps({"text": text, "fetched_at": self.now(), "url": url}))
        except OSError:
            pass        # sin caché en disco se sigue: el dato ya está en memoria
        return Fetched(text, self.now(), False)


def fred(sid: str, cache: Cache, start: str = "2000-01-01") -> tuple[Series, Fetched]:
    got = cache.get(f"fred-{sid}", FRED_URL.format(sid=sid, start=start), parse_fred_csv)
    return parse_fred_csv(got.text), got


def oecd_cli(cache: Cache, areas: tuple[str, ...] = ("USA", "G20"),
             start: str = "2000-01") -> tuple[dict[str, Series], Fetched]:
    url = OECD_CLI_URL.format(areas="+".join(areas), start=start)
    got = cache.get("oecd-cli-" + "-".join(areas), url, parse_oecd_csv)
    return parse_oecd_csv(got.text), got


# --- Liquidez -----------------------------------------------------------------
# M2 de China: la web de la NBS responde 403 a este servidor y FRED dejó de
# publicarla en 2019. Eastmoney (agregador, no oficial) la da entera desde 2008
# y cuadra con la NBS al 0,001 % (research/liquidity/gate_china.md). Unidad:
# cientos de millones de yuanes, fin de mes, sin desestacionalizar.
EASTMONEY_M2_URL = ("https://datacenter-web.eastmoney.com/api/data/v1/get?reportName="
                    "RPT_ECONOMY_CURRENCY_SUPPLY&columns=REPORT_DATE,BASIC_CURRENCY"
                    "&pageSize=500&sortColumns=REPORT_DATE&sortTypes=-1")
STABLECOINS_URL = "https://stablecoins.llama.fi/stablecoincharts/all"


def parse_eastmoney_m2(text: str) -> Series:
    try:
        rows = json.loads(text)["result"]["data"]
    except (ValueError, KeyError, TypeError):
        raise SourceError("Eastmoney no devolvió la serie de M2") from None
    out = []
    for r in rows or []:
        v = r.get("BASIC_CURRENCY")
        if v is None:
            continue
        out.append((str(r["REPORT_DATE"])[:7] + "-01", float(v)))
    if not out:
        raise SourceError("Eastmoney devolvió la serie de M2 vacía")
    out.sort()
    return out


def parse_stablecoins(text: str) -> Series:
    """Oferta total de stablecoins en USD, en miles de millones, por día (UTC)."""
    try:
        rows = json.loads(text)
        out = [(time.strftime("%Y-%m-%d", time.gmtime(int(r["date"]))),
                float(r["totalCirculatingUSD"]["peggedUSD"]) / 1e9) for r in rows]
    except (ValueError, KeyError, TypeError):
        raise SourceError("DefiLlama no devolvió la serie de stablecoins") from None
    if not out:
        raise SourceError("DefiLlama devolvió la serie de stablecoins vacía")
    out.sort()
    return out


def china_m2(cache: Cache) -> tuple[Series, Fetched]:
    got = cache.get("eastmoney-m2-cn", EASTMONEY_M2_URL, parse_eastmoney_m2)
    return parse_eastmoney_m2(got.text), got


def stablecoins(cache: Cache) -> tuple[Series, Fetched]:
    got = cache.get("defillama-stablecoins", STABLECOINS_URL, parse_stablecoins)
    return parse_stablecoins(got.text), got


# BIS, indicadores de liquidez global (trimestral, unos 5 meses de retraso).
# Crédito en dólares a no bancos FUERA de EE. UU.; la clave sigue el orden
# FREQ.CURR_DENOM.BORROWERS_CTY.BORROWERS_SECTOR.LENDERS_SECTOR.L_POS_TYPE.L_INSTR.UNIT.
BIS_GLI_URL = "https://stats.bis.org/api/v1/data/WS_GLI/{key}/all?format=csv"
BIS_USD_OUTSIDE_US = "Q.USD.3P.N.A.I.B.USD"
# OFR (Office of Financial Research): activos totales de TODOS los fondos
# monetarios (minoristas e institucionales; los de FRED se dejaron de publicar
# en 2021). Mensual, en dólares.
OFR_URL = "https://data.financialresearch.gov/v1/series/timeseries?mnemonic={mnemonic}"
OFR_MMF_TOTAL = "MMF-MMF_TOT-M"


def parse_bis_csv(text: str) -> Series:
    """Trimestres AAAA-Qn → primer día del trimestre; millones → miles de millones."""
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or not {"TIME_PERIOD", "OBS_VALUE"} <= set(reader.fieldnames):
        raise SourceError("El BIS no devolvió un CSV SDMX")
    out = []
    for row in reader:
        try:
            year, q = row["TIME_PERIOD"].split("-Q")
            mult = 10 ** (int(row.get("UNIT_MULT") or 6) - 9)
            out.append((f"{int(year):04d}-{(int(q) - 1) * 3 + 1:02d}-01", float(row["OBS_VALUE"]) * mult))
        except (ValueError, TypeError, AttributeError):
            continue
    if not out:
        raise SourceError("El BIS devolvió la serie vacía")
    out.sort()
    return out


def parse_ofr(text: str) -> Series:
    """Pares [fecha, dólares] → miles de millones."""
    try:
        rows = json.loads(text)
        out = [(str(d), float(v) / 1e9) for d, v in rows if v is not None]
    except (ValueError, TypeError):
        raise SourceError("La OFR no devolvió una serie") from None
    if not out:
        raise SourceError("La OFR devolvió la serie vacía")
    out.sort()
    return out


def bis_gli(key: str, cache: Cache) -> tuple[Series, Fetched]:
    got = cache.get(f"bis-gli-{key}", BIS_GLI_URL.format(key=key), parse_bis_csv)
    return parse_bis_csv(got.text), got


def ofr(mnemonic: str, cache: Cache) -> tuple[Series, Fetched]:
    got = cache.get(f"ofr-{mnemonic}", OFR_URL.format(mnemonic=mnemonic), parse_ofr)
    return parse_ofr(got.text), got


# Balance de los bancos centrales para la liquidez global (macro/liquidity_global.py).
# SNB: portal de datos del Banco Nacional Suizo, cubo `snbbipo` (balance), partida
# D0=T0 (total del activo). CSV con `;`, un mes por fila (AAAA-MM), millones de
# francos suizos al cierre del mes. Se publica a final del mes siguiente.
SNB_URL = ("https://data.snb.ch/api/cube/snbbipo/data/csv/en"
           "?fromDate=2005-01&dimSel=D0(T0)")


def _month_end_iso(year: int, month: int) -> str:
    nxt = (dt.date(year, month, 28) + dt.timedelta(days=4)).replace(day=1)
    return (nxt - dt.timedelta(days=1)).isoformat()


def parse_snb_csv(text: str) -> Series:
    """Total del activo del SNB: [(fin de mes, millones de CHF)]."""
    rows = csv.reader(io.StringIO(text.lstrip("\ufeff")), delimiter=";")
    for row in rows:
        if row and row[0] == "Date":
            break
    else:
        raise SourceError("El SNB no devolvió un CSV del portal de datos")
    if row[1:3] != ["D0", "Value"]:
        raise SourceError("El SNB cambió las columnas del cubo de balance")
    out = []
    for row in rows:
        if len(row) < 3 or row[1] != "T0" or row[2] in ("", "."):
            continue
        try:
            year, month = (int(x) for x in row[0].split("-"))
            out.append((_month_end_iso(year, month), float(row[2])))
        except ValueError:
            continue
    if not out:
        raise SourceError("El SNB devolvió el total del activo vacío")
    out.sort()
    return out


def snb_assets(cache: Cache) -> tuple[Series, Fetched]:
    got = cache.get("snb-assets", SNB_URL, parse_snb_csv)
    return parse_snb_csv(got.text), got


# PBoC: «Balance Sheet of Monetary Authority», tabla oficial mensual del Banco
# Popular de China. No hay API: la web de Estadísticas tiene una página por año
# («AAAA年统计数据») que enlaza a «Money and Banking Statistics», y de ahí sale el
# .htm de la tabla del año (una columna por mes, «AAAA.MM»). El .htm cambia de
# dirección en cada publicación, así que se descubre cada vez por los enlaces.
# Unidad: cientos de millones de yuanes. Se publica hacia el día 13 del mes siguiente.
PBOC_HOST = "www.pbc.gov.cn"
PBOC_ROOT = "https://" + PBOC_HOST
PBOC_STATS_URL = PBOC_ROOT + "/diaochatongjisi/116219/index.html"
PBOC_YEARS = 11                  # el año en curso y diez atrás: diez años de historia
PBOC_OLD_TTL = 30 * 24 * 3600    # un año cerrado ya no cambia
PBOC_REQUEST_TIMEOUT = 10        # s por petición
PBOC_DEADLINE = 120              # s para toda la cadena de descarga
# Cada tabla de la página «Money and Banking» abre con su etiqueta: es el límite del
# área de búsqueda del enlace de una tabla.
PBOC_LABEL = re.compile(r'class="titp20"', re.I)


def _anchors(text: str):
    for m in re.finditer(r'<a\b[^>]*?href="([^"]+)"[^>]*>(.*?)</a>', text, re.S | re.I):
        yield m.group(1), re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>", " ", m.group(2)))).strip()


def parse_pboc_years(text: str) -> dict[int, str]:
    """Índice de estadísticas → {año: ruta de su página «AAAA年统计数据»}."""
    out = {int(m.group(1)): href for href, label in _anchors(text)
           if (m := re.fullmatch(r"(\d{4})年统计数据", label))}
    if not out:
        raise SourceError("El PBoC no devolvió el índice de estadísticas por año")
    return out


def parse_pboc_money_link(text: str) -> str:
    """Página de un año → ruta de «Money and Banking Statistics»."""
    for href, label in _anchors(text):
        if "Money and Banking Statistics" in label:
            return href
    raise SourceError("El PBoC cambió la página del año: falta «Money and Banking Statistics»")


def parse_pboc_balance_link(text: str) -> str:
    """Money and Banking Statistics → ruta del .htm de «Balance Sheet of Monetary Authority».

    Sólo vale el primer .htm que aparece ANTES de la etiqueta de la tabla siguiente:
    si el balance no tiene enlace, no se toma el de otra tabla."""
    i = text.find("Balance Sheet of Monetary Authority")
    if i < 0:
        raise SourceError("El PBoC no lista el balance de la autoridad monetaria")
    rest = text[i + len("Balance Sheet of Monetary Authority"):]
    nxt = PBOC_LABEL.search(rest)
    if nxt:
        rest = rest[:nxt.start()]
    m = re.search(r'href="([^"]+\.htm)"', rest, re.I)
    if not m:
        raise SourceError("El PBoC no enlaza la tabla .htm del balance")
    return m.group(1)


def pboc_url(base: str, href: str) -> str:
    """URL absoluta de un enlace raspado; sólo https://www.pbc.gov.cn."""
    url = urllib.parse.urljoin(base, href.strip())
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or u.netloc != PBOC_HOST:
        raise SourceError("El PBoC enlazó fuera de www.pbc.gov.cn")
    return url


def parse_pboc_balance(text: str) -> Series:
    """Tabla del año → total del activo [(fin de mes, cientos de millones de yuanes)]."""
    if "100 Million Yuan" not in text:
        raise SourceError("El PBoC cambió la unidad del balance")
    months, out = None, []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.S | re.I):
        cells = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>", " ", c))).strip()
                 for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S | re.I)]
        if not cells:
            continue
        if re.search(r"\bItem\b", cells[0]) and any(re.fullmatch(r"\d{4}\.\d{2}", c) for c in cells):
            months = cells
        elif months and re.search(r"\bTotal\s+Assets\b", cells[0], re.I):
            for label, val in zip(months[1:], cells[1:], strict=False):
                if not re.fullmatch(r"\d{4}\.\d{2}", label):
                    continue
                try:
                    year, month = (int(x) for x in label.split("."))
                    out.append((_month_end_iso(year, month), float(val.replace(",", ""))))
                except ValueError:
                    continue
            break
    if not out:
        raise SourceError("El PBoC no devolvió el total del activo")
    out.sort()
    return out


def pboc_assets(cache: Cache, offline: bool = False,
                deadline_s: float = PBOC_DEADLINE) -> tuple[Series, Fetched]:
    """Total del activo de la autoridad monetaria china, mensual, de ~10 años.

    `offline=True` (camino web): sólo la copia de disco, sin red. Si no hay copia,
    SourceError. Online (timer): 10 s por petición y `deadline_s` para toda la cadena;
    pasado el plazo se sirve lo que haya en disco y, si no hay, falla."""
    getter, now = cache.getter, cache.now
    if getter is http_get:
        def getter(url):
            return http_get(url, timeout=PBOC_REQUEST_TIMEOUT, gb18030=True)
    t_end = time.monotonic() + deadline_s
    inner = getter

    def limited(url):
        if time.monotonic() > t_end:
            raise SourceError("plazo agotado descargando el PBoC")
        return inner(url)

    live = Cache(cache.dir, ttl=cache.ttl, getter=limited, now=now)
    old = Cache(cache.dir, ttl=PBOC_OLD_TTL, getter=limited, now=now)

    def fetch(c, key, url, validate):
        got = c.get(key, url, validate, offline=offline)
        if offline:
            got.stale = False        # leer sólo disco es el diseño, no un fallo de red
        return got

    got = [fetch(live, "pboc-stats-index", PBOC_STATS_URL, parse_pboc_years)]
    years = parse_pboc_years(got[0].text)
    latest = max(years)
    merged: dict[str, float] = {}
    recent_ok = False
    for year in sorted(years, reverse=True):
        if year <= latest - PBOC_YEARS:
            continue
        recent = year >= latest - 1
        c = live if recent else old
        try:
            page_url = pboc_url(PBOC_STATS_URL, years[year])
            page = fetch(c, f"pboc-year-{year}", page_url, parse_pboc_money_link)
            money_url = pboc_url(page_url, parse_pboc_money_link(page.text))
            money = fetch(c, f"pboc-money-{year}", money_url, parse_pboc_balance_link)
            table_url = pboc_url(money_url, parse_pboc_balance_link(money.text))
            table = fetch(c, f"pboc-balance-{year}", table_url, parse_pboc_balance)
            series = parse_pboc_balance(table.text)
        except SourceError:
            continue                     # un año que falta sólo acorta el historial
        recent_ok = recent_ok or recent
        got += [page, money, table]
        for d, v in series:
            merged.setdefault(d, v)
    if not recent_ok:
        # Ni el año en curso ni el anterior: sin ellos no hay ventana de 52 semanas.
        # (Que falte sólo el año nuevo, en enero, es normal; la caducidad ya vigila.)
        raise SourceError("El PBoC no devolvió el balance del año en curso ni del anterior")
    return sorted(merged.items()), Fetched(
        got[0].text, min(g.fetched_at for g in got), any(g.stale for g in got))
