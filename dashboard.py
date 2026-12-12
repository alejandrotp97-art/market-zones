#!/usr/bin/env python3
"""Flask dashboard for the market-zone index — the visual layer on top of the
engine. Mirrors the house pattern (crypto-dashboard :8768, escalera :8765):
binds to 127.0.0.1, reached over an SSH tunnel.

Semantics (per design decision): the score is computed ONCE over the full
loaded history; the range buttons only ZOOM the axis client-side, so a given
date never changes zone when you switch ranges.
"""
from __future__ import annotations

import csv
import datetime
import gzip
import html
import io
import json
import math
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import pandas as pd
from flask import (
    Flask,
    Response,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
)

import geo
from cartera import okx as _okx
from cartera.dividends import forecast as _div_forecast
from cartera.dividends import monthly_received as _div_received
from cartera.exposure import by_asset_class as _by_asset_class
from cartera.exposure import by_economic_currency as _ccy_economic
from cartera.exposure import by_quote_currency as _ccy_quote
from cartera.fiscal import loss_offset_note as _loss_note
from cartera.fiscal import repurchase_risk as _repurchase_risk

# El dominio de la cartera vive en su propio paquete: qué significa un
# movimiento no depende de que haya un navegador delante. Aquí dentro siguen
# siendo detalles internos, así que se reexportan con el guion bajo con el que
# los llama el resto de este fichero.
from cartera.irpf import cripto as _irpf_cripto
from cartera.irpf import cuenta_fe as _CUENTA_FE
from cartera.irpf.ejercicio import CAJONES as _IRPF_CAJONES
from cartera.irpf.ejercicio import ejercicio as _irpf_ejercicio
from cartera.irpf.informativas import modelos_720_721 as _irpf_modelos_720_721
from cartera.irpf.lotes import hechos_fiscales as _hechos_fiscales
from cartera.irpf.lotes import publicar as _hecho_publico
from cartera.irpf.simulador import comparar as _irpf_comparar
from cartera.irpf.simulador import hecho_externo as _irpf_hecho_externo
from cartera.irpf.traspasos import motivo_no_traspasable as _motivo_no_traspasable
from cartera.irpf.traspasos import validar as _validar_traspaso
from cartera.lookthrough import sector_exposure as _sector_exposure
from cartera.lookthrough import xray as _xray
from cartera.parsing import CARTERA_EXPORT_COLS, CARTERA_EXPORT_HEADERS, COLSYN
from cartera.parsing import TRASPASO_SIDES as _TRASPASO_SIDES
from cartera.parsing import csv_num as _csv_num
from cartera.parsing import csv_text as _csv_text
from cartera.parsing import csv_text_read as _csv_text_read
from cartera.parsing import instrument_kind as _instrument_kind
from cartera.parsing import looks_like_isin as _looks_like_isin
from cartera.parsing import looks_like_perf_id as _looks_like_perf_id
from cartera.parsing import mov_key as _mov_key
from cartera.parsing import name_from_meta as _name_from_meta
from cartera.parsing import norm_col as _norm_col
from cartera.parsing import norm_date as _norm_date
from cartera.parsing import norm_pais as _norm_pais
from cartera.parsing import norm_side as _norm_side
from cartera.parsing import num as _num
from cartera.parsing import side_es as _side_es
from cartera.parsing import signo_titulos as _signo_titulos
from cartera.parsing import sniff_sep as _sniff_sep
from cartera.parsing import symbol_isin as _symbol_isin
from cartera.periods import WINDOWS as _PERIOD_WINDOWS
from cartera.periods import period_returns as _period_returns
from cartera.periods import range_returns as _range_returns
from cartera.plan import attention as _attention
from cartera.plan import contribution_stats as _contrib_stats
from cartera.plan import diary as _diary
from cartera.plan import goal_progress as _goal_progress
from cartera.plan import monthly_flows as _monthly_flows
from cartera.positions import BASE_CCY
from cartera.positions import compute as _compute_positions
from cartera.returns import beta as _beta
from cartera.returns import drawdown as _drawdown
from cartera.returns import effective_n as _effective_n
from cartera.returns import monthly_grid as _monthly_grid
from cartera.returns import monthly_twr as _monthly_twr
from cartera.returns import nav_series as _nav_series
from cartera.returns import rebalance_with_cash as _rebalance
from cartera.returns import sharpe as _sharpe
from cartera.returns import twr as _twr
from cartera.returns import volatility as _volatility
from cartera.returns import xirr as _xirr
from cartera.splits import cost_is_preserved as _cost_ok
from cartera.splits import pending as _splits_pending
from cartera.splits import preview as _splits_preview

# The regime panel reuses its own builder + cache (import is side-effect-free;
# its prewarm/run only fire under __main__, which we never trigger here).
from macro.web import bp as _ciclo_bp
from regime.dashboard import CURATED as REGIME_CURATED
from regime.dashboard import _get as regime_get
from zones import WEEKLY, BadSymbol, NoHistory, analyze, fetch_daily, safe_symbol, to_weekly
from zones.engine import VOL_W_DEFAULT
from zones.target import compute as _compute_target

app = Flask(__name__)
# Long-lived static caching is only safe with content-addressed URLs, so the
# version stamp comes from the file's own mtime (see `asset()`). Hand-bumped
# `?v=N` had already drifted — the same regime.css was requested as v7 by two
# templates and v8 by two others, so browsers cached it twice and any edit that
# forgot the bump would have gone unnoticed.
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 31536000       # 1 year

# ── DNS rebinding ─────────────────────────────────────────────────────────
# Binding to 127.0.0.1 stops the network from reaching this service; it does
# nothing about a name that RESOLVES to 127.0.0.1. An attacker serves a page
# from evil.example with a one-second TTL, re-points the name at loopback, and
# their script fetches http://evil.example:8771/api/cartera — which the browser
# now treats as SAME-ORIGIN, so it can read every response. No CORS rule applies
# and the CSRF header can be set freely, because nothing is cross-origin any
# more. The one thing that does not change is the Host header: it still carries
# the attacker's name.
#
# Werkzeug rejects a mismatch with 400 before any view runs, and the check
# covers GET as well — which is the point, since reads are what rebinding is
# for. The port is ignored, so `ssh -L 9000:127.0.0.1:8771` keeps working.
#
# `::1` is deliberately absent: Werkzeug strips the port with
# `partition(":")[0]`, which turns `[::1]:8771` into `[`, and adding `[::1]`
# to the list would then match ANY bracketed IPv6 literal. The service binds
# IPv4-only, so this costs nothing today — but revisit it if the bind address
# ever changes.
#
# PUBLIC_HOST widens this by exactly ONE name — the one a proxy serves this
# instance under. It is not a hole in the check: a rebinding attacker's domain
# still does not match, which is the whole job. Unset, this is loopback-only,
# exactly as it has always been.
PUBLIC_HOST = (os.environ.get("PUBLIC_HOST") or "").strip().lower()
app.config["TRUSTED_HOSTS"] = ["127.0.0.1", "localhost"] + ([PUBLIC_HOST] if PUBLIC_HOST else [])

# ── Upload limits ─────────────────────────────────────────────────────────
# The import path used to accept a body of any size and then walk it row by
# row at ~150 us each (a `pd.to_datetime` per row is most of that). A 10 MB
# CSV kept a worker busy for over two minutes and left the service
# unresponsive; a larger one would have hit MemoryMax and killed it. Three
# independent ceilings, because each bounds a different resource:
MAX_UPLOAD_MB = 4               # bytes read into memory (Werkzeug returns 413)
MAX_UPLOAD_ROWS = 5000          # rows walked in Python (a real book is ~250)
MAX_ISIN_LOOKUPS = 50           # outbound Yahoo searches per file
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024

# One codebase, several instances: each person gets their own process on their
# own port, behind a proxy that maps a login to one of them. Unset means the
# port this service has always used, so an existing deployment is unaffected.
PORT = int(os.environ.get("MZ_PORT", "8771"))
YEARS = 25              # how far back we load (score normalizes over this window)
CACHE_TTL = 600         # seconds; avoids hammering Yahoo (and its 429s)

# Curated dropdown; users can also type any Yahoo ticker.
CURATED = [
    # Uranio / nuclear
    ("NLR", "VanEck Uranio y Nuclear"),
    ("URA", "Global X Uranium"),
    ("URNM", "Sprott Uranium Miners"),
    ("CCJ", "Cameco"),
    # Índices de renta variable
    ("SPY", "S&P 500"),
    ("QQQ", "Nasdaq 100"),
    ("^RUT", "Russell 2000"),
    ("URTH", "MSCI World (URTH)"),
    ("EEM", "Emerging Markets (EEM)"),
    ("^N225", "Nikkei 225"),
    ("^KS11", "KOSPI"),
    ("^HSCE", "HSCEI (China H)"),
    # Materias primas / metales
    ("GLD", "Oro"),
    ("SLV", "Plata"),
    ("BZ=F", "Petróleo Brent"),
    # Mineras de oro
    ("GDX", "Mineras oro senior (GDX)"),
    ("GDXJ", "Mineras oro junior (GDXJ)"),
    # Acciones / otros
    ("UNH", "UnitedHealth (UNH)"),
    ("KOS", "Kosmos Energy (KOS)"),
    ("HGRAF", "HydroGraph (HGRAF)"),
    ("BTC-USD", "Bitcoin"),
]

# What gets cached is the RESPONSE BYTES, never the payload object. A built
# regime payload costs ~3.4 MB as live Python objects and 75 KB gzipped — a 45x
# difference. Holding dicts, a 64-entry cap on each cache allowed ~500 MB
# against the unit's MemoryMax=300M, so the cap was bounding the wrong quantity.
# Caching the encoding also removes the per-request gzip, which WAS the response
# time on a cache hit (12-25 ms).
# Segundos que /api/cartera/zonas dedica a calcular zonas frías antes de
# devolver lo que lleve y dejar el resto en `pending`. Por debajo del timeout de
# cliente del panel, para que una cartera grande responda a trozos en vez de
# agotarse entera.
ZONES_BUDGET_S = 8.0
CACHE_MAX = 64                    # entry cap for the small metadata caches
CACHE_BUDGET = 48 * 1024 * 1024   # bytes held by the payload cache
_cache: dict[str, tuple[float, bytes, bytes]] = {}    # key -> (ts, raw, gzip)
_cache_bytes = 0
_lock = threading.Lock()
_locks: dict[str, threading.Lock] = {}   # per-symbol single-flight


def _cache_put(cache: dict, key, value, cap: int = CACHE_MAX) -> None:
    """Insert and evict oldest-first. Callers can type any ticker, so an
    unbounded cache is a slow leak under the unit's MemoryMax."""
    cache[key] = value
    while len(cache) > cap:
        cache.pop(next(iter(cache)))         # dicts keep insertion order


def _payload_put(key: str, raw: bytes, gz: bytes) -> None:
    """Insert into the payload cache under a BYTE budget, evicting oldest-first.

    Counting entries is the wrong bound when entries differ by 50x: a 64-entry
    cap was simultaneously too generous for memory (it once permitted ~500 MB of
    live payloads) and too tight to hold the 69 items the prewarm builds, so the
    warmed set evicted itself and the panel rebuilt on every visit. Bound the
    quantity that actually matters.
    """
    global _cache_bytes
    prev = _cache.pop(key, None)
    if prev is not None:
        _cache_bytes -= len(prev[1]) + len(prev[2])
    _cache[key] = (time.time(), raw, gz)
    _cache_bytes += len(raw) + len(gz)
    while _cache_bytes > CACHE_BUDGET and len(_cache) > 1:
        k = next(iter(_cache))               # dicts keep insertion order
        old = _cache.pop(k)
        _cache_bytes -= len(old[1]) + len(old[2])


# ── Rate limiting ─────────────────────────────────────────────────────────
# Loopback binding and the Host check stop a foreign page from READING, but a
# cross-origin GET still reaches the service — the browser only hides the
# response. So any page the user visits can make this server fetch from Yahoo
# and burn CPU in a loop, and a runaway script of their own does the same.
#
# What is metered is the EXPENSIVE path only: a cache hit costs nothing and is
# never charged, so normal browsing never sees the limiter. The prewarm is
# exempt (it calls the builders directly, not through a route).
UPSTREAM_RATE = 1.0     # sustained builds per second
UPSTREAM_BURST = 40     # enough to open every panel at once from cold


class TokenBucket:
    """Classic token bucket: `burst` at rest, refilling at `rate` per second."""

    def __init__(self, rate: float, burst: int):
        self.rate, self.burst = rate, burst
        self._tokens = float(burst)
        self._ts = time.monotonic()
        self._lock = threading.Lock()

    def take(self, n: int = 1) -> bool:
        with self._lock:
            now = time.monotonic()
            self._tokens = min(self.burst, self._tokens + (now - self._ts) * self.rate)
            self._ts = now
            if self._tokens >= n:
                self._tokens -= n
                return True
            return False

    def retry_after(self) -> int:
        with self._lock:
            return max(1, int((1.0 - self._tokens) / self.rate) + 1)


_upstream = TokenBucket(UPSTREAM_RATE, UPSTREAM_BURST)


class TooBusy(RuntimeError):
    """The expensive path is rate limited right now."""


def _busy():
    """429 with the honest wait, so a client can back off instead of hammering."""
    r = jsonify({"error": "Demasiadas peticiones nuevas. Espera unos segundos."})
    r.status_code = 429
    r.headers["Retry-After"] = str(_upstream.retry_after())
    return r


def _encoded(key: str, build, limited: bool = False):
    """(raw, gzip) bytes for a payload, cached with single-flight.

    `build` is called at most once per key per TTL, and its result is dropped as
    soon as it is serialized — only the bytes survive. With `limited=True` a
    MISS spends a token and raises `TooBusy` when there are none; a hit is
    always free, so the limiter is invisible until someone starts looping.

    Stale-while-revalidate: an entry past CACHE_TTL but younger than STALE_MAX
    is answered at once and rebuilt by one background refresh, so a visitor
    never waits for Yahoo on a symbol the panel has already shown.
    """
    with _lock:
        hit = _cache.get(key)
        if hit:
            age = time.time() - hit[0]
            if age < CACHE_TTL:
                return hit[1], hit[2]
            if age < STALE_MAX:
                stale = hit[1], hit[2]
                _refresh_in_background(f"enc|{key}", lambda: _rebuild(key, build, limited))
                return stale
    return _rebuild(key, build, limited)


def _rebuild(key: str, build, limited: bool):
    with _lock:   # _get_lock mutates and prunes the shared _locks dict
        lk = _get_lock(key)
    # Single-flight: concurrent requests for the same key wait here and then
    # read the fresh entry, instead of each firing its own slow Yahoo call.
    with lk:
        with _lock:
            hit = _cache.get(key)
            if hit and time.time() - hit[0] < CACHE_TTL:
                return hit[1], hit[2]
        # Charged after the second look, so requests that queued behind a
        # single-flight build and found it ready are not billed for it.
        if limited and not _upstream.take():
            raise TooBusy
        raw = json.dumps(build(), separators=(",", ":")).encode()
        gz = gzip.compress(raw, 6)
        with _lock:
            _payload_put(key, raw, gz)
        return raw, gz


# ── Background refreshes ──────────────────────────────────────────────────
STALE_MAX = 24 * 3600   # older than this, a cached answer is rebuilt in the request
_refreshing: set[str] = set()
_refresh_lock = threading.Lock()
_refresh_slots = threading.BoundedSemaphore(4)   # at most 4 Yahoo refreshes at once


def _refresh_in_background(tag: str, fn) -> None:
    """Run `fn` once in a daemon thread unless a refresh for `tag` is already
    running. Failures (Yahoo down, TooBusy) keep the stale entry: no retry loop."""
    with _refresh_lock:
        if tag in _refreshing:
            return
        _refreshing.add(tag)

    def run():
        try:
            with _refresh_slots:
                fn()
        except Exception:
            pass
        finally:
            with _refresh_lock:
                _refreshing.discard(tag)

    threading.Thread(target=run, name=f"refresh {tag}", daemon=True).start()


def _wait_refreshes(timeout: float) -> bool:
    """Tests: wait until no background refresh is running."""
    end = time.time() + timeout
    while time.time() < end:
        with _refresh_lock:
            if not _refreshing:
                return True
        time.sleep(0.01)
    return False


def _get_lock(key) -> threading.Lock:
    """Get-or-create, without building a throwaway Lock on every hit.
    Prunes only idle locks for keys no longer cached — never a held one."""
    lk = _locks.get(key)
    if lk is None:
        if len(_locks) > 4 * CACHE_MAX:
            for k in [k for k, v in _locks.items()
                      if k not in _cache and not v.locked()]:
                _locks.pop(k, None)
        lk = _locks[key] = threading.Lock()
    return lk


API_MAX_AGE = 120       # browser-side; server cache is CACHE_TTL
_ASSET_V: dict[str, str] = {}

# ── CSRF ──────────────────────────────────────────────────────────────────
# Binding to 127.0.0.1 keeps the NETWORK out; it does nothing about the user's
# own browser. Any page they visit while the tunnel is open can POST here, and
# a cross-site form is a "simple request" — no CORS preflight to stop it. That
# is enough to wipe the portfolio with an empty body.
#
# Two independent barriers, because this service has no session to hang a token
# on:
#   1. A NON-SAFELISTED request header. Forms cannot set headers at all, and a
#      fetch() that sets one forces a preflight, which fails: no CORS headers
#      are served. This alone blocks every cross-site write.
#   2. Origin/Referer must resolve to a loopback host when present. Also stops
#      a DNS-rebinding origin from writing, since its host is not loopback.
# Absent Origin AND Referer means no browser context (curl, a script): those
# still have to send the header, so the check is not weakened.
CSRF_HEADER = "X-Market-Zones"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}
# Served under a name, the browser sends that name as Origin, and refusing it
# would refuse every legitimate write. The set stays CLOSED: one more origin,
# not "any origin" — a form on another site is still rejected, which is the
# only thing this gate was ever for.
ALLOWED_ORIGIN_HOSTS = LOOPBACK_HOSTS | ({PUBLIC_HOST} if PUBLIC_HOST else set())


def _origin_is_local(req) -> bool:
    """True unless Origin/Referer says the request came from another site."""
    for header in ("Origin", "Referer"):
        value = req.headers.get(header)
        if not value:
            continue
        try:
            host = urllib.parse.urlsplit(value).hostname
        except ValueError:
            return False
        return host in ALLOWED_ORIGIN_HOSTS
    return True                       # no browser context to judge


@app.errorhandler(413)
def _too_large(_e):
    """Werkzeug aborts the request as soon as the body passes the limit, so the
    oversized data is never read into memory. Answer in the shape the client
    already parses instead of an HTML error page."""
    return jsonify({"error": f"El archivo supera el límite de {MAX_UPLOAD_MB} MB."}), 413


@app.before_request
def _csrf_guard():
    """Gate every state-changing request. Registered globally rather than as a
    per-route decorator so a new mutating endpoint is protected by default —
    forgetting the decorator is exactly how this class of hole reappears."""
    if request.method in SAFE_METHODS:
        return None
    if not _origin_is_local(request):
        return jsonify({"error": "Petición rechazada: origen externo."}), 403
    if request.headers.get(CSRF_HEADER) != "1":
        return jsonify({"error": "Petición rechazada: falta la cabecera "
                                 f"{CSRF_HEADER}."}), 403
    return None


# ── Security headers ──────────────────────────────────────────────────────
# The pages build most of their HTML with innerHTML from API data. A strict
# Content-Security-Policy makes anything that slipped through unescaped inert:
# only this app's script files and inline scripts carrying the response's nonce
# run. Third-party static pages (/abraham) are not ours to rewrite, so they get
# the rules that cannot break them: no framing, no plugins, no <base>.
FRAME_RULES = ["object-src 'none'", "base-uri 'none'", "frame-ancestors 'none'"]


def csp_nonce() -> str:
    if "csp_nonce" not in g:
        g.csp_nonce = secrets.token_urlsafe(18)
    return g.csp_nonce


app.jinja_env.globals["csp_nonce"] = csp_nonce


def _csp() -> str:
    if request.path.startswith("/abraham"):
        return "; ".join(FRAME_RULES)
    return "; ".join([
        "default-src 'self'",
        f"script-src 'self' 'nonce-{csp_nonce()}'",
        "style-src 'self' 'unsafe-inline'",  # style="" built by the scripts
        "img-src 'self' data:",
        "connect-src 'self'",
        "form-action 'self'",
        *FRAME_RULES,
    ])


@app.after_request
def _security_headers(resp):
    resp.headers["Content-Security-Policy"] = _csp()
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "same-origin"  # no-referrer would send Origin: null on POST
    return resp


# ── Compression ───────────────────────────────────────────────────────────
# Through the SSH tunnel nothing sits in front of waitress, so pages and static
# files are gzipped here. The API already sends pre-gzipped bytes (Content-
# Encoding set), and those are left alone. Static files never change under the
# same ETag, so their gzip is kept and served again without recompressing.
COMPRESSIBLE = ("text/html", "text/css", "text/javascript", "application/javascript",
                "application/json", "image/svg+xml")
GZIP_MIN_BYTES = 1024
_gz_static: dict[tuple[str, str], bytes] = {}
_gz_static_lock = threading.Lock()


@app.after_request
def _compress(resp):
    if (resp.status_code != 200 or "Content-Encoding" in resp.headers
            or resp.mimetype not in COMPRESSIBLE or (resp.is_streamed and not resp.direct_passthrough)
            or "gzip" not in request.headers.get("Accept-Encoding", "")):
        return resp
    resp.vary.add("Accept-Encoding")
    etag, weak = resp.get_etag()
    key = (request.path, etag) if etag else None
    with _gz_static_lock:
        gz = _gz_static.get(key) if key else None
    if gz is None:
        resp.direct_passthrough = False
        raw = resp.get_data()
        if len(raw) < GZIP_MIN_BYTES:
            return resp
        gz = gzip.compress(raw, 6)
        if key:
            with _gz_static_lock:
                if len(_gz_static) >= CACHE_MAX:
                    _gz_static.pop(next(iter(_gz_static)))
                _gz_static[key] = gz
    resp.set_data(gz)
    resp.headers["Content-Encoding"] = "gzip"
    if etag:
        resp.set_etag(etag + "-gz", weak=weak)
        # send_file judged If-None-Match against the plain ETag; judge it again
        # against the gzip one so a browser revalidating its copy gets a 304.
        resp.make_conditional(request)
    return resp


# ── La cartera no se sirve a ciegas ───────────────────────────────────────
# Esta aplicación no autentica a nadie, y nunca ha hecho falta: el aislamiento
# es el loopback más un túnel SSH. `PUBLIC_HOST` es la única variable que rompe
# esa premisa — abre el panel a un nombre servido por un proxy — y el bloque que
# la define da por supuesto "un proxy que mapea un login". Ese proxy vive fuera
# de este repositorio, así que aquí dentro no hay forma de comprobar que exista.
#
# Lo que sí se puede hacer es negarse a servir el libro de movimientos a quien
# nunca ha declarado que hay un login delante. No es autenticación y no pretende
# serlo: cierra el fallo de CONFIGURACIÓN —poner PUBLIC_HOST sin caer en que la
# cartera queda colgada de él— y no al atacante que ya haya atravesado el proxy.
# Esa distinción importa; no vale confundir un cerrojo con una cerradura.
#
# Falla CERRADO. El resto del panel (zonas, régimen, screener) son precios
# públicos y siguen sirviéndose: lo único que se retira es el dato de alguien.
CARTERA_BEHIND_AUTH = (os.environ.get("CARTERA_BEHIND_AUTH") or "").strip() == "1"
CARTERA_PATHS = ("/cartera", "/api/cartera")
_CARTERA_LOCKED_MSG = (
    "La cartera no se sirve bajo un nombre público sin declarar que hay "
    "autenticación delante. Si este panel está detrás de un proxy que exige "
    "login, arranca el servicio con CARTERA_BEHIND_AUTH=1. Si no lo está, no "
    "pongas PUBLIC_HOST: en loopback la cartera funciona sin nada de esto.")


def _is_cartera_path(path: str) -> bool:
    """Comparación por segmento, no por prefijo de texto.

    `startswith("/api/cartera")` daría por cubierta `/api/carteras-publicas` —
    o al revés, dejaría fuera una ruta nueva por un guion. El límite es la
    barra o el final de la cadena.
    """
    return any(path == p or path.startswith(p + "/") for p in CARTERA_PATHS)


@app.before_request
def _cartera_guard():
    """Registrado global, no como decorador por ruta, por la misma razón que el
    de CSRF: una ruta nueva bajo /api/cartera nace protegida. Olvidar el
    decorador es exactamente como reaparece este agujero."""
    if not PUBLIC_HOST or CARTERA_BEHIND_AUTH:
        return None
    if not _is_cartera_path(request.path):
        return None
    if request.path.startswith("/api/"):
        return jsonify({"error": _CARTERA_LOCKED_MSG}), 403
    # La página la abre una persona con un navegador: se le contesta en HTML,
    # igual que el manejador del 413 contesta en la forma que el cliente ya
    # sabe leer.
    return Response(
        "<!doctype html><meta charset=utf-8><title>Cartera no disponible</title>"
        "<p style='font:16px/1.6 system-ui;max-width:38em;margin:4em auto;padding:0 1em'>"
        + html.escape(_CARTERA_LOCKED_MSG) + "</p>",
        status=403, mimetype="text/html; charset=utf-8")


@app.template_global()
def asset(path: str) -> str:
    """`/static/<path>?v=<mtime>` — the URL changes exactly when the file does.

    Edit a file and every page picks it up on the next load; leave it alone and
    the browser never asks again. Resolved once per process: these files do not
    change under a running service.
    """
    v = _ASSET_V.get(path)
    if v is None:
        full = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", path)
        try:
            v = str(int(os.path.getmtime(full)))
        except OSError:
            v = "0"
        _ASSET_V[path] = v
    return f"/static/{path}?v={v}"


def _bytes_response(raw: bytes, gz: bytes, max_age: int = API_MAX_AGE) -> Response:
    """Serve pre-encoded bytes, picking the form the client accepts.

    The Cache-Control header is what makes moving BETWEEN pages feel instant:
    each page is a full document load, so without it every navigation re-fetches
    payloads the browser already has and the server would hand back unchanged.
    """
    if "gzip" in request.headers.get("Accept-Encoding", ""):
        resp = Response(gz, mimetype="application/json")
        resp.headers["Content-Encoding"] = "gzip"
        resp.headers["Vary"] = "Accept-Encoding"
    else:
        resp = Response(raw, mimetype="application/json")
    resp.headers["Cache-Control"] = f"private, max-age={max_age}"
    return resp


def _json_response(payload, max_age: int = API_MAX_AGE) -> Response:
    """Encode and serve a payload that is not worth caching (portfolio views)."""
    raw = json.dumps(payload, separators=(",", ":")).encode()
    return _bytes_response(raw, gzip.compress(raw, 6), max_age)


def _prefetch(fn, keys, workers: int = 8) -> None:
    """Warm a per-symbol cache concurrently.

    The portfolio views ask Yahoo for one instrument at a time, so their latency
    was the SUM of every quote and every price series. The callers below stay
    sequential and simply find the caches already populated — no change to the
    arithmetic, only to when the waiting happens.
    """
    keys = [k for k in dict.fromkeys(keys) if k]
    if len(keys) < 2:
        for k in keys:
            try:
                fn(k)
            except Exception:
                pass
        return
    with ThreadPoolExecutor(max_workers=min(workers, len(keys))) as ex:
        for fut in as_completed([ex.submit(fn, k) for k in keys]):
            try:
                fut.result()
            except Exception:
                pass                      # a failure is handled by the caller


def _epoch_ms(s):
    """Datetime Series -> epoch MILLISECONDS, whatever resolution pandas chose.

    `astype("int64")` returns the raw count in the column's OWN unit, and
    `fetch_daily` yields `datetime64[s, UTC]`, not `[ns]` — so a fixed `// 10**6`
    silently divided seconds by a million and produced 1083 instead of
    1083677400000. Normalize the unit first, then the conversion is exact.
    """
    return pd.to_datetime(s, utc=True).dt.as_unit("ms").astype("int64").to_numpy()


def _clean(x) -> float | None:
    """NaN/inf -> None so the JSON is valid."""
    try:
        f = float(x)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _r(x, n: int) -> float | None:
    """Clean + round — trims the payload (fewer decimals = smaller JSON)."""
    v = _clean(x)
    return None if v is None else round(v, n)


def _build(symbol: str, vol_w: float, tf: str = "daily") -> dict:
    df = fetch_daily(symbol, years=YEARS)
    # El nombre se lee AQUÍ, del meta que vino con este mismo frame, y antes de
    # transformarlo: `attrs` no sobrevive garantizado a un resample.
    name = _name_from_meta(df.attrs.get("meta"))
    # Continuous futures report rollover-contaminated volume -> drop it so the
    # conviction layer falls back to volatility only for these.
    if symbol.upper().endswith("=F"):
        df = df.drop(columns=["volume"], errors="ignore")
    # Weekly re-scores the SAME asset on W-SUN bars with weekly-horizon windows;
    # daily is untouched (windows=None -> DAILY, byte-identical to before).
    if tf == "weekly":
        df = to_weekly(df)
        frame, s = analyze(df, vol_weight=vol_w, windows=WEEKLY)
    else:
        frame, s = analyze(df, vol_weight=vol_w)

    # Vectorized: `iterrows()` rebuilds a Series per row and dominated this
    # function (~400 ms of a 470 ms build). Pull columns once as numpy, round
    # once, and zip. Same output, same order.
    fin = frame["score"].notna().to_numpy()
    sub = frame.loc[fin]
    ts = _epoch_ms(sub["date"])
    def col(name, nd):
        return [None if not math.isfinite(v) else round(float(v), nd)
                for v in sub[name].to_numpy(dtype=float)]
    close, score = col("close", 2), col("score", 2)
    stretch, rsi = col("stretch", 1), col("rsi", 1)
    dd, td = col("drawdown", 1), col("trend_dev", 1)
    vol, climax = col("volatility", 1), col("climax", 0)
    zone = sub["zone_name"].tolist()
    series = [
        {"t": int(t), "close": c, "score": s, "zone": z, "stretch": st, "rsi": rs,
         "drawdown": d, "trend_dev": e, "volatility": v,
         "climax": x}     # client derives conviction from this
        for t, c, s, z, st, rs, d, e, v, x in
        zip(ts, close, score, zone, stretch, rsi, dd, td, vol, climax, strict=True)
    ]

    # De paso, y sin coste: la cartera preguntará por esta misma zona.
    # Sólo la diaria con el peso por defecto, que es la lectura canónica —
    # guardar aquí una semanal o una con el peso movido en el tuner haría que
    # la tabla de posiciones enseñase la zona de OTRO modelo.
    if tf == "daily" and abs(vol_w - VOL_W_DEFAULT) < 1e-9:
        _zone_put(symbol, s)

    return {
        "symbol": symbol,
        "name": name,
        "as_of": str(s.date.date()),
        "model": s.model,
        "vol_w": vol_w,
        "tf": tf,
        # Every point below is normalized against its own past only, so a past
        # date shows what the index said THAT day and never moves afterwards.
        "causal": True,
        "series": series,
        "summary": {
            "zone": s.zone_name,
            "score": _r(s.score, 2),
            "close": _r(s.close, 2),
            "dwell": s.dwell,
            "verdict": s.verdict,
            "date": str(s.date.date()),
            "stretch": _r(s.stretch, 1),
            "rsi": _r(s.rsi, 1),
            "drawdown": _r(s.drawdown, 1),
            "trend_dev": _r(s.trend_dev, 1),
            "volatility": _r(s.volatility, 1),
            "climax": _r(s.climax, 0),
            "vol_pct": _r(s.vol_pct, 0),
            "volu_pct": _r(s.volu_pct, 0),
        },
    }


# Sólo el veredicto de hoy, sin la serie. La cartera necesita la zona de diez
# instrumentos a la vez y decodificar diez payloads de 25 años para leer una
# palabra de cada uno cuesta más que volver a calcularla. `_build` la deja aquí
# de paso, así que un activo que ya se miró en el gráfico sale gratis.
_zone_cache: dict[str, tuple[float, dict]] = {}


def _zone_put(symbol: str, s) -> dict:
    z = {"zone": s.zone_name, "score": _r(s.score, 2), "dwell": s.dwell,
         "close": _r(s.close, 2), "model": s.model, "date": str(s.date.date())}
    _cache_put(_zone_cache, symbol.upper().strip(), (time.time(), z), cap=CACHE_MAX)
    return z


def _zone_of(symbol: str) -> dict:
    """Zona de HOY para un símbolo. Lanza lo que lance el motor."""
    sym = symbol.upper().strip()
    hit = _zone_cache.get(sym)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    safe_symbol(sym)
    df = fetch_daily(sym, years=YEARS)
    if sym.endswith("=F"):
        df = df.drop(columns=["volume"], errors="ignore")
    _frame, s = analyze(df)
    return _zone_put(sym, s)


def _get(symbol: str, vol_w: float = VOL_W_DEFAULT, tf: str = "daily",
         limited: bool = False):
    """Encoded zones payload. Weight AND timeframe are part of the cache identity
    so daily and weekly never collide."""
    symbol = symbol.upper().strip()
    return _encoded(f"zones|{symbol}|{vol_w:.3f}|{tf}",
                    lambda: _build(symbol, vol_w, tf), limited)


def _get_regime(symbol: str, light: bool, limited: bool = False):
    """Encoded regime payload, full or light.

    The two variants are separate cache entries so the light one — what the
    multi-asset pages fan out over — is a 2 KB lookup with no filtering work.
    The regime module's own dict cache holds the intermediate payload just long
    enough for the sibling variant to reuse it.
    """
    symbol = symbol.upper().strip()

    def build():
        p = regime_get(symbol)
        return {k: v for k, v in p.items() if k not in _HEAVY_KEYS} if light else p
    return _encoded(f"regime|{'L' if light else 'F'}|{symbol}", build, limited)


def _build_target(symbol: str, vol_w: float, tf: str = "daily") -> dict:
    """Target-price block: the price at which the index would READ each extreme
    zone, three ways. Kept on its own endpoint because the inversion re-runs the
    engine dozens of times (seconds on a 25-year history) and must never make the
    main chart wait for it. `target` is null when the history is too short.

    Weekly inverts the SAME engine on W-SUN bars with weekly windows, so the
    levels match the weekly chart; daily is untouched (windows=None -> DAILY)."""
    df = fetch_daily(symbol, years=YEARS)
    if symbol.upper().endswith("=F"):
        df = df.drop(columns=["volume"], errors="ignore")
    if tf == "weekly":
        df = to_weekly(df)
        target = _compute_target(df, symbol, vol_w, windows=WEEKLY)
    else:
        target = _compute_target(df, symbol, vol_w)
    return {"symbol": symbol, "vol_w": vol_w, "tf": tf, "target": target}


def _get_target(symbol: str, vol_w: float = VOL_W_DEFAULT, tf: str = "daily",
                limited: bool = False):
    symbol = symbol.upper().strip()
    return _encoded(f"target|{symbol}|{vol_w:.3f}|{tf}",
                    lambda: _build_target(symbol, vol_w, tf), limited)


@app.route("/")
def index():
    return render_template("index.html", curated=CURATED, default="NLR")


# ── Exchange crypto symbols -> Yahoo ──────────────────────────────────────
# Binance / Bitget / KuCoin write a pair glued together and quoted in a
# stablecoin — ETHUSDT, SOL-USDT, BTC/USDC. Yahoo quotes the same coin as
# BASE-USD (ETH-USD) and 404s on the exchange shape, which is why "ethusdt"
# returned nothing. Translate the pair to Yahoo's form. A deterministic strip
# beats Yahoo's own search here: its crypto ranking surfaces impostors first
# (searching "ondo" returns four tokenized-stock look-alikes before ONDO-USD).
# USDT is listed before USD so "ETHUSDT" strips the four-letter quote, not "USD".
_QUOTE_CCYS = ("USDT", "USDC", "FDUSD", "BUSD", "TUSD", "USDD", "DAI", "USD")


def _crypto_to_yahoo(symbol: str) -> str:
    """ETHUSDT / ETH-USDT / ETH/USDT / ETHUSD -> ETH-USD. Left untouched when the
    symbol is not an exchange crypto pair (stocks, ETFs, forex, ISIN lines)."""
    s = str(symbol or "").strip().upper()
    if not s or "=" in s or "." in s:          # forex (EURUSD=X) and ISIN lines
        return s
    core = s.replace("/", "-")
    for suf in ("-PERP", "-SWAP", "-SPOT", "PERP"):   # drop a perpetual/spot marker
        if core.endswith(suf):
            core = core[: -len(suf)]
            break
    if "-" in core:                            # BASE-QUOTE already split
        base, _, quote = core.rpartition("-")
        return f"{base}-USD" if base and quote in _QUOTE_CCYS else s
    for q in _QUOTE_CCYS:                       # glued form: ETHUSDT
        if core.endswith(q) and len(core) > len(q):
            return f"{core[:-len(q)]}-USD"
    return s


@app.route("/api/zones")
def api_zones():
    symbol = _crypto_to_yahoo(request.args.get("symbol", "NLR"))
    try:
        vol_w = float(request.args.get("vol_w", VOL_W_DEFAULT))
    except (TypeError, ValueError):
        vol_w = VOL_W_DEFAULT
    vol_w = max(0.0, min(0.40, vol_w))
    tf = request.args.get("tf", "daily")
    if tf not in ("daily", "weekly"):            # unknown -> daily, never trust input
        tf = "daily"
    # Validate BEFORE the rate limiter. A rejected symbol costs nothing to
    # answer, and every invalid one is a distinct cache key — so charging for
    # it would let garbage input drain the budget that legitimate lookups need.
    try:
        safe_symbol(symbol)
    except BadSymbol as e:
        return jsonify({"error": str(e)}), 400
    try:
        raw, gz = _get(symbol, vol_w, tf, limited=True)
    except TooBusy:
        return _busy()
    except BadSymbol as e:  # not a ticker shape -> the caller's mistake
        return jsonify({"error": str(e)}), 400
    except NoHistory as e:  # priceable but not chartable -> say exactly that
        return jsonify({"error": str(e)}), 422
    except Exception as e:  # bad ticker / Yahoo hiccup -> readable error
        return jsonify({"error": f"No pude cargar '{symbol}': {e}"}), 502
    return _bytes_response(raw, gz)


@app.route("/api/target")
def api_target():
    symbol = _crypto_to_yahoo(request.args.get("symbol", "NLR"))
    try:
        vol_w = float(request.args.get("vol_w", VOL_W_DEFAULT))
    except (TypeError, ValueError):
        vol_w = VOL_W_DEFAULT
    vol_w = max(0.0, min(0.40, vol_w))
    tf = request.args.get("tf", "daily")
    if tf not in ("daily", "weekly"):
        tf = "daily"
    try:
        safe_symbol(symbol)                       # validate before charging
    except BadSymbol as e:
        return jsonify({"error": str(e)}), 400
    try:
        raw, gz = _get_target(symbol, vol_w, tf, limited=True)
    except TooBusy:
        return _busy()
    except BadSymbol as e:
        return jsonify({"error": str(e)}), 400
    except NoHistory as e:
        return jsonify({"error": str(e)}), 422
    except Exception as e:
        return jsonify({"error": f"No pude calcular objetivo de '{symbol}': {e}"}), 502
    return _bytes_response(raw, gz)


@app.route("/regime")
def regime_page():
    return render_template("regime.html", curated=REGIME_CURATED, default="SPY")


@app.route("/screener")
def screener_page():
    return render_template("screener.html", curated=REGIME_CURATED)


@app.route("/comite")
def comite_page():
    return render_template("comite.html", curated=REGIME_CURATED)


@app.route("/validation")
def validation_report():
    """Serve the static P5 scientific validation report (generated offline by
    validation/run.py + report.py). Read-only document, not a dashboard."""
    import os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "validation", "report.html")
    if not os.path.exists(path):
        return Response("Informe no generado aún. Ejecuta validation/run.py y validation/report.py.",
                        mimetype="text/plain"), 404
    with open(path, encoding="utf-8") as f:
        return Response(f.read(), mimetype="text/html")


# The per-date arrays are ~97% of a regime payload and the multi-asset pages
# (screener, comité) never read them: they fan out over the whole curated list,
# so shipping the full document 24 times moved ~11 MB to render a table.
_HEAVY_KEYS = ("series", "phase")


@app.route("/api/regime")
def api_regime():
    symbol = _crypto_to_yahoo(request.args.get("symbol", "SPY"))
    try:                                 # see api_zones: validate before charging
        safe_symbol(symbol)
    except BadSymbol as e:
        return jsonify({"error": str(e)}), 400
    try:
        raw, gz = _get_regime(symbol, request.args.get("view") == "light", limited=True)
    except TooBusy:
        return _busy()
    except Exception as e:
        return jsonify({"error": f"No pude cargar '{symbol}': {e}"}), 502
    return _bytes_response(raw, gz)


# ─────────────────────────────────────────────────────────────────────────
# Cartera — libro de movimientos (compras/ventas) con importación CSV/Excel.
# Almacenamiento propio en SQLite; no toca el motor ni el resto de paneles.
# ─────────────────────────────────────────────────────────────────────────
# The portfolio file is the ONLY per-person state, so it is also the whole
# isolation boundary: two instances that point at different files cannot see
# each other's book, with no per-request filtering to get wrong. Anchored to
# this directory when unset, which is where the original instance keeps it.
CARTERA_DB = os.environ.get("CARTERA_DB") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "cartera.db")
_price_cache: dict[str, tuple[float, float | None]] = {}


def _backup_dir() -> str:
    """Dónde cae una copia de ESTA cartera: junto a la base, no al proyecto.

    `CARTERA_DB` es la única frontera entre instancias. Si apunta a otro libro —otra
    instancia, el temporal de una suite— su copia no puede ir a la carpeta de
    copias de éste: allí se mezclarían dos libros y la rotación (`keep=14`,
    diaria) empujaría fuera las copias buenas por las de un tercero. La
    rotación no se puede deshacer, así que el destino se deriva, no se elige.
    """
    import backup_cartera as _bk  # una sola definición de la regla
    return _bk._dir_for(CARTERA_DB)


def _cartera_conn():
    c = sqlite3.connect(CARTERA_DB)
    # SQLite creates the file with 0644 minus umask, so on a shared host every
    # local account could read the portfolio. Tighten on each connect rather
    # than only at creation: it also repairs a file that already exists, and
    # covers the -wal/-shm sidecars SQLite makes on its own.
    for path in (CARTERA_DB, CARTERA_DB + "-wal", CARTERA_DB + "-shm"):
        try:
            if os.path.exists(path) and (os.stat(path).st_mode & 0o077):
                os.chmod(path, 0o600)
        except OSError:
            pass                          # not fatal: never block the request
    c.execute("""CREATE TABLE IF NOT EXISTS movements(
        id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, ticker TEXT, side TEXT,
        quantity REAL, price REAL, fee REAL, note TEXT,
        created TEXT DEFAULT CURRENT_TIMESTAMP)""")
    # migration: display name (funds have opaque 0P... symbols) + instrument type
    have = {r[1] for r in c.execute("PRAGMA table_info(movements)")}
    if "name" not in have:
        c.execute("ALTER TABLE movements ADD COLUMN name TEXT")
    if "kind" not in have:
        c.execute("ALTER TABLE movements ADD COLUMN kind TEXT")
    # Identificador de origen para las operaciones importadas de OKX. El índice
    # único es lo que hace idempotente la sincronización: repetirla no duplica.
    # NULL no choca con NULL en SQLite, así que los movimientos manuales siguen
    # sin conflictos. Se crea en cada conexión (IF NOT EXISTS), como el resto.
    if "source_id" not in have:
        c.execute("ALTER TABLE movements ADD COLUMN source_id TEXT")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS movements_source_id "
              "ON movements(source_id)")
    # Desglose del dividendo (fase F3 de docs/PLAN_FISCALIDAD.md): país de
    # origen (ISO alfa-2), retención en origen y retención española, en la
    # divisa del valor. Migración SOLO ADITIVA: lo ya apuntado queda en NULL y
    # no se reescribe ninguna fila, así que no hace falta copia de seguridad
    # (la copia protege de una reescritura; añadir una columna NULL no pierde
    # nada). En lo viejo `fee` sigue siendo la retención total sin desglosar.
    for col, tipo in (("div_pais", "TEXT"), ("ret_origen", "REAL"), ("ret_es", "REAL")):
        if col not in have:
            c.execute(f"ALTER TABLE movements ADD COLUMN {col} {tipo}")
    # Enlace de las dos patas de un traspaso entre IIC (fase F4). Igual de
    # aditiva: NULL en todo lo anterior, que no es ningún traspaso.
    if "traspaso_id" not in have:
        c.execute("ALTER TABLE movements ADD COLUMN traspaso_id TEXT")
    # Cuenta Financia Europa (F7, art. 95 ter): 'CAIFE' marca un valor
    # adquirido, transmitido o cobrado DENTRO de la cuenta. Aditiva: NULL en
    # todo lo anterior, que es de fuera.
    if "cuenta" not in have:
        c.execute("ALTER TABLE movements ADD COLUMN cuenta TEXT")
    # El TER no lo publica el endpoint de cotizaciones que usa este panel, y no
    # se inventa: lo escribe quien tiene el folleto delante. Tabla aparte y no
    # una columna en `movements` porque es una propiedad del INSTRUMENTO, no de
    # la operación: si viviera en el movimiento, dos compras del mismo fondo
    # podrían declarar comisiones distintas y la cartera no sabría cuál creer.
    c.execute("""CREATE TABLE IF NOT EXISTS instrument_meta(
        ticker TEXT PRIMARY KEY, ter REAL)""")
    meta = {r[1] for r in c.execute("PRAGMA table_info(instrument_meta)")}
    if "target" not in meta:
        c.execute("ALTER TABLE instrument_meta ADD COLUMN target REAL")
    # De dónde salió el TER y cuándo. Un número sin procedencia envejece sin
    # avisar: dentro de dos años nadie sabrá si sigue vigente ni de qué ficha
    # se copió, y el coste anual de la cartera se calculará sobre un dato que
    # puede llevar mucho tiempo siendo falso.
    if "ter_source" not in meta:
        c.execute("ALTER TABLE instrument_meta ADD COLUMN ter_source TEXT")
    if "ter_date" not in meta:
        c.execute("ALTER TABLE instrument_meta ADD COLUMN ter_date TEXT")
    # El plan de quien invierte: una fila, porque es una cartera. `id=1` fijo y
    # no autoincremental — un plan nuevo SUSTITUYE al anterior, y una tabla que
    # acumula planes viejos obliga a decidir cuál vale cada vez que se lee.
    # Splits ya resueltos. Sin esto no hay forma de dejar de avisar: el programa
    # NO puede saber si una cantidad del libro está en la escala vieja o en la
    # nueva —«10 títulos» es el mismo número a los dos lados—, así que la única
    # manera de cerrar el aviso es que alguien lo cierre.
    # Ejecuciones de futuros de OKX, tal cual llegan: OKX solo da 3 meses de
    # historial y el desglose de un DCA más largo se perdería sin esta copia.
    c.execute("""CREATE TABLE IF NOT EXISTS futures_fills(
        inst_id TEXT, trade_id TEXT, ts INTEGER, raw TEXT,
        PRIMARY KEY (inst_id, trade_id))""")
    c.execute("""CREATE TABLE IF NOT EXISTS split_ack(
        ticker TEXT, split_date TEXT, action TEXT, ts TEXT DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (ticker, split_date))""")
    c.execute("""CREATE TABLE IF NOT EXISTS portfolio_goal(
        id INTEGER PRIMARY KEY CHECK (id = 1),
        capital REAL, horizon_years REAL, monthly REAL)""")
    goal_cols = {r[1] for r in c.execute("PRAGMA table_info(portfolio_goal)")}
    # Minusvalías pendientes de compensar de ejercicios anteriores. Se guardan
    # porque el simulador fiscal las necesita en CADA simulación, y volver a
    # teclearlas cada vez garantiza que un día se teclee otra cifra distinta.
    if "pending_losses" not in goal_cols:
        c.execute("ALTER TABLE portfolio_goal ADD COLUMN pending_losses REAL")
    # Saldos negativos pendientes de compensar (art. 49.2 LIRPF), uno por AÑO DE
    # ORIGEN y por CAJÓN, porque cada uno caduca a los cuatro años de su origen
    # y se compensa con su propia regla. Sustituye al número único de
    # `portfolio_goal.pending_losses`, que no sabía ni de qué año venía ni
    # cuándo caducaba. `ano_origen` NULL es «sin año»: lo que había antes de la
    # tabla, mientras nadie diga de qué ejercicio sale. `importe` es la cuantía
    # del saldo negativo, en positivo.
    c.execute("""CREATE TABLE IF NOT EXISTS irpf_saldos_pendientes(
        id INTEGER PRIMARY KEY AUTOINCREMENT, ano_origen INTEGER,
        cajon TEXT NOT NULL CHECK (cajon IN ('ganancias','rendimientos')),
        importe REAL NOT NULL CHECK (importe > 0),
        origen TEXT NOT NULL DEFAULT 'manual', nota TEXT,
        created TEXT DEFAULT CURRENT_TIMESTAMP)""")
    # Modelos 720/721 (fase F6). Dónde está custodiado cada valor: el libro no
    # guarda el bróker, y es lo que decide si un valor está «situado en el
    # extranjero» (RGAT arts. 42 ter y 42 quater). `clave` es el ticker, o
    # `custodio:<nombre>` para las monedas virtuales (p. ej. `custodio:OKX`).
    # Tabla aparte y aditiva: no reescribe nada de lo guardado.
    c.execute("""CREATE TABLE IF NOT EXISTS irpf_entidades(
        clave TEXT PRIMARY KEY, entidad TEXT, pais TEXT)""")
    # El valor que determinó cada declaración presentada, por año, modelo y
    # bloque: la regla de los 20.000 € de los años siguientes compara con él, y
    # el libro no puede saber qué se presentó.
    # Aportaciones y disposiciones de la Cuenta Financia Europa (F7). Son
    # dinero, no títulos, y la disposición lleva el valor liquidativo del día
    # (art. 95 ter.3): por eso no son movimientos (ver `cartera.irpf.cuenta_fe`).
    c.execute("""CREATE TABLE IF NOT EXISTS irpf_cuenta_fe(
        id INTEGER PRIMARY KEY AUTOINCREMENT, fecha TEXT NOT NULL, tipo TEXT NOT NULL,
        importe REAL NOT NULL, valor_liquidativo REAL, nota TEXT,
        created TEXT DEFAULT CURRENT_TIMESTAMP)""")
    c.execute("""CREATE TABLE IF NOT EXISTS irpf_720_declarado(
        ano INTEGER NOT NULL, modelo TEXT NOT NULL, bloque TEXT NOT NULL,
        valor REAL NOT NULL, PRIMARY KEY (ano, modelo, bloque))""")
    # Migraciones de DATOS ya hechas. Hace falta una marca aparte porque el
    # estado de las tablas no basta para saberlo: si alguien borra el saldo
    # migrado, la tabla vuelve a estar vacía y la migración lo resucitaría.
    c.execute("""CREATE TABLE IF NOT EXISTS data_migrations(
        nombre TEXT PRIMARY KEY, ts TEXT DEFAULT CURRENT_TIMESTAMP)""")
    # El libro guarda lo que teclea la persona, y «BITCOIN EUR» se apuntó como
    # ticker porque no había nada que lo tradujese: no es un símbolo de Yahoo,
    # no tiene divisa y la posición se caía de todos los totales. Ahora esa
    # traducción ocurre EN LA ENTRADA (`SYMBOL_ALIASES`), pero las filas viejas
    # siguen en el fichero —y una copia de seguridad restaurada las trae igual,
    # por eso vive aquí, con las demás migraciones, y no en un script suelto que
    # habría que acordarse de correr.
    #
    # Se comprueba ANTES de tocar nada, para que el camino común —una cartera
    # sin texto viejo— siga siendo una consulta que no encuentra nada. Y es
    # idempotente: se ejecuta en CADA conexión.
    for viejo, (nuevo, nombre, kind) in SYMBOL_ALIASES.items():
        if not c.execute("SELECT 1 FROM movements WHERE ticker=? LIMIT 1",
                         (viejo,)).fetchone():
            continue
        c.execute("UPDATE movements SET ticker=? WHERE ticker=?", (nuevo, viejo))
        # Sólo las filas sin nombre se completan con el del alias: la que ya
        # tenía uno es la que la persona escribió, y reemplazarla por un nombre
        # de catálogo la cambiaría a sus ojos.
        c.execute("UPDATE movements SET name=?, kind=? WHERE ticker=? "
                  "AND (name IS NULL OR name='')", (nombre, kind, nuevo))
        if c.execute("SELECT 1 FROM instrument_meta WHERE ticker=? LIMIT 1",
                     (viejo,)).fetchone():
            # `instrument_meta` lleva el ticker como clave primaria: renombrar
            # sobre una fila que ya existe en el destino reventaría con una
            # violación de clave. Gana lo que ya estaba en el símbolo bueno.
            if c.execute("SELECT 1 FROM instrument_meta WHERE ticker=? LIMIT 1",
                         (nuevo,)).fetchone():
                c.execute("DELETE FROM instrument_meta WHERE ticker=?", (viejo,))
            else:
                c.execute("UPDATE instrument_meta SET ticker=? WHERE ticker=?",
                          (nuevo, viejo))
    c.commit()
    _migrar_minusvalias_pendientes(c)
    return c


def _migrar_minusvalias_pendientes(c):
    """`portfolio_goal.pending_losses` -> un saldo «sin año» del cajón de
    ganancias, UNA vez, con copia de seguridad antes.

    El número viejo no dice de qué año viene, así que no se reparte entre años:
    se queda como «sin año» y el ejercicio fiscal lo avisa hasta que alguien le
    ponga fecha. La columna vieja NO se borra: una copia restaurada o una
    versión anterior del panel la siguen leyendo.

    Si la copia falla, no se escribe nada: migrar datos guardados sin copia es
    justo lo que no se hace. Y no se reintenta en cada conexión del mismo
    proceso —cada petición abre una, y una copia que falló seguirá fallando—:
    se apunta el libro en `_MIGRACION_SIN_COPIA`, se avisa una vez por stderr y
    se vuelve a intentar al reiniciar el panel.

    Todo va en UNA transacción `BEGIN IMMEDIATE`, con la marca comprobada
    DENTRO: dos conexiones a la vez no pueden pasar las dos el «¿ya está
    migrado?» y escribir el saldo dos veces. Lo normal —ya migrado— es una
    consulta sin bloqueo que no encuentra nada.
    """
    if CARTERA_DB in _MIGRACION_SIN_COPIA:
        return
    sql_marca = "SELECT 1 FROM data_migrations WHERE nombre='pending_losses'"
    if c.execute(sql_marca).fetchone():
        return
    try:
        c.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError:
        return          # otra conexión está escribiendo: la próxima lo verá
    try:
        if c.execute(sql_marca).fetchone():
            return
        row = c.execute("SELECT pending_losses FROM portfolio_goal WHERE id=1").fetchone()
        viejo = float(row[0]) if row and row[0] else 0.0
        if viejo <= 0:
            return
        try:
            import backup_cartera as _bk
            rc = _bk.make_backup(CARTERA_DB, _backup_dir(), quiet=True)
        except Exception as e:
            print(f"migración pending_losses: copia fallida: {e}", file=sys.stderr)
            rc = 1
        if rc == 1:
            _MIGRACION_SIN_COPIA.add(CARTERA_DB)
            print(f"migración pending_losses: sin copia de {CARTERA_DB}, no se migra "
                  "hasta reiniciar el panel", file=sys.stderr)
            return
        c.execute("INSERT INTO irpf_saldos_pendientes(ano_origen, cajon, importe, origen, nota) "
                  "VALUES(NULL, 'ganancias', ?, 'migracion', ?)",
                  (viejo, "minusvalías pendientes del plan, sin año de origen"))
        c.execute("INSERT INTO data_migrations(nombre) VALUES('pending_losses')")
        c.commit()
    finally:
        if c.in_transaction:
            c.rollback()


# Libros cuya copia previa a la migración falló en este proceso: no se reintenta
# en cada conexión (ver `_migrar_minusvalias_pendientes`).
_MIGRACION_SIN_COPIA: set[str] = set()


def _reflejar_minusvalias_del_plan(c, valor):
    """El campo «minusvalías pendientes» del plan escribe el saldo «sin año».

    Así el formulario de siempre sigue funcionando y no hay dos números que
    puedan contradecirse: el plan y el ejercicio leen la misma fila.
    """
    c.execute("DELETE FROM irpf_saldos_pendientes WHERE origen='migracion'")
    if valor:
        c.execute("INSERT INTO irpf_saldos_pendientes(ano_origen, cajon, importe, origen, nota) "
                  "VALUES(NULL, 'ganancias', ?, 'migracion', ?)",
                  (float(valor), "minusvalías pendientes del plan, sin año de origen"))
    c.execute("INSERT OR IGNORE INTO data_migrations(nombre) VALUES('pending_losses')")


def _minusvalias_guardadas(year):
    """Lo que el simulador «si vendo» aplica como minusvalías pendientes.

    Suma los saldos del cajón de ganancias vivos en `year`: los «sin año» y los
    de los cuatro ejercicios anteriores. Es el importe de origen, sin descontar
    lo ya gastado: el simulador no recorre la cadena del arrastre (eso lo hace
    el ejercicio fiscal). Si la migración no pudo hacerse todavía, el número
    viejo del plan sigue mandando.
    """
    with _cartera_conn() as c:
        if not c.execute("SELECT 1 FROM data_migrations "
                         "WHERE nombre='pending_losses'").fetchone():
            row = c.execute("SELECT pending_losses FROM portfolio_goal WHERE id=1").fetchone()
            if row and row[0]:
                return float(row[0])
        (total,) = c.execute(
            "SELECT COALESCE(SUM(importe), 0) FROM irpf_saldos_pendientes "
            "WHERE cajon='ganancias' AND (ano_origen IS NULL OR "
            "(ano_origen < ? AND ano_origen >= ?))", (year, year - 4)).fetchone()
    return float(total)


def _portfolio_goal():
    """El plan declarado, o None. Nunca un plan a cero: no haber decidido un
    objetivo y haberse puesto uno de cero euros no son lo mismo."""
    with _cartera_conn() as c:
        row = c.execute("SELECT capital, horizon_years, monthly, pending_losses "
                        "FROM portfolio_goal WHERE id=1").fetchone()
    if not row or all(v is None for v in row):
        return None
    return {"capital": row[0], "horizon_years": row[1], "monthly": row[2],
            "pending_losses": row[3]}


# ── Búsqueda de instrumentos (ETFs, fondos, acciones) vía Yahoo Finance ──
# El buscador de Yahoo indexa ETFs y fondos europeos y acepta ISIN o nombre;
# devuelve un símbolo que el resto del sistema (precios, gráfica) ya sabe valorar.
_search_cache: dict[str, tuple[float, list]] = {}
_KIND_ES = {"EQUITY": "Acción", "ETF": "ETF", "MUTUALFUND": "Fondo", "INDEX": "Índice",
            "CRYPTOCURRENCY": "Cripto", "CURRENCY": "Divisa", "FUTURE": "Futuro"}

# Traducción de un ticker escrito a MANO a un símbolo de Yahoo. Clave en
# mayúsculas, valor (símbolo, nombre, tipo). Se consulta ANTES de cualquier
# llamada a la red, y tiene que ser así: «BITCOIN EUR» es literalmente el
# rótulo que Yahoo pone a `BTC-EUR`, pero buscarlo devuelve PRIMERO un contrato
# de futuros de microbitcoin —que es lo que más se mueve— y sin este puente la
# posición no tiene divisa, así que se cae de todos los totales del panel, de la
# historia, de la correlación y del mapa.
SYMBOL_ALIASES = {"BITCOIN EUR": ("BTC-EUR", "Bitcoin EUR", "Cripto")}


def _nombre_de_cotizacion(x: dict, sym: str) -> str:
    """El nombre del activo, no su propio código otra vez.

    Para los fondos que Yahoo cotiza a NAV desde Morningstar, `shortname` ES el
    símbolo (`0P000011YA.F`) y el nombre vive sólo en `longname`. Con el orden
    anterior el desplegable enseñaba el código dos veces y el NOMBRE no aparecía
    en ninguna parte de la pantalla: elegirlo apuntaba un movimiento llamado
    `0P000011YA.F`. Sólo se salta `shortname` cuando no dice nada que el símbolo
    ya no diga: para el resto es el más corto, el que se lee en una lista.
    """
    for v in (x.get("shortname"), x.get("longname")):
        v = str(v or "").strip()
        if v and v != sym:
            return v
    return sym


def _busca_en_yahoo(q: str, limit: int, params: str) -> list:
    url = ("https://query2.finance.yahoo.com/v1/finance/search?q="
           + urllib.parse.quote(q)
           + f"&quotesCount={int(limit)}&newsCount=0{params}")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=12) as r:
        return json.load(r).get("quotes", [])


def _yahoo_search(q: str, limit: int = 12) -> list:
    q = (q or "").strip()
    if len(q) < 2:
        return []
    key = q.lower()
    hit = _search_cache.get(key)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    try:
        quotes = _busca_en_yahoo(q, limit, "&lang=es-ES&region=ES")
        if not quotes:
            # `region=ES` descarta las entradas de los fondos que no cotizan en
            # ninguna bolsa española: «BBVA Plan Megatendencia» se queda sin un
            # solo resultado desde España, mientras que el mismo texto sin
            # filtro devuelve el fondo. Sólo se reintentará cuando el filtro no
            # haya dicho nada —lo que ese filtro ordena bien sigue ordenado como
            # él lo ordena—, así que una búsqueda corriente paga UNA petición.
            quotes = _busca_en_yahoo(q, limit, "")
    except Exception:
        return []                                 # transient failure -> do NOT cache
    out = []
    for x in quotes:
        sym = x.get("symbol")
        qt = x.get("quoteType")
        if not sym or qt not in _KIND_ES:
            continue
        out.append({"symbol": sym, "kind": _instrument_kind(sym, _KIND_ES[qt]),
                    "name": _nombre_de_cotizacion(x, sym),
                    "exchange": x.get("exchDisp", "")})
    _cache_put(_search_cache, key, (time.time(), out), cap=256)
    return out


def _resolve_symbol(query: str):
    """ISIN or free text -> (symbol, name, kind). Falls back to the raw query."""
    q = str(query or "").strip()
    if not q:
        return "", "", ""
    # El atajo local, antes que la red: es un hecho conocido, no una búsqueda, y
    # una cartera con bitcoin no puede depender de que Yahoo conteste.
    alias = SYMBOL_ALIASES.get(q.upper())
    if alias:
        return alias
    if _looks_like_isin(q) or " " in q or _looks_like_perf_id(q):
        res = _yahoo_search(q)
        # An ISIN names ONE instrument, so the listing whose symbol is built from
        # that ISIN is that instrument — taken before any preference by type.
        # Searching IE000M7V94E1 also returns NUCL.SW: another currency, another
        # share class of the same strategy. Preferring it by type would book the
        # holding under a second ticker and split the position in two.
        if _looks_like_isin(q):
            want = q.upper()
            for r in res:
                if _symbol_isin(r["symbol"]) == want:
                    return r["symbol"], r["name"], r["kind"]
        # Un identificador de Morningstar nombra UN fondo igual que un ISIN, y es
        # el ÚNICO camino para los que no cotizan: pegar `0P000011YA` sin la plaza
        # tiene que dar el mismo fondo que `0P000011YA.F`, porque los dos son él.
        # Sin esto el formulario se quedaba con el código en mayúsculas y el
        # nombre vacío, y la posición no tenía con qué rotularse en el mapa.
        if _looks_like_perf_id(q):
            want = q.upper()
            for r in res:
                sym = str(r["symbol"] or "").upper()
                if sym == want or sym.startswith(want + "."):
                    return r["symbol"], r["name"], r["kind"]
        # The query may BE the instrument's own name: Yahoo labels BTC-EUR
        # shortname "Bitcoin EUR", and the first hit for "BITCOIN EUR" is a micro
        # futures contract nobody asked for — `res[0]` there would book a
        # derivative where the user keeps their savings. An exact name match is
        # as close to naming ONE instrument as free text gets.
        for r in res:
            if str(r["name"] or "").strip().casefold() == q.casefold():
                return r["symbol"], r["name"], r["kind"]
        # prefer ETF/fund/equity over indices; keep first otherwise
        for pref in ("ETF", "Fondo", "Acción"):
            for r in res:
                if r["kind"] == pref:
                    return r["symbol"], r["name"], r["kind"]
        if res:
            return res[0]["symbol"], res[0]["name"], res[0]["kind"]
    return q.upper(), "", ""


# ── Catálogo europeo de fondos y ETFs (ESMA FIRDS) ────────────────────────
# El buscador de Yahoo de arriba resuelve un ticker que ya sabes; no sirve para
# mirar qué hay. Tiene un tope DURO de siete resultados —comprobado pidiendo 10,
# 25 y 50—, no entiende lenguaje natural y no publica ni domicilio ni política de
# reparto. Sobre siete resultados no se construye un explorador.
#
# El catálogo lo llena `ingest_firds.py` desde el registro oficial de la UE, una
# vez por semana. Aquí sólo se LEE, y en solo-lectura de verdad: una consulta del
# navegador no puede escribir en él ni por accidente.
#
# Si el catálogo no existe todavía, todo esto devuelve vacío y la pantalla cae al
# buscador de Yahoo. Un catálogo sin construir no puede romper el alta manual.
#
# Vive FUERA del directorio del proyecto, y no por orden: el proceso de ingesta
# necesita escribir donde esté, y si eso fuera el directorio del proyecto, el
# sandbox de su unidad tendría que abrir en escritura la carpeta donde está
# cartera.db. Comprobado que `ReadOnlyPaths` anidado dentro de un
# `ReadWritePaths` NO recorta el permiso: la única separación que se sostiene es
# que no compartan carpeta.
CATALOGO_DB = os.environ.get("MZ_CATALOGO_DB") or os.path.join(
    os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"),
    "market-zones", "instruments.db")


def _catalogo_conn():
    """Conexión de sólo lectura, o None si aún no hay catálogo."""
    if not os.path.exists(CATALOGO_DB):
        return None
    try:
        c = sqlite3.connect(f"file:{urllib.parse.quote(CATALOGO_DB)}?mode=ro",
                            uri=True, timeout=2)
        c.row_factory = sqlite3.Row
        return c
    except sqlite3.Error:
        return None


def _catalogo_meta() -> dict:
    """De qué fichero y de qué fecha salen estos datos.

    Va en cada respuesta a propósito. Un catálogo que no dice cuándo se llenó es
    un catálogo en el que hay que confiar a ciegas, y este se queda parado si el
    temporizador semanal falla.
    """
    c = _catalogo_conn()
    if c is None:
        return {}
    try:
        return {r["key"]: r["value"] for r in c.execute("SELECT key,value FROM meta")}
    except sqlite3.Error:
        return {}
    finally:
        c.close()


def _entero(v, por_defecto: int, minimo: int, maximo: int) -> int:
    """Un entero acotado a partir de lo que venga en la URL, sin reventar.

    `int()` a pelo sobre `?limit=abc` levanta un `ValueError` que nadie recoge y
    la ruta contesta un 500. Un parámetro mal escrito no es un fallo del
    servidor: es un parámetro mal escrito, y se trata como si no viniera.
    """
    try:
        n = int(v)
    except (TypeError, ValueError):
        n = por_defecto
    return max(minimo, min(n, maximo))


# FTS5 tiene su propio lenguaje de consulta: comillas, `AND`, `NOT`, `*`, `^`.
# El texto del usuario NO se le pasa tal cual —una comilla suelta es un error de
# sintaxis y `NOT` escrito sin querer cambiaría el sentido de la búsqueda—: se
# parte en palabras y cada una se cita. Lo que se pierde es poder escribir
# operadores; lo que se gana es que nada de lo que se teclee sea un operador.
_FTS_TOKEN = re.compile(r"[0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ&+]+")


def _fts_query(q: str) -> str | None:
    """Texto libre -> consulta FTS5, con la última palabra como prefijo."""
    toks = _FTS_TOKEN.findall(q or "")
    if not toks:
        return None
    toks = toks[:8]                        # ocho palabras ya no acotan más
    # La última va con `*` porque se busca MIENTRAS se escribe: sin eso, «mundi»
    # no encontraría Amundi hasta terminar de teclear la palabra.
    return " AND ".join([*(f'"{t}"' for t in toks[:-1]), f'"{toks[-1]}"*'])


# Los tres tipos que alguien construye una cartera con ellos. El resto —REIT,
# hedge funds, capital riesgo— existen en el catálogo y se encuentran, pero no
# compiten por sitio en la lista corta.
_TIPOS_PRINCIPALES = ("ETF", "Fondo", "ETC")


# Doce y no veinte: el cupo por tipo sale de este número, y con veinte salían
# seis ETF antes del primer fondo, o sea los fondos por debajo del pliegue del
# desplegable. Es el DEFECTO del servidor, no sólo el que manda la pantalla:
# cualquier otro consumidor de la API merece el mismo reparto.
_LIMITE_POR_DEFECTO = 12


def _catalogo_buscar(q: str, kind: str = "", dist: str = "", domicile: str = "",
                     limit: int = _LIMITE_POR_DEFECTO, _sin_cupo: bool = False) -> list:
    """Busca un FONDO, no una línea de cotización.

    El mismo ETF se negocia en muchas plazas —mediana 7, máximo 48 medidos sobre
    el fichero—, y devolverlas por separado sería repetir la misma respuesta
    cuarenta veces. Las plazas van dentro del resultado.

    **Sin filtro de tipo se busca POR TIPO y se juntan los resultados**, en vez de
    coger los mejores del montón. Y no es un capricho: buscando «msci world
    index» sin esto salían cinco ETF y ni un fondo, aunque hubiera fondos que
    encajaban mejor. Sencillamente hay muchos más ETF, y cualquier orden global
    los deja fuera de la pantalla.

    Se probaron tres fórmulas de orden antes de rendirse a esto —lineal por
    plazas, logarítmica, y sólo-en-cotizados— y las tres daban ETF/ETF/ETF/ETF/ETF.
    El problema no era el peso: era que un fondo NUNCA gana un cupo global.

    Dentro de cada tipo, el orden mezcla lo que encaja (`bm25`) con en cuántos
    mercados cotiza. `bm25` a secas premia al documento más corto —aquí, el fondo
    con menos nombres alternativos—, justo al revés de lo que interesa.
    """
    m = _fts_query(q)
    if m is None:
        return []
    # El cupo va ANTES de abrir la conexión porque no la usa: reparte trabajo
    # entre llamadas recursivas y cada una abre y cierra la suya. Abrirla aquí
    # dejaba un descriptor colgando en cada búsqueda sin filtro —medido: 40
    # búsquedas, 40 descriptores— porque esta rama sale por `return` y nunca
    # llegaba al `finally` que cierra, que vive en la consulta de abajo.
    if not kind and not _sin_cupo:
        # Un cupo por tipo. Se pide de más y se recorta al final, para que un
        # tipo sin resultados le ceda su sitio a los demás en vez de perderlo.
        cupo = max(3, _entero(limit, _LIMITE_POR_DEFECTO, 1, 50) // 3)
        out = []
        for t in _TIPOS_PRINCIPALES:
            out += _catalogo_buscar(q, kind=t, dist=dist, domicile=domicile, limit=cupo)
        # La cola es SÓLO para los tipos que no tienen cupo —REIT, hedge funds,
        # capital riesgo—. Dejarla traer más ETF le devolvía el problema: al
        # agrupar, esos ETF de más se ponían delante y empujaban a los fondos
        # fuera del corte. El cupo no sirve de nada si luego se rellena con lo
        # mismo que el cupo estaba limitando.
        vistos = {r["isin"] for r in out}
        for r in _catalogo_buscar(q, kind="", dist=dist, domicile=domicile,
                                  limit=limit, _sin_cupo=True):
            if r["isin"] not in vistos and r["kind"] not in _TIPOS_PRINCIPALES:
                out.append(r)
        # Cada tipo, UNA vez. La cola global vuelve a traer ETF, y sin esto la
        # pantalla pintaba dos veces la cabecera «ETFs» con una de «Fondos» en
        # medio: parece un fallo aunque el orden sea correcto. Ordenación
        # ESTABLE, así que dentro de cada tipo manda el orden que ya traían.
        orden = {t: i for i, t in enumerate(_TIPOS_PRINCIPALES)}
        out.sort(key=lambda r: orden.get(r["kind"], len(orden)))
        return out[:_entero(limit, _LIMITE_POR_DEFECTO, 1, 50)]
    c = _catalogo_conn()
    if c is None:
        return []
    where, args = ["funds_fts MATCH ?"], [m]
    if kind:
        where.append("f.kind = ?"); args.append(kind)
    if dist:
        where.append("f.dist_policy = ?"); args.append(dist)
    if domicile:
        where.append("f.domicile = ?"); args.append(domicile.upper())
    args.append(_entero(limit, _LIMITE_POR_DEFECTO, 1, 50))
    try:
        rows = c.execute(
            "SELECT f.isin,f.name,f.kind,f.dist_policy,f.domicile,f.ccy,"
            "f.n_listings,f.leveraged"
            " FROM funds_fts JOIN funds f ON f.isin = funds_fts.isin"
            f" WHERE {' AND '.join(where)}"
            " ORDER BY bm25(funds_fts) * (1 + f.n_listings/40.0) LIMIT ?",
            args).fetchall()
    except sqlite3.Error:
        return []                          # catálogo a medio construir o corrupto
    finally:
        c.close()
    return [dict(r) for r in rows]


def _catalogo_plazas(isin: str) -> list:
    c = _catalogo_conn()
    if c is None:
        return []
    try:
        return [dict(r) for r in c.execute(
            "SELECT mic, first_trade FROM listings WHERE isin=? ORDER BY mic",
            (isin.upper(),))]
    except sqlite3.Error:
        return []
    finally:
        c.close()


# ── Fondos de gestora directa: consulta EN VIVO, sin copia ────────────────
# El registro de ESMA sólo recoge lo admitido a negociación en algún mercado de
# la UE. Los fondos que se contratan directamente con la gestora —Vanguard,
# Bestinver, Cobas, los de un roboadvisor— no están ahí y no van a estar.
#
# El buscador de Morningstar sí los tiene, y da justo las tres cosas que hacen
# falta: el ISIN, el `PerformanceId` —que es el `0P…` con el que esta aplicación
# ya sabe pedir precios— y los gastos corrientes, que el registro de la UE no
# publica. El universo `FOESP$$ALL` son los fondos registrados para su venta en
# España: 49.679 medidos el 2026-08-24.
#
# **Se consulta, no se copia.** Una petición cuando el catálogo local no
# encuentra ningún fondo, y nada se guarda: la clave con la que responde es la
# que Morningstar incrusta en sus buscadores públicos, y bajarse su base entera
# sería otro uso distinto del que está expuesto. Decisión del dueño del panel,
# tomada a propósito.
MS_URL = "https://lt.morningstar.com/api/rest.svc/klr5zyak8x/security/screener"
MS_UNIVERSO = "FOESP$$ALL"          # registrados para su venta en España
MS_CAMPOS = "SecId|Name|isin|PerformanceId|OngoingCharge|categoryName"
_ms_cache: dict[str, tuple[float, list]] = {}


def _morningstar_buscar(q: str, limit: int = 8) -> list:
    """Fondos de gestora directa, preguntados en el momento.

    Falla en silencio a propósito: es una fuente de APOYO. Si no contesta, la
    pantalla se queda con el registro de la UE, que es la fuente principal y la
    única oficial. Un buscador que se rompe porque un tercero está caído es peor
    que uno que encuentra menos.
    """
    q = (q or "").strip()
    if len(q) < 3:
        return []
    key = f"{q.lower()}|{limit}"
    hit = _ms_cache.get(key)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    params = {"page": 1, "pageSize": int(limit), "outputType": "json", "version": 1,
              "languageId": "es-ES", "currencyId": "EUR", "universeIds": MS_UNIVERSO,
              "securityDataPoints": MS_CAMPOS, "term": q}
    try:
        url = MS_URL + "?" + urllib.parse.urlencode(params, safe="|$")
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0",
                                                   "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=8) as r:
            filas = json.load(r).get("rows", [])
    except Exception:
        return []                             # caída pasajera -> NO se cachea
    out = []
    for x in filas:
        pid = (x.get("PerformanceId") or "").strip()
        isin = (x.get("isin") or "").strip().upper()
        if not pid or not isin:
            continue                          # sin identificador no se puede valorar
        ogc = x.get("OngoingCharge")
        out.append({"isin": isin, "perf_id": pid,
                    "name": (x.get("Name") or "").strip(),
                    "category": (x.get("categoryName") or "").strip(),
                    # `0` en gastos corrientes es «no lo publican», no «es gratis»:
                    # sale en fondos que sí cobran. Se trata como ausente.
                    "ter": ogc if isinstance(ogc, (int, float)) and ogc > 0 else None})
    _cache_put(_ms_cache, key, (time.time(), out), cap=128)
    return out


@app.route("/api/instruments/externo")
def api_instruments_externo():
    """Sólo la llama la pantalla cuando el registro de la UE no da ningún fondo."""
    return _json_response({"results": _morningstar_buscar(request.args.get("q", "")),
                           "source": "Morningstar"}, max_age=0)


def _catalogo_ficha(isin: str) -> dict | None:
    c = _catalogo_conn()
    if c is None:
        return None
    try:
        r = c.execute("SELECT isin,name,kind,ccy FROM funds WHERE isin=?",
                      (isin.upper(),)).fetchone()
        return dict(r) if r else None
    except sqlite3.Error:
        return None
    finally:
        c.close()


# Cuántas cotizaciones se llegan a comprobar. Cada una es una petición a Yahoo, y
# esto se paga UNA vez —al elegir un fondo— pero se paga.
_RESOLVER_MAX = 8

# Cuántas resoluciones pueden estar en vuelo a la vez.
#
# El limitador de arriba mide el RITMO, no cuántos hilos hay ocupados: son dos
# cosas distintas y aquí hacen falta las dos. Una resolución encadena hasta
# `1 + 2 * _RESOLVER_MAX` peticiones a Yahoo, en serie y dentro del hilo que
# atiende, y el servidor sirve con un pool FIJO (`threads=8`). Sin este tope,
# ocho peticiones simultáneas dejan el panel entero —zonas, régimen, cartera—
# sin un solo hilo libre durante minutos. Con él, la ruta más cara del servicio
# nunca puede quedarse con más de un cuarto del pool.
_RESOLVER_A_LA_VEZ = 2
_resolver_slots = threading.Semaphore(_RESOLVER_A_LA_VEZ)


def _catalogo_resolver(isin: str, perf_id: str = "", nombre: str = "") -> dict:
    """ISIN del catálogo -> las cotizaciones con las que se puede valorar.

    **Devuelve las que sirven, no una sola.** Se comprueban hasta `_RESOLVER_MAX`
    candidatos: cada uno es una petición de red y esto se paga al elegir. El
    mismo fondo se cruza en varias
    plazas y en varias divisas, y cuál es la tuya no lo sabe ni el registro ni
    Yahoo: lo sabes tú, que eres quien la compró.

    Lo medido con el oro de Amundi (`FR0013416716`): Yahoo devuelve `GOLD.AS` a
    184,72 **USD** y `FR0013416716.SG` a 158,12 **EUR**. Quedarse con la primera
    que conteste apunta el precio en la divisa equivocada y parte la posición en
    dos. Ya pasó una vez, y por eso aquí no se elige a ciegas.

    La sugerencia por defecto es la de la divisa de la CARTERA, no la de
    denominación del fondo. No es lo mismo y confundirlas engaña: el VanEck de
    uranio está denominado en USD y en Stuttgart se compra en euros. Quien mira
    esta pantalla compra en euros.

    Empate deshecho por si tiene serie: hay líneas —las de Stuttgart, casi
    siempre— que cotizan y no se pueden dibujar.
    """
    isin = (isin or "").strip().upper()
    if not _looks_like_isin(isin):
        return {"error": "eso no es un ISIN"}
    ficha = _catalogo_ficha(isin) or {}
    if not ficha and nombre:
        ficha = {"name": nombre}              # viene de Morningstar, no del registro

    # Por ISIN sale la línea exacta; por NOMBRE salen las hermanas de otras
    # plazas. Hacen falta las dos: por el ISIN del oro salen dos líneas, y la que
    # encabeza es la de la divisa que no era.
    #
    # Y el `0P…` va PRIMERO cuando lo hay: es la única forma de encontrar un
    # fondo de gestora directa, porque Yahoo no los indexa por nombre —medido:
    # cero de dieciocho— aunque sepa ponerles precio por ese identificador.
    cand, vistos = [], set()
    for q in ((perf_id or ""), isin, ficha.get("name") or ""):
        if not q:
            continue
        for r in _yahoo_search(q):
            if r["symbol"] not in vistos:
                vistos.add(r["symbol"])
                cand.append(r)

    opciones = []
    for r in cand[:_RESOLVER_MAX]:
        sym = r["symbol"]
        try:
            price, ccy = _quote_meta(sym)
        except Exception:
            continue
        if price is None:
            continue                       # no cotiza: no es una opción
        try:
            serie = _close_series(sym)
        except Exception:
            serie = None
        # Sin serie propia la línea aún puede dibujarse si tiene un proxy
        # comprobado a mano en `HISTORY_PROXY`. Avisar de «sin histórico» sobre
        # una que el panel pinta perfectamente sería asustar sin motivo — y son
        # justo las tres líneas de Stuttgart que ya están en esa tabla.
        hay = bool(serie is not None and len(serie) > 5)
        opciones.append({"symbol": sym, "name": r.get("name") or "",
                         "kind": r.get("kind") or "", "price": price, "ccy": ccy,
                         "history": hay or sym in HISTORY_PROXY,
                         "via": None if hay else HISTORY_PROXY.get(sym)})
    if not opciones:
        return {"error": "Yahoo no conoce ninguna cotización de este ISIN"}

    opciones.sort(key=lambda o: (o["ccy"] != BASE_CCY, not o["history"]))
    return {"options": opciones, "best": opciones[0]["symbol"],
            "base_ccy": BASE_CCY, "denom_ccy": ficha.get("ccy")}


META_TTL = 120                         # seconds a chart-meta entry stays fresh
_meta_cache: dict[str, tuple[float, dict]] = {}

# ── History proxies ───────────────────────────────────────────────────────
# Some listings are priceable but not chartable: Yahoo answers with `meta` (so
# a live quote exists) and no `timestamp` array at all. All of these are the
# Stuttgart line of an instrument that also trades elsewhere, and the sibling
# listing DOES carry history — same ISIN, same currency, arbitraged against
# each other, so it is the same asset read through another window rather than
# an approximation.
#
# Deliberately a hand-checked table, NOT ISIN auto-discovery. Yahoo lists
# `GOLD.PA` under the same ISIN as `GOLD.MI` with MORE history — and it is a
# different share class quoting ~half the price. Anything automatic would have
# picked it on bar count and halved the charted portfolio in silence.
#
# Used ONLY for the historical series. Live valuation always uses the real
# ticker, so today's number is never a proxy's.
HISTORY_PROXY = {
    "IE000M7V94E1.SG": "NUKL.DE",   # VanEck Uranium & Nuclear UCITS, Xetra, EUR
    "FR0013416716.SG": "GOLD.MI",   # Amundi Physical Gold ETC, Milan, EUR
    "IE00BZ3XGLD1.SG": "OROX3.MI",   # Gestora Delta Gold 3x Daily Leverage, Borsa Italiana, EUR
}


# Las referencias de instrumentos REALES no van en el código: el repositorio es
# público y cada entrada de esta tabla nombra una posición de alguien. Viven en
# `data/local_proxies.json` (ignorado por git; plantilla en `.example`) y se
# suman aquí al arrancar. Un fichero roto no tumba el panel: se avisa por stderr
# y se sigue con la tabla del código.
LOCAL_PROXIES_PATH = os.environ.get("CARTERA_LOCAL_PROXIES") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "local_proxies.json")


def _apply_local_proxies(path: str = LOCAL_PROXIES_PATH) -> int:
    """Añade a HISTORY_PROXY las entradas locales; devuelve cuántas."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return 0
    except (OSError, ValueError) as e:
        print(f"local_proxies: no se pudo leer {path}: {e}", file=sys.stderr)
        return 0
    n = 0
    for tk, via in ((data or {}).get("history_proxy") or {}).items():
        if isinstance(tk, str) and isinstance(via, str) and tk and via:
            HISTORY_PROXY[tk] = via
            n += 1
    return n


_apply_local_proxies()

PROXY_MAX_DEV = 0.02            # a sibling further than 2% away is not the same line
PROXY_VENTANA = 10              # sesiones que componen la ventana de cotización


# Full instrument name for the header. Yahoo answers "Tesla, Inc." / "Amazon.com,
# Inc."; the panel wants the recognizable company ("TESLA" / "AMAZON"), so a short
# tail of legal-form tokens is dropped and the rest upper-cased. Curated symbols
# keep their hand-written name client-side, so this only ever labels searched
# tickers — an over-eager strip on some odd ETF name is cosmetic, never wrong data.
def _quote_meta(symbol: str):
    """(live price, currency) from Yahoo chart meta. Cached ~120s (near real-time)."""
    t = symbol.upper().strip()
    m = _meta_bruto(t)
    if m is not None:
        return (m.get("regularMarketPrice"), m.get("currency"))
    try:
        # Same validation as fetch_daily: encoding alone would stop the URL
        # being steered, but rejecting a bad shape avoids the pointless
        # upstream call and gives the caller a real reason.
        u = ("https://query1.finance.yahoo.com/v8/finance/chart/"
             + safe_symbol(t) + "?range=1d&interval=1d")
        m = json.load(urllib.request.urlopen(
            urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=12)
        )["chart"]["result"][0]["meta"]
    except Exception:
        return (None, None)                       # transient -> do not cache
    _cache_put(_meta_cache, t, (time.time(), m), cap=256)
    return (m.get("regularMarketPrice"), m.get("currency"))


def _meta_bruto(symbol: str):
    """La ficha de cotización YA TRAÍDA, o `None` si no está (o caducó).

    No sale a la red por su cuenta: pedir un detalle más no puede convertir una
    lectura en dos peticiones, y que en los tests `_quote_meta` esté
    reemplazado hace que «nobody la trajo» se interprete como «no lo sé», con
    lo que manda la comprobación estricta en lugar de una ventana inventada.
    """
    t = symbol.upper().strip()
    hit = _meta_cache.get(t)
    if not hit or time.time() - hit[0] >= META_TTL:
        return None
    return hit[1]


def _ventana(symbol: str):
    """(mín, máx) que el símbolo ha cotizado HOY, si su ficha está traída."""
    m = _meta_bruto(symbol)
    if not m:
        return (None, None)
    return (m.get("regularMarketDayLow"), m.get("regularMarketDayHigh"))


def _last_price(ticker: str):
    """Live native price (chart meta), falling back to the last daily close.

    A failure is NOT cached: pinning `None` for the whole TTL turns one bad
    second into ten minutes of an unvalued position.
    """
    p, _ = _quote_meta(ticker)
    if p is not None:
        return float(p)
    t = ticker.upper().strip()
    hit = _price_cache.get(t)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    try:
        px = float(fetch_daily(t, years=1)["close"].iloc[-1])
    except Exception:
        return None                               # transient -> retry next call
    _cache_put(_price_cache, t, (time.time(), px), cap=256)
    return px


def _instrument_ccy(symbol: str):
    """Quote currency, or None if Yahoo did not say.

    Returning BASE_CCY on failure is the expensive kind of wrong: an unknown
    currency would be treated as already-EUR and skip conversion entirely,
    silently reporting a USD total under a EUR label. Unknown must stay unknown
    so the caller can refuse to value the position.
    """
    _, c = _quote_meta(symbol)
    return c or None


def _ccy_base_factor(ccy: str):
    """(base ISO currency, multiplier) — handles pence-quoted instruments (GBp, GBX...)."""
    c = (ccy or "").strip()
    if c in ("GBp", "GBX"):
        return "GBP", 0.01
    if c == "ZAc":
        return "ZAR", 0.01
    if c == "ILA":
        return "ILS", 0.01
    return (c or BASE_CCY), 1.0


def _fx_now(ccy):
    """EUR per 1 unit of the quoted currency, live. None when NOT KNOWN.

    Callers must treat None as "cannot value this", never as 1.0 — an
    unavailable rate coerced to 1.0 prices a dollar as a euro in silence.
    """
    if not ccy:
        return None
    base, f = _ccy_base_factor(ccy)
    if base == BASE_CCY:
        return f
    p, _ = _quote_meta(f"{base}EUR=X")
    return (p * f) if p else None


def _fx_series_eur(ccy):
    """Daily EUR-per-quoted-unit series for historical conversion.

    None = identity (the instrument is already quoted in EUR). Unknown
    currencies never reach here: callers drop those positions first.
    """
    base, f = _ccy_base_factor(ccy)
    if base == BASE_CCY:
        return None
    s = _close_series(f"{base}EUR=X")
    return None if s is None else (s * f)


def _parse_upload(filename: str, data: bytes):
    name = filename.lower()
    # `nrows` bounds the frame BEFORE the per-row loop: reading a capped frame
    # is what keeps a hostile file from turning into minutes of Python.
    cap = MAX_UPLOAD_ROWS + 1
    if name.endswith((".xlsx", ".xls")):
        df = pd.read_excel(io.BytesIO(data), nrows=cap)
    else:
        df = pd.read_csv(io.BytesIO(data), sep=_sniff_sep(data), engine="c",
                         encoding="utf-8-sig", nrows=cap)
    truncated = len(df) > MAX_UPLOAD_ROWS
    if truncated:
        df = df.iloc[:MAX_UPLOAD_ROWS]
    cols = {}
    # pass 1: exact column-name match (safest, resolves cantidad/nombre/nota cleanly)
    for c in df.columns:
        nc = _norm_col(c)
        for field, syn in COLSYN.items():
            if field not in cols and nc in syn:
                cols[field] = c
                break
    # pass 2: prefix match, but only with tokens >=4 chars so short synonyms
    # (e.g. quantity's "num") can't hijack columns like "nombre"/"nota"
    used = set(cols.values())
    for c in df.columns:
        if c in used:
            continue
        nc = _norm_col(c)
        for field, syn in COLSYN.items():
            if field not in cols and any(len(s) >= 4 and nc.startswith(s) for s in syn):
                cols[field] = c
                used.add(c)
                break
    # El apóstrofo inicial sólo lo puso este programa, y sólo en SU export. En
    # un extracto del banco —CSV o XLSX, que caen los dos aquí— ese apóstrofo
    # es del banco y quitarlo borra un carácter real. Va ANTES del `.strip()`:
    # al revés, una nota que sea sólo un tabulador vuelve como apóstrofo.
    _des = (_csv_text_read if list(df.columns) in CARTERA_EXPORT_HEADERS else str)
    rows, errors = [], []
    # Each distinct LOOKUP —an ISIN, a free-text name with a space, or a
    # Morningstar `0P…` identifier— costs one outbound Yahoo search, so a crafted
    # file is a request amplifier pointed at a third party. Resolutions are
    # memoised per file and capped; past the cap the raw ticker is kept as it
    # came.
    resolved: dict[str, tuple] = {}
    for i, row in df.iterrows():
        try:
            raw = str(row[cols["ticker"]]).strip() if "ticker" in cols else ""
            if not raw or raw.upper() == "NAN":
                continue
            nm = (_des(str(row[cols["name"]])).strip() if "name" in cols and pd.notna(row[cols["name"]]) else "")
            tk, kind = raw.upper(), ""
            # Un ISIN, un nombre con espacios o un identificador `0P…`: los tres
            # son texto que hay que traducir a un símbolo. Un código de una sola
            # palabra SÍ lo es — `SPY` —, pero `0P000011YA` no cotiza en ninguna
            # parte sin su plaza, y sin traducirlo el movimiento se queda sin
            # nombre.
            if _looks_like_isin(raw) or " " in raw or _looks_like_perf_id(raw):
                if raw in resolved:
                    sym, rn, kd = resolved[raw]
                elif len(resolved) < MAX_ISIN_LOOKUPS:
                    sym, rn, kd = resolved.setdefault(raw, _resolve_symbol(raw))
                else:
                    sym, rn, kd = "", "", ""
                if sym:
                    tk, kind, nm = sym, kd, (nm or rn)
            kind = _instrument_kind(tk, kind)          # the symbol decides the type
            qty = _num(row[cols["quantity"]]) if "quantity" in cols else None
            price = _num(row[cols["price"]]) if "price" in cols else None
            fee = (_num(row[cols["fee"]]) if "fee" in cols else 0.0) or 0.0
            side = _norm_side(row[cols["side"]], qty) if "side" in cols else ("sell" if (qty or 0) < 0 else "buy")
            qty = abs(qty) if qty is not None else None
            date = _norm_date(row[cols["date"]]) if "date" in cols else ""
            note = (_des(str(row[cols["note"]])).strip() if "note" in cols and pd.notna(row[cols["note"]]) else "")
            if side == "gasto":
                qty, fee = 0.0, 0.0            # convenio del gasto: importe en «precio»
            if side == "liberadas":
                price, fee = 0.0, 0.0          # sin coste propio (art. 37.1 a)
            if side == "recompensa":
                motivo = _motivo_no_recompensa(kind)
                if motivo:
                    raise ValueError(motivo)
                kind, fee = "Cripto", 0.0      # el lado dice que es cripto
            if qty is None or price is None:
                errors.append(f"fila {int(i) + 2}: falta cantidad o precio")
                continue
            # Las columnas del desglose solo cuentan en un dividendo; en el
            # resto de filas se ignoran, así que un CSV de antes entra igual.
            extra = {k: row[cols[k]] for k in ("div_pais", "ret_origen", "ret_es") if k in cols}
            if "fee" in cols and _num(row[cols["fee"]]) is not None:
                extra["fee"] = fee
            desg, fee = _desglose_dividendo(extra, side, fee)
            # Un traspaso (F4) solo entra con su enlace y entre fondos: sin el
            # `traspaso_id` la pata no sabe de dónde hereda el coste.
            tid = None
            if side in _TRASPASO_SIDES:
                tid = (str(row[cols["traspaso_id"]]).strip()
                       if "traspaso_id" in cols and pd.notna(row[cols["traspaso_id"]]) else "")
                if not tid:
                    raise ValueError("traspaso sin «traspaso_id» que enlace sus dos patas")
                motivo = _motivo_no_traspasable(tk, kind)
                if motivo:
                    raise ValueError(motivo)
            rows.append({"date": date, "ticker": tk, "side": side, "quantity": qty,
                         "price": price, "fee": fee, "note": note, "name": nm, "kind": kind,
                         "traspaso_id": tid, **desg})
        except Exception as e:
            errors.append(f"fila {int(i) + 2}: {e}")
    if truncated:
        errors.append(f"el archivo excede {MAX_UPLOAD_ROWS} filas: solo se han "
                      f"leído las primeras {MAX_UPLOAD_ROWS}")
    return rows, errors, list(cols.keys())


class _Market:
    """El puerto de datos de mercado que pide `cartera.positions`.

    Cada método resuelve el nombre del módulo EN LA LLAMADA, no al construirse.
    Es deliberado: los tests de la aritmética sustituyen `_fx_now`,
    `_last_price` o `_instrument_ccy` en este módulo para fijar el mercado y
    dejar variar sólo la contabilidad, y un enlace capturado en `__init__` los
    dejaría fuera sin que nada fallase.
    """

    def warm(self, tickers):
        _prefetch(_quote_meta, tickers)               # quote + currency, in parallel
        # Sólo las divisas que NO son la base necesitan serie histórica: un
        # instrumento en euros no se convierte, y "EUREUR=X" es un viaje de ida
        # y vuelta a ninguna parte.
        cur = {_instrument_ccy(t) for t in tickers}
        bases = {_ccy_base_factor(c)[0] for c in cur if c}
        _prefetch(_close_series, [b + "EUR=X" for b in bases if b != BASE_CCY])

    def currency(self, ticker):
        return _instrument_ccy(ticker)

    def base_factor(self, ccy):
        return _ccy_base_factor(ccy)

    def fx_series(self, ccy):
        return _fx_series_eur(ccy)

    def fx_now(self, ccy):
        return _fx_now(ccy)

    def last_price(self, ticker):
        return _last_price(ticker)

    def price_series(self, ticker):
        # Opcional en el contrato: solo lo piden el saldo a 31-12 de la cripto
        # (`cartera.irpf.cripto`) y los modelos 720/721 (`informativas`), que
        # necesitan el cierre de fechas pasadas.
        return _close_series(ticker)


def _vista_cartera(movs):
    """El libro como lo lee la vista de cartera.

    Una recompensa de cripto (staking, airdrop) suma unidades a su valor de
    mercado del día, que es justo lo que hace una adquisición sin comisión.
    `compute()` no la conoce y la leería como una transmisión, así que aquí se
    le presenta como `buy`. El libro guardado no cambia y el FIFO fiscal la
    sigue leyendo como recompensa.

    Los lados de la fase F6 (donación, herencia, liberadas, derechos) no pasan
    por aquí: `compute()` los conoce, porque el test de identidad con el FIFO
    fiscal (L4) los necesita en los dos sitios con la misma regla.
    """
    return [dict(m, side="buy", fee=0.0) if m.get("side") == "recompensa" else m
            for m in movs]


def _positions(movs):
    """Posiciones valoradas. La aritmética vive en `cartera.positions`; aquí
    sólo queda el cable que le enchufa este panel como fuente de mercado."""
    return _compute_positions(_vista_cartera(movs), _Market())


def _cartera_payload():
    with _cartera_conn() as c:
        cur = c.execute("SELECT id,date,ticker,name,kind,side,quantity,price,fee,note,"
                        "div_pais,ret_origen,ret_es,traspaso_id,cuenta FROM movements "
                        "ORDER BY date DESC, id DESC")
        cols = [d[0] for d in cur.description]
        movs = [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
    # Normalise on READ as well as on write: rows stored before the classifier
    # existed keep whatever Yahoo said that day, and `_positions` takes the type
    # from the most recent movement — so a single mislabelled entry re-badges the
    # whole position. Derived from the symbol, the two lists cannot disagree.
    for m in movs:
        m["kind"] = _instrument_kind(m.get("ticker"), m.get("kind"))
    positions = _positions(movs)
    with _cartera_conn() as c:
        meta = {t: {"ter": ter, "target": tgt, "ter_source": src_, "ter_date": fecha}
                for t, ter, tgt, src_, fecha in c.execute(
                    "SELECT ticker, ter, target, ter_source, ter_date FROM instrument_meta")}
    for p in positions:
        m = meta.get(p["ticker"]) or {}
        p["ter"] = m.get("ter")
        p["ter_source"] = m.get("ter_source")
        p["ter_date"] = m.get("ter_date")
        p["target"] = m.get("target")
        # Cuánto ha aportado ESTA posición al resultado, en euros. No es el
        # peso ni el porcentaje de subida: una posición del 5% que se dobló ha
        # hecho más dinero que una del 40% que subió un 2%, y eso no se deducía
        # de ninguna de las columnas que ya había.
        piezas = [p.get("unreal"), p.get("realized"), p.get("income")]
        p["contribution"] = (round(sum(x for x in piezas if x is not None), 2)
                             if any(x is not None for x in piezas) else None)
        # Coste anual que se lleva la gestora del valor de HOY. Es el único
        # coste que no se ve nunca en un extracto: no se cobra, se descuenta del
        # valor liquidativo. Por eso es el que hay que escribir en una pantalla.
        p["ter_year"] = (round(p["market_value"] * p["ter"] / 100, 2)
                         if (p["ter"] and p.get("market_value")) else None)
    open_pos = [p for p in positions if p["qty"] > 1e-9]
    # invested / market_value / unreal are summed over the SAME set — the
    # positions that could actually be valued. Mixing a partial numerator with
    # a full denominator understates the return and reads as a loss.
    valued = [p for p in open_pos if p["valued"]]
    invested = sum(p["invested"] for p in valued)
    mval = sum(p["market_value"] for p in valued)
    unreal = sum(p["unreal"] for p in valued)
    realized = sum(p["realized"] for p in positions if p["realized"] is not None)
    realized_fifo = sum(p["realized_fifo"] for p in positions if p["realized_fifo"] is not None)
    fees = sum(p["fees"] for p in positions)
    withheld = sum(p["withheld"] for p in positions)
    n_ops = sum(p["n_ops"] for p in positions)
    ter_year = sum(p["ter_year"] for p in positions if p.get("ter_year") is not None)
    # Sobre qué parte del dinero se conoce el TER. Sin esto, un 0,12% anual
    # calculado sobre un tercio de la cartera se lee como el coste de la
    # cartera entera, que es la lectura tranquilizadora y falsa.
    ter_cov = sum(p["market_value"] for p in positions
                  if p.get("ter") is not None and p.get("market_value"))
    income = sum(p["income"] for p in positions if p["income"] is not None)
    currencies = sorted({p["ccy"] for p in open_pos if p.get("ccy") and p["ccy"] != "?"})
    unvalued = [{"ticker": p["ticker"], "why": p["why"]} for p in open_pos if not p["valued"]]
    oversold = [{"ticker": p["ticker"], "qty": p["oversold"]}
                for p in positions if p["oversold"]]
    summary = {"n_movements": len(movs), "n_positions": len(open_pos), "base": BASE_CCY,
               "currencies": currencies,
               "invested": round(invested, 2), "market_value": round(mval, 2),
               "unreal": round(unreal, 2),
               "unreal_pct": round(unreal / invested * 100, 2) if invested > 1e-9 else None,
               "realized": round(realized, 2),
               # El mismo resultado con el otro criterio de coste. Coinciden
               # salvo que haya ventas PARCIALES; cuando divergen, la diferencia
               # es exactamente lo que separa la lectura de la cartera de la
               # declaración, y esconderla no la hace desaparecer.
               "realized_fifo": round(realized_fifo, 2),
               # Renta cobrada, aparte de las plusvalías: ni suma al realizado
               # ni baja el coste.
               "income": round(income, 2),
               "n_dividends": sum(1 for m in movs if m.get("side") == "div"),
               # Lo que cuesta tener esta cartera, que estaba guardado y sin
               # sumar en ningún sitio.
               "fees": round(fees, 2), "withheld": round(withheld, 2),
               "n_ops": n_ops,
               "ter_year": round(ter_year, 2),
               "ter_coverage": (round(ter_cov / mval * 100, 1) if mval > 1e-9 else 0.0),
               "ter_pct": (round(ter_year / ter_cov * 100, 3) if ter_cov > 1e-9 else None),
               # Rentabilidad total = lo que la posición aún no ha soltado + lo
               # que ya soltó + lo que pagó por el camino. Es la única de las
               # tres cifras que responde «¿cuánto he ganado?».
               "total_return": round(unreal + realized + income, 2),
               # What the totals above do NOT include, and why.
               "n_valued": len(valued), "unvalued": unvalued,
               "oversold": oversold,
               "n_undated": sum(1 for m in movs if not m.get("date"))}
    return {"movements": movs, "positions": positions, "summary": summary}


@app.route("/cartera")
def cartera_page():
    return render_template("cartera.html")


@app.route("/cartera/movimientos")
def cartera_movimientos_page():
    """El registro, en su propia pantalla.

    El diario y el libro crecen con cada operación y no se leen para decidir
    nada: se consultan. Al final de /cartera obligaban a recorrer el registro
    entero para llegar al pie de la página de análisis.

    Lo que NO se ha movido es el alta ni la importación: corregir un movimiento
    reutiliza el mismo formulario que darlo de alta, así que el ✎ de esta página
    lleva a /cartera con el movimiento ya cargado en él.
    """
    return render_template("cartera_movimientos.html")


@app.route("/api/cartera", methods=["GET"])
def api_cartera_get():
    # Portfolio data changes only when the user edits it, so it is gzipped but
    # NOT browser-cached: a stale total after adding a movement is worse than
    # the round trip it would save.
    return _json_response(_cartera_payload(), max_age=0)


def _desglose_dividendo(d, side, fee, cur=None):
    """`(desglose, fee)` de un movimiento: país y las dos retenciones (F3).

    `d` es lo que llega (cuerpo JSON o fila del CSV) y `cur` lo guardado, en
    una edición. Fuera de un dividendo el desglose no significa nada y se
    guarda NULL. En un dividendo `fee` sigue siendo la retención TOTAL, porque
    de ella sale lo cobrado en la vista de cartera: si llega el desglose y no
    la total, la total es su suma; si llegan las tres y no cuadran, es un error
    (guardar las dos versiones dejaría al libro sin saber cuál creer).
    Lanza ValueError con el texto para la persona.
    """
    campos = ("div_pais", "ret_origen", "ret_es")
    if side != "div":
        return dict.fromkeys(campos), fee
    val = {k: (cur or {}).get(k) for k in campos}
    if "div_pais" in d:
        val["div_pais"] = _norm_pais(d["div_pais"])
    for k, nombre in (("ret_origen", "retención en origen"), ("ret_es", "retención española")):
        if k not in d:
            continue
        if d[k] is None or str(d[k]).strip() in ("", "nan"):
            val[k] = None
            continue
        v = _num(d[k])
        if v is None or v < 0:
            raise ValueError(f"«{nombre}» no es un importe válido")
        val[k] = v
    partes = [val[k] for k in ("ret_origen", "ret_es") if val[k] is not None]
    fee_dado = "fee" in d and d["fee"] is not None and str(d["fee"]).strip() != ""
    if partes and not fee_dado and any(k in d for k in ("ret_origen", "ret_es")):
        fee = sum(partes)
    elif len(partes) == 2 and abs(float(fee or 0.0) - sum(partes)) > 0.005:
        raise ValueError("la retención total no cuadra con el desglose (origen + España)")
    return val, fee


def _motivo_no_recompensa(kind):
    """Por qué un movimiento no puede ser recompensa, o None.

    Staking y airdrop solo existen en criptomonedas (F5). En otro valor, la
    misma fila sería un dividendo o una ampliación liberada, que tienen sus
    propias reglas.
    """
    if kind not in ("", "Cripto"):
        return "una recompensa (staking o airdrop) solo se apunta en una criptomoneda"
    return None


def _norm_cuenta(v, side):
    """`'CAIFE'` o None. Solo una compra, una venta o un dividendo pueden ir
    dentro de la Cuenta Financia Europa: un traspaso no (art. 95 ter.6), y el
    resto de lados no tiene regla dentro de ella."""
    if v in (None, "", False):
        return None
    if v is True or str(v).strip().upper() == _CUENTA_FE.CUENTA:
        if side not in _CUENTA_FE.LADOS_DENTRO:
            raise ValueError("dentro de la Cuenta Financia Europa solo se apuntan "
                             "adquisiciones, transmisiones y dividendos")
        return _CUENTA_FE.CUENTA
    raise ValueError("«cuenta» no reconocida (solo CAIFE)")


@app.route("/api/cartera", methods=["POST"])
def api_cartera_add():
    d = request.get_json(force=True, silent=True) or {}
    raw = str(d.get("ticker", "")).strip()
    qty, price = _num(d.get("quantity")), _num(d.get("price"))
    side = _norm_side(d.get("side", "buy"), qty)
    if side in _TRASPASO_SIDES:
        return jsonify({"error": "un traspaso se apunta entero, con sus dos fondos, en "
                                 "/api/cartera/traspaso"}), 400
    # Un dividendo llega como IMPORTE. El extracto de un banco da el total
    # cobrado y muchas veces ni menciona cuántos títulos lo generaron, así que
    # exigir la cantidad obligaría a inventársela. Sin ella, una unidad al
    # precio del importe: `cantidad x precio` sigue siendo el bruto, que es lo
    # único que la aritmética de posiciones lee.
    if side == "div" and qty is None:
        qty = 1.0
    fee = _num(d.get("fee")) or 0.0
    # Un gasto de custodia o administración (art. 26.1 a) es un IMPORTE, como
    # el dividendo, pero se guarda con cantidad 0: así ningún cálculo de
    # títulos —aquí o en las alertas— puede leerlo como una venta.
    if side == "gasto":
        qty, fee = 0.0, 0.0
        if price is None or price <= 0:
            return jsonify({"error": "el gasto necesita un importe positivo"}), 400
    # Acciones totalmente liberadas (F6): no cuestan nada; su coste sale de
    # repartir el de las antiguas (art. 37.1 a). Un precio tecleado se ignora.
    if side == "liberadas":
        price, fee = 0.0, 0.0
    if not raw or qty is None or price is None:
        return jsonify({"error": "instrumento, cantidad y precio son obligatorios"}), 400
    try:
        desg, fee = _desglose_dividendo(d, side, fee)
        cuenta = _norm_cuenta(d.get("cuenta"), side)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    name = str(d.get("name", "")).strip()
    kind = str(d.get("kind", "")).strip()
    tk = raw.upper()
    if not d.get("symbol"):                   # ISIN o texto libre -> símbolo
        sym, rn, kd = _resolve_symbol(raw)
        if sym:
            tk, kind, name = sym, (kind or kd), (name or rn)
    kind = _instrument_kind(tk, kind)                     # the symbol decides the type
    if side == "recompensa":
        motivo = _motivo_no_recompensa(kind)
        if motivo:
            return jsonify({"error": motivo}), 400
        # Un tipo desconocido (un CSV no lo trae) lo dice el propio lado: una
        # recompensa solo existe en cripto, y sin `Cripto` el FIFO fiscal no
        # la llevaría a la cola de su moneda.
        kind, fee = "Cripto", 0.0
    with _cartera_conn() as c:
        c.execute("INSERT INTO movements(date,ticker,name,kind,side,quantity,price,fee,note,"
                  "div_pais,ret_origen,ret_es,cuenta) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (_norm_date(d.get("date")) if d.get("date") else "", tk, name, kind, side, abs(qty), price,
                   fee, str(d.get("note", "")).strip(),
                   desg["div_pais"], desg["ret_origen"], desg["ret_es"], cuenta))
    _seed_geo_async(_geo_unknown([tk]))
    return jsonify(_cartera_payload())


def _resolver_fondo(c, raw, symbol):
    """`(ticker, nombre, tipo, isin)` de un fondo tecleado para un traspaso.

    El ISIN se guarda ANTES de traducirlo a símbolo: un `0P…` ya no dice de
    qué país es el fondo, y es lo que decide el aviso de la CNMV.
    """
    tk, name, kind = raw.upper(), "", ""
    if not symbol:
        sym, rn, kd = _resolve_symbol(raw)
        if sym:
            tk, name, kind = sym, rn, kd
    if not kind:
        r = c.execute("SELECT kind, name FROM movements WHERE ticker=? AND kind<>'' "
                      "ORDER BY id DESC LIMIT 1", (tk,)).fetchone()
        if r:
            kind, name = r[0], (name or r[1] or "")
    return tk, name, _instrument_kind(tk, kind), (raw.upper() if _looks_like_isin(raw) else None)


@app.route("/api/cartera/traspaso", methods=["POST"])
def api_cartera_traspaso():
    """Apuntar un traspaso entre IIC (LIRPF art. 94; fase F4).

    Se guardan dos movimientos enlazados por un `traspaso_id`: la salida del
    origen (sus participaciones, que salen del reembolso) y la entrada en el
    destino (participaciones y valor liquidativo que teclea la persona). El
    coste del destino NO sale de ese precio: lo hereda de los lotes del origen,
    en `cartera.positions` y en el FIFO fiscal. El precio de la salida, si no
    llega, es el valor trasladado entre sus participaciones (misma divisa).
    """
    d = request.get_json(force=True, silent=True) or {}
    o_raw, d_raw = str(d.get("origen", "")).strip(), str(d.get("destino", "")).strip()
    qty, qty_d = _num(d.get("qty")), _num(d.get("qty_destino"))
    px_d, px_o = _num(d.get("precio_destino")), _num(d.get("precio_origen"))
    if not o_raw or not d_raw or qty is None or qty_d is None or px_d is None:
        return jsonify({"error": "faltan datos: fondo de origen, participaciones, fondo de "
                                 "destino, sus participaciones y su valor liquidativo"}), 400
    if qty <= 0 or qty_d <= 0 or px_d <= 0 or (px_o is not None and px_o <= 0):
        return jsonify({"error": "participaciones y valores liquidativos han de ser positivos"}), 400
    date = _norm_date(d.get("date")) if d.get("date") else ""
    with _cartera_conn() as c:
        tk_o, nm_o, k_o, isin_o = _resolver_fondo(c, o_raw, d.get("symbol"))
        tk_d, nm_d, k_d, isin_d = _resolver_fondo(c, d_raw, d.get("symbol_destino"))
        v = _validar_traspaso(tk_o, k_o, tk_d, k_d, isin_o, isin_d)
        if v["errores"]:
            return jsonify({"error": "; ".join(v["errores"]), "avisos": v["avisos"]}), 400
        # Lo que había en el origen ESE día: un traspaso no puede llevarse
        # participaciones que aún no existían.
        held = 0.0
        for side, q, f in c.execute("SELECT side, quantity, date FROM movements WHERE ticker=?",
                                    (tk_o,)):
            if not date or (f and f <= date):
                held += (q or 0.0) * _signo_titulos(side)
        if qty > held + 1e-9:
            return jsonify({"error": f"el origen tiene {max(held, 0.0):g} participaciones en "
                                     f"esa fecha y el traspaso pide {qty:g}"}), 400
        tid = secrets.token_hex(8)
        nota = str(d.get("note", "")).strip()
        c.executemany(
            "INSERT INTO movements(date,ticker,name,kind,side,quantity,price,fee,note,traspaso_id) "
            "VALUES(?,?,?,?,?,?,?,0,?,?)",
            [(date, tk_o, nm_o, k_o, "traspaso_out", qty,
              px_o if px_o is not None else qty_d * px_d / qty, nota, tid),
             (date, tk_d, nm_d, k_d, "traspaso_in", qty_d, px_d, nota, tid)])
    _seed_geo_async(_geo_unknown([tk_d]))
    p = _cartera_payload()
    p["avisos"] = v["avisos"]
    return jsonify(p)


@app.route("/api/cartera/upload", methods=["POST"])
def api_cartera_upload():
    """Import movements from CSV/Excel.

    Exact duplicates of rows ALREADY STORED are skipped by default. Re-importing
    the same file is the easy mistake and it silently doubles every position;
    losing a genuine same-day repeat purchase is the rare one and it is visible.
    The skipped rows are listed, and `?duplicates=allow` forces them in.
    """
    f = request.files.get("file")
    if not f:
        return jsonify({"error": "no se recibió ningún archivo"}), 400
    try:
        rows, errors, detected = _parse_upload(f.filename, f.read())
    except Exception as e:
        return jsonify({"error": f"no pude leer el archivo: {e}"}), 400
    if not rows:
        return jsonify({"error": "no encontré filas válidas. Columnas detectadas: "
                                 + (", ".join(detected) or "ninguna"), "errors": errors[:10]}), 400

    allow_dupes = request.args.get("duplicates") == "allow"
    with _cartera_conn() as c:
        seen = {}
        for r in c.execute("SELECT date,ticker,side,quantity,price FROM movements"):
            k = _mov_key(dict(zip(("date", "ticker", "side", "quantity", "price"), r,
                                  strict=True)))
            seen[k] = seen.get(k, 0) + 1
        fresh, dupes = [], []
        for r in rows:
            k = _mov_key(r)
            if not allow_dupes and seen.get(k, 0) > 0:
                seen[k] -= 1                  # one stored row absorbs one incoming row
                dupes.append(r)
                continue
            fresh.append(r)
        if fresh:
            c.executemany("INSERT INTO movements(date,ticker,name,kind,side,quantity,price,fee,note,"
                          "div_pais,ret_origen,ret_es,traspaso_id) "
                          "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          [(r["date"], r["ticker"], r.get("name", ""), r.get("kind", ""), r["side"],
                            r["quantity"], r["price"], r["fee"], r["note"],
                            r.get("div_pais"), r.get("ret_origen"), r.get("ret_es"),
                            r.get("traspaso_id"))
                           for r in fresh])
    _seed_geo_async(_geo_unknown(r["ticker"] for r in fresh))
    p = _cartera_payload()
    p["import"] = {"added": len(fresh), "detected": detected,
                   "errors": errors[:10], "n_errors": len(errors),
                   "skipped_duplicates": len(dupes),
                   "duplicates": [{"date": r["date"], "ticker": r["ticker"],
                                   "quantity": r["quantity"], "price": r["price"]}
                                  for r in dupes[:10]]}
    return jsonify(p)


@app.route("/api/cartera/okx/sync", methods=["POST"])
def api_cartera_okx_sync():
    """Trae las operaciones spot de OKX como movimientos (solo lectura, a demanda).

    La guardia CSRF y la de cartera ya cubren este POST por ser global. Sin claves
    responde 400 con los NOMBRES de las que faltan, nunca con sus valores.
    """
    cfg, faltan = _okx.leer_config()
    if cfg is None:
        return jsonify({"error": "OKX no configurado. Faltan: " + ", ".join(faltan)}), 400
    try:
        with _cartera_conn() as c:
            resultado = _okx.sincronizar(c, cfg)
    except _okx.OkxError as e:
        return jsonify({"error": f"No pude leer OKX: {e}"}), 502
    return jsonify(resultado)


# Los futuros cuentan en «Tengo» y en el reparto por clases con su valor de
# HOY (margen + resultado abierto), leído en vivo. Se guarda un minuto, aciertos
# y fallos por igual: la cabecera se pide a menudo y OKX caído no debe pagarse
# con 20 s de espera en cada recarga. Sin claves, None sin tocar la red.
_FUT_CACHE: dict = {}
FUT_TTL_S = 60


def _futuros_vivos():
    """(totales de la subcartera de futuros, error). Ver `okx.resumir_posiciones`.

    (None, None) = no hay claves o no hay posiciones; (None, "...") = OKX no
    respondió. Distinguirlos importa: «sin futuros» y «no sé cuánto valen» se
    leerían igual en «Tengo», y el segundo esconde dinero. Cualquier fallo se
    queda aquí: la cabecera no puede caerse por un extra. La caché va por clave
    de API, para que otra cuenta no herede los futuros de la anterior.
    """
    cfg, _ = _okx.leer_config()
    if cfg is None:
        return None, None
    clave = cfg.get("key")
    hit = _FUT_CACHE.get(clave)
    if hit and time.time() - hit[0] < FUT_TTL_S:
        return hit[1], hit[2]
    try:
        datos = _okx.posiciones_abiertas(cfg)
        t, err = (datos["totals"] if datos["totals"]["n"] else None), None
        if t:
            t["free_cash"] = _okx.saldo_libre(cfg, {p["ccy"] for p in datos["positions"] if p["ccy"]})
    except Exception as e:      # cualquier fallo de un extra se degrada, no tumba la cabecera
        app.logger.warning("futuros OKX sin leer: %s", e)
        t, err = None, f"No pude leer los futuros de OKX: {e}"
    _FUT_CACHE[clave] = (time.time(), t, err)
    return t, err


FUT_TICKER = "FUTUROS-OKX"    # posición sintética: los futuros como UNA línea de la cartera


def _ajuste_margen(positions, fut):
    """Quita del libro el dinero que ahora es margen de los futuros.

    El libro apunta compras y ventas, no traspasos: los USDC que se compraron y
    luego pasaron a margen siguen en él, y sumarle los futuros los contaría dos
    veces. Con futuros contados, cada posición del libro en una moneda de margen
    (`USDC-EUR`, ...) se valora solo por las unidades que OKX dice LIBRES, al
    mismo precio por unidad. Nunca sube: si el libro tiene menos, manda el libro.
    El libro no se toca —sigue siendo la base fiscal—; solo el total.
    Devuelve (posiciones, ajustes hechos).
    """
    libre = (fut or {}).get("free_cash") or {}
    if not libre:
        return positions, []
    out, ajustes = [], []
    for p in positions:
        tk = str(p.get("ticker") or "").upper()
        ccy = next((m for m in libre if tk.startswith(m.upper() + "-")), None)
        qty, mv = p.get("qty") or 0.0, p.get("market_value")
        if ccy is None or not p.get("valued") or mv is None or qty <= libre[ccy] or qty <= 1e-9:
            out.append(p)
            continue
        unidad = mv / qty
        ajustes.append({"ticker": p["ticker"], "book_qty": qty, "free_qty": libre[ccy],
                        "minus_eur": round(mv - unidad * libre[ccy], 2)})
        out.append({**p, "qty": libre[ccy], "market_value": round(unidad * libre[ccy], 2)})
    return out, ajustes


@app.route("/api/cartera/futuros")
def api_cartera_futuros():
    """Posiciones de derivados abiertas en OKX, en vivo y valoradas en EUR.

    No se guardan como movimientos: un futuro es margen más un resultado aún no
    cobrado, no unidades compradas a un precio. Sin claves, 400 con los nombres
    que faltan; OKX caído, 502.
    """
    cfg, faltan = _okx.leer_config()
    if cfg is None:
        return jsonify({"error": "OKX no configurado. Faltan: " + ", ".join(faltan)}), 400
    try:
        datos = _okx.posiciones_abiertas(cfg)
    except _okx.OkxError as e:
        return jsonify({"error": f"No pude leer OKX: {e}"}), 502
    # El desglose es un extra: si OKX no da el historial, las posiciones se ven
    # igual y se avisa. Lo leído se guarda, porque OKX solo devuelve 3 meses.
    try:
        nuevos = _okx.descargar_fills(cfg)
    except _okx.OkxError as e:
        nuevos, datos["fills_error"] = [], f"No pude leer el historial de OKX: {e}"
    validos = [f for f in nuevos if f.get("instId") and f.get("tradeId") and _okx._ts(f) is not None]
    insts = [p["inst_id"] for p in datos["positions"]]
    try:
        with _cartera_conn() as c:
            c.executemany("INSERT OR IGNORE INTO futures_fills(inst_id,trade_id,ts,raw) VALUES(?,?,?,?)",
                          [(str(f["instId"]), str(f["tradeId"]), _okx._ts(f), json.dumps(f))
                           for f in validos])
            guardados = [json.loads(r[0]) for r in c.execute(
                "SELECT raw FROM futures_fills WHERE inst_id IN ({})".format(",".join("?" * len(insts))),
                insts)] if insts else []
    except sqlite3.Error as e:
        # Sin base, al menos lo que acaba de dar OKX: las posiciones no se caen por el extra.
        guardados = validos
        datos["fills_error"] = f"No pude guardar el historial de futuros: {e}"
    return _json_response(_okx.adjuntar_fills(datos, guardados), max_age=0)


@app.route("/api/cartera/export")
def api_cartera_export():
    """The movement book as a CSV the importer accepts unchanged.

    `kind` is deliberately NOT exported. The classifier derives it from the
    symbol on every read and write precisely so a stale label cannot re-badge a
    position; shipping it in the file would build the round trip that rule
    exists to prevent.

    Sorted oldest-first (the screen sorts newest-first): a file a human reads is
    a statement, and a statement runs forward in time.
    """
    with _cartera_conn() as c:
        rows = c.execute("SELECT date,ticker,name,side,quantity,price,fee,note,"
                         "div_pais,ret_origen,ret_es,traspaso_id FROM movements "
                         "ORDER BY date, id").fetchall()
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CARTERA_EXPORT_COLS)
    for date, ticker, name, side, qty, price, fee, note, pais, r_or, r_es, tid in rows:
        # The words, not the codes: "compra"/"venta"/"dividendo" survive a human
        # opening the file in Excel and re-saving it, and `_norm_side` reads them
        # as whole words. A bare "c"/"v"/"d" is one careless edit away from
        # inverting a trade or turning income into a sale.
        # `_csv_text` en el texto libre: una nota que empiece por = o @ es una
        # FÓRMULA para Excel, y el importador le quita el escape al volver.
        w.writerow([date or "", ticker or "", _csv_text(name or ""), _side_es(side),
                    _csv_num(qty), _csv_num(price), _csv_num(fee),
                    _csv_text(note or ""), pais or "", _csv_num(r_or), _csv_num(r_es),
                    _csv_text(tid or "")])
    # utf-8-sig: without the BOM Excel reads a UTF-8 CSV as latin-1 and turns
    # every accented name into mojibake. The importer already opens with
    # `encoding="utf-8-sig"`, so the BOM costs the round trip nothing.
    raw = buf.getvalue().encode("utf-8-sig")
    resp = Response(raw, mimetype="text/csv; charset=utf-8")
    resp.headers["Content-Disposition"] = (
        f'attachment; filename="cartera_{time.strftime("%Y-%m-%d")}.csv"')
    # `no-store`, not merely `max-age=0`: this is the portfolio itself, and a
    # proxy or a browser cache holding a copy of it on disk is the exact
    # outcome the host guard and the 0600 chmod are built to prevent.
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _cartera_returns(benchmark: str = "SPY", rango=None, desde=None, hasta=None):
    """Rentabilidad de la cartera: TWR, TIR y desglose por año.

    Se calcula sobre la reconstrucción a resolución DIARIA, no sobre los puntos
    submuestreados del gráfico: encadenar tramos de uno de cada cuatro días
    coloca los flujos en el día que no es.

    DOS TWR, y no es redundancia. El de arriba incluye los dividendos, que es
    la rentabilidad de verdad. El segundo los deja fuera, y existe SÓLO para
    comparar con el índice: `zones/data.py` pide el cierre crudo de Yahoo, no el
    ajustado, así que la serie del benchmark tampoco lleva sus propios
    dividendos. Comparar un total return contra un price return regala al que
    mira la rentabilidad por dividendo del índice —cerca de un 1,5% anual en un
    S&P 500— y la comparación deja de significar nada.
    """
    r = _reconstruct_portfolio(benchmark)
    if r.get("empty"):
        return {"twr": None, "tir": None, "empty": True,
                "benchmark_ticker": benchmark, "base": BASE_CCY}

    i0, i1 = _resolver_ventana(r["idx"], rango, desde, hasta)
    if i1 - i0 < 2:
        i0, i1 = 0, len(r["idx"]) - 1
        rango = "all"
    idx = r["idx"][i0:i1 + 1]
    port = r["port"][i0:i1 + 1]
    fechas = list(idx)
    # Convenio de `cartera.returns`: compra +, venta -, dividendo -. `flows` ya
    # trae compras en positivo y ventas en negativo; el dividendo se resta.
    con_div = [float(f - d) for f, d in zip(r["flows"][i0:i1 + 1],
                                            r["divs"][i0:i1 + 1], strict=True)]
    sin_div = [float(f) for f in r["flows"][i0:i1 + 1]]
    vals = [float(v) for v in port]

    t_total = _twr(vals, con_div, fechas)
    t_precio = _twr(vals, sin_div, fechas)

    # TIR: convenio de caja de quien invierte. Sale de su bolsillo = negativo.
    # En una ventana, el capital que ya había el primer día se trata como una
    # compra de ese día: es lo que "costó" tener la cartera al abrir el tramo.
    # Sin eso, un rango de tres meses tendría rentabilidad infinita, porque
    # habría cobros sin ninguna salida que los pagara.
    cf = []
    if i0 > 0 and vals and vals[0] > 1e-9:
        cf.append((fechas[0].date(), -vals[0]))
    arranque = 1 if i0 > 0 else 0
    for k in range(arranque, len(fechas)):
        neto = -float(r["flows"][i0 + k]) + float(r["divs"][i0 + k])
        if abs(neto) > 1e-9:
            cf.append((fechas[k].date(), neto))
    if vals and vals[-1] > 1e-9:
        cf.append((fechas[-1].date(), vals[-1]))   # el valor de hoy, como cobro final
    tir = _xirr(cf)

    # Caída máxima sobre el ÍNDICE DE RENDIMIENTO, nunca sobre los euros: el
    # valor en euros sube cuando se aporta, y aportar no es recuperarse.
    nav = _nav_series(vals, con_div)
    caida = _drawdown(nav, fechas)
    vol = _volatility(nav)

    bench = beta_val = corr_b = n_b = None
    if r["bench_val"] is not None:
        # El índice se compara sobre el MISMO tramo, resembrado igual que en el
        # gráfico: si no, tres meses de cartera irían contra una posición del
        # índice abierta hace años.
        _i, _p, _inv, bval = _rebasar(r, i0, i1)
        if bval is not None:
            bench = _twr([float(v) for v in bval], sin_div, fechas)
            # La beta va sobre ÍNDICES DE RENDIMIENTO, los dos construidos con
            # los mismos flujos: sobre la serie de euros, el salto del día de
            # una aportación entraría como movimiento de mercado y la inflaría.
            beta_val, corr_b, n_b = _beta(nav, _nav_series([float(v) for v in bval],
                                                           sin_div))

    aportado = float(sum(f for f in r["flows"][i0:i1 + 1] if f > 0))
    retirado = float(-sum(f for f in r["flows"][i0:i1 + 1] if f < 0))
    dividendos = float(sum(r["divs"][i0:i1 + 1]))
    dias = t_total.get("days") or 0
    anual = t_total.get("annualized")
    return {
        "empty": False,
        "twr": t_total, "twr_price_only": t_precio, "tir": tir,
        "drawdown": caida, "volatility": vol,
        # El tipo sin riesgo va EXPLÍCITO: un Sharpe sin decir contra qué se
        # calcula no se puede comparar con ningún otro, y el cero por defecto
        # de casi todas las pantallas no está escrito en ninguna parte.
        "sharpe": _sharpe(anual, vol, 0.0), "risk_free": 0.0,
        "range": (rango or "all"), "rebased": i0 > 0,
        "from": str(idx[0])[:10], "to": str(idx[-1])[:10],
        # La TIR ya es una tasa ANUAL, así que por debajo de un año es la misma
        # extrapolación que `annualize` se niega a hacer. Una sola bandera para
        # las dos cifras, para que no puedan discrepar.
        "annualizable": dias >= 365,
        "benchmark_ticker": benchmark, "benchmark_twr": bench,
        # El nombre que se puede enseñar: `None` cuando las sesiones NO salieron
        # del índice pedido. La pantalla no debe inventarse la procedencia.
        "sessions_ticker": r.get("grid_ticker"),
        # Beta y correlación SIEMPRE juntas: una beta de 1,2 con correlación 0,3
        # no dice «se mueve un 20% más», dice que el índice explica muy poco de
        # lo que hace esta cartera y que ese 1,2 es casi ruido.
        "beta": (round(beta_val, 3) if beta_val is not None else None),
        "beta_corr": (round(corr_b, 3) if corr_b is not None else None),
        "beta_obs": n_b,
        "flows": {"aportado": round(aportado, 2), "retirado": round(retirado, 2),
                  "dividendos": round(dividendos, 2),
                  "valor_hoy": round(vals[-1], 2) if vals else 0.0},
        "excluded": r["excluded"], "covered": not r["excluded"],
        "base": BASE_CCY,
    }


# Ventana de la correlación. Un año de sesiones: suficiente para que la
# estimación no sea ruido y corto para que describa la cartera de HOY. Con diez
# años, dos activos que hace tiempo no se parecen salen correlacionados por lo
# que hicieron en 2020.
CORR_DAYS = 252
CORR_MIN_OBS = 60


def _cartera_correlacion(days: int = CORR_DAYS, benchmark: str = "SPY", payload=None):
    """Correlación entre las posiciones abiertas y diversificación REAL.

    El «N efectivo» que enseñaba el comité sale sólo de los pesos: cuenta dos
    ETFs correlacionados al 0,95 como dos apuestas distintas cuando son una.
    El propio comité ya lo advertía por escrito y no lo medía.

        N efectivo (pesos)        1 / SUM(w_i^2)
        N efectivo (correlación)  1 / SUM_ij(w_i w_j rho_ij)

    La segunda generaliza la primera: con correlaciones cero devuelve
    exactamente la primera, y con todo correlacionado a 1 devuelve 1, que es la
    verdad —una sola apuesta repartida en varias líneas.

    Se calcula sobre rendimientos EN EUROS, no en divisa nativa: dos activos
    que no se parecen en nada pueden moverse juntos para quien mide en euros
    simplemente porque los dos cotizan en dólares.
    """
    # El payload se acepta por parámetro: `/api/cartera/estado` ya lo tiene
    # calculado y sin esto lo rehacía tres veces —una por sí mismo, otra aquí y
    # otra en los splits— en la misma petición.
    payload = payload or _cartera_payload()
    abiertas = [p for p in payload["positions"]
                if p["qty"] > 1e-9 and p.get("market_value")]
    if len(abiertas) < 2:
        return {"n": len(abiertas), "matrix": [], "tickers": [],
                "eff_n_weights": (1.0 if abiertas else 0.0),
                "eff_n_corr": (1.0 if abiertas else 0.0),
                "excluded": [], "obs": 0, "days": days}

    # El nombre se resuelve ANTES del bucle porque lo necesitan los dos lados:
    # las filas de la matriz y la nota de lo que se queda fuera. Un símbolo como
    # `0P0001CLDK.F` no identifica nada a simple vista, y para una posición
    # excluida esa nota es su ÚNICA mención en toda la tarjeta.
    nombre = {p["ticker"]: (p.get("name") or p["ticker"]) for p in abiertas}

    def fuera(t, por):
        return {"ticker": t, "name": nombre.get(t, t), "why": por}

    series, excluidas = {}, []
    for p in abiertas:
        t = p["ticker"]
        # `_serie_de` y no `_close_series`: una línea sin serie propia la pinta
        # la gráfica con la de su hermano, y esta tarjeta no puede ser la única
        # que se entera de que existe.
        s = _serie_de(t)[0]
        if s is None or not len(s):
            excluidas.append(fuera(t, "sin histórico"))
            continue
        cu = p.get("ccy")
        if not cu or cu == "?":
            excluidas.append(fuera(t, "sin divisa"))
            continue
        base, f = _ccy_base_factor(cu)
        if base == BASE_CCY:
            eur = s * f
        else:
            fx = _fx_series_eur(cu)
            if fx is None or not len(fx):
                excluidas.append(fuera(t, "sin tipo de cambio"))
                continue
            eur = s * fx.reindex(s.index.union(fx.index)).sort_index().ffill().reindex(s.index)
        # El índice se NORMALIZA a fecha antes de guardarlo. `_close_series`
        # conserva la hora de la barra, y esa hora no es la misma para todos:
        # un ETF de Nueva York indexa a las 13:30 UTC y un fondo europeo
        # valorado a NAV, a las 06:00. Intersecar marcas de tiempo daba CERO
        # sesiones en común entre ellos donde por fecha hay más de dos mil, así
        # que esta matriz se negaba a publicarse en cuanto la cartera mezclaba
        # una plaza americana con una europea — y decía «faltan sesiones», que
        # suena a poca historia y era otra cosa.
        series[t] = eur.dropna()
        series[t].index = series[t].index.normalize()
        series[t] = series[t][~series[t].index.duplicated(keep="last")]

    if len(series) < 2:
        return {"n": len(abiertas), "matrix": [], "tickers": [],
                "eff_n_weights": None, "eff_n_corr": None,
                "excluded": excluidas, "obs": 0, "days": days}

    # El índice entra como una columna MÁS, no en un cálculo aparte: así comparte
    # exactamente el mismo calendario común que las posiciones. Correlacionarlo
    # por su cuenta lo dejaría sobre otro conjunto de sesiones, y dos números
    # medidos sobre días distintos no se pueden poner en la misma tabla.
    bench_col = None
    bs = _close_series(benchmark)
    if bs is not None and len(bs):
        bcu = _instrument_ccy(benchmark)
        if bcu:
            base, f = _ccy_base_factor(bcu)
            if base == BASE_CCY:
                bser = bs * f
            else:
                bfx = _fx_series_eur(bcu)
                bser = (bs * bfx.reindex(bs.index.union(bfx.index)).sort_index()
                        .ffill().reindex(bs.index)) if bfx is not None else None
            if bser is not None:
                bench_col = f"__{benchmark}"
                s = bser.dropna()
                s.index = s.index.normalize()
                series[bench_col] = s[~s.index.duplicated(keep="last")]

    df = pd.DataFrame(series).dropna()          # calendario COMÚN, no rellenado
    df = df.tail(days + 1)
    rets = np.log(df / df.shift(1)).dropna()
    if len(rets) < CORR_MIN_OBS:
        return {"n": len(abiertas), "matrix": [], "tickers": list(df.columns),
                "eff_n_weights": None, "eff_n_corr": None,
                "excluded": excluidas, "obs": len(rets), "days": days,
                "why": f"sólo {len(rets)} sesiones en común; hacen falta {CORR_MIN_OBS}"}

    corr = rets.corr()
    # Contra el índice, posición a posición: dice CUÁL de ellas ata la cartera
    # al mercado. La beta lo dice del conjunto y no señala a ninguna.
    vs_bench = None
    if bench_col is not None and bench_col in corr.columns:
        vs_bench = {c: round(float(corr.loc[c, bench_col]), 3)
                    for c in corr.columns if c != bench_col}
        corr = corr.drop(index=bench_col, columns=bench_col)
    tk = list(corr.columns)
    peso = {p["ticker"]: p["market_value"] for p in abiertas}
    # Los pesos se RENORMALIZAN sobre lo que entra en la matriz. Usar el peso
    # sobre la cartera entera repartiría entre las incluidas un capital que no
    # está aquí, y el N efectivo saldría más alto de lo que es.
    total = sum(peso[t] for t in tk)   # `tk` ya no incluye el índice
    w = np.array([peso[t] / total for t in tk])
    R = corr.to_numpy(float)
    pesos = [float(x) for x in w]
    eff_w = _effective_n(pesos)
    eff_c = _effective_n(pesos, R.tolist())

    # El par que más se parece: es lo accionable de toda esta sección.
    peor = None
    for i in range(len(tk)):
        for j in range(i + 1, len(tk)):
            r = float(R[i, j])
            if peor is None or r > peor["rho"]:
                peor = {"a": tk[i], "b": tk[j], "rho": round(r, 3)}

    return {"n": len(abiertas), "tickers": tk,
            "names": [nombre.get(t, t) for t in tk],
            "weights": [round(float(x) * 100, 2) for x in w],
            "matrix": [[round(float(R[i, j]), 3) for j in range(len(tk))]
                       for i in range(len(tk))],
            "eff_n_weights": (round(eff_w, 2) if eff_w is not None else None),
            "eff_n_corr": (round(eff_c, 2) if eff_c is not None else None),
            "most_correlated": peor,
            "vs_benchmark": vs_bench, "benchmark_ticker": benchmark,
            "obs": len(rets), "days": days, "excluded": excluidas}


@app.route("/api/cartera/correlacion")
def api_cartera_correlacion():
    try:
        d = int(request.args.get("days", CORR_DAYS))
    except (TypeError, ValueError):
        d = CORR_DAYS
    d = max(CORR_MIN_OBS, min(2520, d))
    bench = request.args.get("benchmark", "SPY")
    try:
        return _json_response(_cartera_correlacion(d, bench), max_age=0)
    except Exception as e:
        return jsonify({"error": str(e)}), 502


@app.route("/api/cartera/rendimiento")
def api_cartera_rendimiento():
    bench = request.args.get("benchmark", "SPY")
    try:
        return _json_response(_cartera_returns(
            bench, rango=request.args.get("range"),
            desde=request.args.get("from"), hasta=request.args.get("to")), max_age=0)
    except Exception as e:
        return jsonify({"error": str(e)}), 502


def _zona_para(ticker: str) -> dict:
    """Zona de HOY de `ticker`, o el aviso de por qué su zona no existe.

    Cotiza pero no tiene gráfico: es un hecho asentado del instrumento, no un
    fallo pasajero, y decirlo con su nombre evita que alguien busque el error en
    su cartera. Cuando `HISTORY_PROXY` apunta a un hermano comprobado a mano, la
    zona SÍ existe —es el mismo instrumento en otra plaza, en la misma divisa—
    y se devuelve BAJO el ticker real, porque la tarjeta nombra lo que se tiene,
    no lo que se le prestó; con ese nombre se deja cacheada.

    Un tropiezo pasajero de cualquiera de los dos se PROPAGA en vez de
    devolverse como respuesta: no se cachea un fallo de red como un hecho del
    instrumento.
    """
    for sym in (ticker, HISTORY_PROXY.get(ticker)):
        if not sym:
            return {"error": "sin histórico que puntuar"}
        try:
            zona = _zone_of(sym)
        except NoHistory:
            continue
        # La cabecera busca la zona BAJO el ticker real: si el préstamo sólo
        # quedase con la clave del hermano, esa tarjeta diría «todavía no lo
        # sé» sobre una zona que esta misma pantalla enseña sin descargar nada.
        # Las dos piezas leen la misma caché, con el nombre de lo que se tiene.
        _cache_put(_zone_cache, ticker.upper().strip(), (time.time(), zona),
                   cap=CACHE_MAX)
        return zona
    return {"error": "sin histórico que puntuar"}


@app.route("/api/cartera/zonas")
def api_cartera_zonas():
    """La zona del índice para cada posición ABIERTA de la cartera.

    Es la unión que faltaba: esta aplicación sabía decir que un activo está en
    Capitulación y sabía que ese activo estaba en la cartera, y no lo cruzaba.
    Eran dos webs compartiendo menú.

    Los símbolos salen del libro, no de la petición: así esta ruta no sirve para
    barrer tickers ajenos, y lo que devuelve ya lo sabía quien la llama.

    Con la caché fría cada instrumento cuesta una descarga de 25 años, así que
    la petición tiene PRESUPUESTO: lo que no da tiempo a calcular se devuelve
    como `pending` y el cliente vuelve a llamar. Preferimos una tabla que se
    completa por partes a una petición que tarda medio minuto y el navegador
    corta a la mitad.
    """
    with _cartera_conn() as c:
        rows = c.execute("SELECT ticker, side, quantity FROM movements").fetchall()
    net: dict[str, float] = {}
    for tk, side, q in rows:
        if not tk or side in ("div", "gasto"):  # ni el dividendo ni el gasto mueven títulos
            continue
        # La entrada de un traspaso suma títulos aunque no sea una compra.
        net[tk] = net.get(tk, 0.0) + (q or 0.0) * _signo_titulos(side)
    open_tk = sorted(t for t, q in net.items() if q > 1e-9)

    out, pending = {}, []
    deadline = time.time() + ZONES_BUDGET_S
    for t in open_tk:
        cached = _zone_cache.get(t.upper().strip())
        warm = bool(cached and time.time() - cached[0] < CACHE_TTL)
        if not warm and time.time() > deadline:
            pending.append(t)
            continue
        try:
            out[t] = _zona_para(t)
        except BadSymbol:
            out[t] = {"error": "símbolo no válido"}
        except Exception:
            # Un tropiezo de Yahoo NO se cachea como respuesta: vuelve a la cola.
            pending.append(t)
    return _json_response({"zones": out, "pending": pending,
                           "vol_w": VOL_W_DEFAULT, "tf": "daily"}, max_age=0)


@app.route("/api/instrumento")
def api_instrumento():
    """Divisa y último precio de un símbolo, para que el formulario pueda decir
    EN QUÉ MONEDA hay que teclear el precio.

    El panel siempre asumió la divisa nativa del instrumento sin decirlo en
    ninguna parte. Quien copiaba el importe en euros que le cobró su bróker por
    una acción estadounidense se metía un error del tamaño del EURUSD, y nada
    en la pantalla chirriaba: el número era plausible.
    """
    sym = (request.args.get("symbol") or "").strip().upper()
    if not sym:
        return jsonify({"error": "falta el símbolo"}), 400
    try:
        safe_symbol(sym)
    except BadSymbol as e:
        return jsonify({"error": str(e)}), 400
    try:
        price, ccy = _quote_meta(sym)
    except Exception:
        price, ccy = None, ""
    base, factor = _ccy_base_factor(ccy) if ccy else ("", 1.0)
    return _json_response({"symbol": sym, "ccy": ccy or "", "last": price,
                           # GBp cotiza en PENIQUES. Un instrumento de Londres a
                           # "850" no vale 850 libras, y el formulario tiene que
                           # poder avisarlo antes de que alguien teclee el precio
                           # cien veces más grande de lo que es.
                           "base_ccy": base, "factor": factor}, max_age=0)


# ── Proyecto de Abraham (analisis) — servido, no integrado ──────────────────
# Es OTRO proyecto: su pipeline, sus datos y sus páginas HTML, que él genera. Se
# sirven TAL CUAL, sin releer ni reinterpretar una sola línea suya. Van bajo
# /abraham y no en su propio puerto para que entren por el mismo túnel SSH que
# el resto — su unidad `dashboard-serve` pediría un `-L` más, y además apunta al
# 8765, que en esta máquina ya lo ocupa escalera.
ABRAHAM_DIR = os.environ.get(
    "ABRAHAM_DASHBOARD_DIR", "/home/alex/bots/analisis-abraham/dashboard")


@app.route("/abraham")
def abraham_root():
    # Sin la barra final, los enlaces relativos de sus páginas (vendor/…) se
    # resolverían contra la raíz del sitio en vez de contra su carpeta.
    return redirect("/abraham/", code=302)


@app.route("/abraham/")
@app.route("/abraham/<path:filename>")
def abraham_page(filename: str = "index.html"):
    """Sirve el dashboard construido de Abraham. Si falta una de sus TRES páginas
    generadas lo dice, en vez de un 404 pelado: la diferencia entre «no existe»
    y «falta pasar el pipeline» es justo lo que hace falta saber para arreglarlo.
    Un fichero cualquiera que no esté sigue siendo un 404 normal — decir «sin
    construir» de un `vendor/` ausente sería mandar a nadie a ninguna parte."""
    built = {"index.html", "panorama.html", "oportunidades.html"}
    if filename in built and not os.path.isfile(os.path.join(ABRAHAM_DIR, filename)):
        return Response(
            "<h1>Proyecto Abraham — sin construir</h1><p>No encuentro "
            f"<code>{os.path.join(ABRAHAM_DIR, filename)}</code>. Es una página "
            "que genera su pipeline: <code>src.fetch</code> → "
            "<code>src.export</code> → <code>src.build_dashboard</code> / "
            "<code>src.build_panorama</code> / <code>src.build_opportunities</code>.</p>",
            status=503, mimetype="text/html")
    return send_from_directory(ABRAHAM_DIR, filename)


# ── Página de swing de zonas-v2, servida por este puerto ────────────────────
# zonas-v2 corre en su propio servicio (:8775) y este panel en el :8771, que es
# el único que cruza el túnel SSH. En vez de pedir un `-L` más, se reenvía la
# página: es HTML autocontenido —CSS, SVG y su único script EN LÍNEA, cero
# peticiones a fuera—, así que reenviar el cuerpo es TODO el trabajo. Lo que
# sostiene este reenvío no es que no haya scripts, es que no haya una segunda
# petición: un `src` cualquiera apuntaría a :8775, que no cruza el túnel.
ZONAS_V2_URL = os.environ.get("ZONAS_V2_URL", "http://127.0.0.1:8775")
ZONAS_V2_TIMEOUT = 8   # a cold /swing takes ~1.3 s; a hung :8775 must not hold a thread for long


@app.route("/swing")
def swing():
    """Reenvía /swing de zonas-v2. Si su servicio no responde lo dice, en vez de
    devolver una página en blanco que se leería como «no hay datos»."""
    try:
        req = urllib.request.Request(f"{ZONAS_V2_URL}/swing")
        with urllib.request.urlopen(req, timeout=ZONAS_V2_TIMEOUT) as r:
            body = r.read()
    except Exception as exc:
        return Response(
            "<h1>Swing intradía — servicio no disponible</h1>"
            f"<p>No he podido hablar con zonas-v2 en <code>{ZONAS_V2_URL}</code>: "
            f"{html.escape(str(exc))}.</p><p>Comprueba el servicio con "
            "<code>systemctl --user status zonas-v2-dashboard</code>.</p>",
            status=503, mimetype="text/html")
    # Its one inline script gets this response's nonce, or the CSP would block it.
    body = body.replace(b"<script>", f'<script nonce="{csp_nonce()}">'.encode())
    return Response(body, mimetype="text/html")


@app.route("/api/search")
def api_search():
    q = request.args.get("q", "")
    if len(q.strip()) < 2:
        return jsonify({"results": []})
    return jsonify({"results": _yahoo_search(q)})


@app.route("/api/instruments/search")
def api_instruments_search():
    """El catálogo europeo. Local, sin red, y con la fecha del registro dentro."""
    q = request.args.get("q", "")
    if len(q.strip()) < 2:
        return _json_response({"results": [], "source": _catalogo_meta()}, max_age=0)
    res = _catalogo_buscar(q,
                           kind=request.args.get("kind", ""),
                           dist=request.args.get("dist", ""),
                           domicile=request.args.get("domicile", ""),
                           limit=request.args.get("limit", _LIMITE_POR_DEFECTO))
    return _json_response({"results": res, "source": _catalogo_meta()}, max_age=0)


@app.route("/api/instruments/plazas")
def api_instruments_plazas():
    return _json_response({"listings": _catalogo_plazas(request.args.get("isin", ""))},
                          max_age=0)


@app.route("/api/instruments/resolver")
def api_instruments_resolver():
    """Del ISIN elegido al símbolo con el que la cartera sabrá valorarlo.

    Sale a la red, así que va aparte de la búsqueda: se paga UNA vez, al elegir,
    y no en cada tecla.

    Y es el camino MÁS caro del servicio: hasta `1 + 2 * _RESOLVER_MAX`
    peticiones a Yahoo por llamada. Por eso paga el limitador igual que las
    zonas, el objetivo y el régimen, y además pasa por el tope de resoluciones
    en vuelo. Que sólo la llame la pantalla no la protege de nada: un GET no
    lleva cabecera propia, así que cualquier página abierta en el navegador
    —o un script del propio dueño— puede pedirla en bucle.
    """
    isin = (request.args.get("isin", "") or "").strip().upper()
    # La forma se comprueba ANTES de cobrar. Rechazar no cuesta red, y cobrarlo
    # dejaría que la basura vacíe el presupuesto que necesitan las buenas.
    if not _looks_like_isin(isin):
        return _json_response({"error": "eso no es un ISIN"}, max_age=0)
    if not _upstream.take():
        return _busy()
    if not _resolver_slots.acquire(blocking=False):
        return _busy()
    try:
        d = _catalogo_resolver(isin,
                               request.args.get("perf_id", ""),
                               request.args.get("nombre", ""))
    finally:
        _resolver_slots.release()
    return _json_response(d, max_age=0)


@app.route("/api/cartera/<int:mid>", methods=["DELETE"])
def api_cartera_delete(mid):
    with _cartera_conn() as c:
        # Una pata de traspaso sola no significa nada: la entrada sin salida no
        # tiene coste que heredar. Se borran las dos.
        row = c.execute("SELECT side, traspaso_id FROM movements WHERE id=?", (mid,)).fetchone()
        if row and row[0] in _TRASPASO_SIDES and row[1]:
            c.execute("DELETE FROM movements WHERE traspaso_id=? AND side IN (?, ?)",
                      (row[1], *_TRASPASO_SIDES))
        else:
            c.execute("DELETE FROM movements WHERE id=?", (mid,))
    return jsonify(_cartera_payload())


@app.route("/api/cartera/<int:mid>", methods=["PATCH"])
def api_cartera_edit(mid):
    """Corregir un movimiento en su sitio.

    Antes sólo se podía borrar y volver a teclear, y eso convertía el error más
    común de todos —un dedazo en el precio— en un borrado sobre el único estado
    de esta aplicación que no se puede reconstruir desde ningún sitio. Un fallo
    a mitad de camino dejaba el libro con un movimiento MENOS.

    Sólo se tocan los campos que vienen; lo que no viaja en el cuerpo se queda
    como estaba. Un campo presente pero ilegible es un error, no un cero: quien
    escribe `precio: "abc"` no está pidiendo que su compra pase a valer nada.
    """
    d = request.get_json(force=True, silent=True) or {}
    with _cartera_conn() as c:
        row = c.execute("SELECT id,date,ticker,name,kind,side,quantity,price,fee,note,"
                        "div_pais,ret_origen,ret_es,cuenta FROM movements WHERE id=?",
                        (mid,)).fetchone()
        if row is None:
            return jsonify({"error": "ese movimiento ya no existe"}), 404
        cols = ("id", "date", "ticker", "name", "kind", "side", "quantity", "price", "fee", "note",
                "div_pais", "ret_origen", "ret_es", "cuenta")
        cur = dict(zip(cols, row, strict=True))
        # Un traspaso son dos filas enlazadas cuyo coste sale del libro: editar
        # una sola las descuadraría. Se borra (las dos) y se vuelve a apuntar.
        if cur["side"] in _TRASPASO_SIDES or (
                "side" in d and _norm_side(d["side"]) in _TRASPASO_SIDES):
            return jsonify({"error": "un traspaso no se edita: se borra entero y se "
                                     "vuelve a apuntar"}), 400

        upd = {}
        campo_es = {"quantity": "cantidad", "price": "precio", "fee": "comisión"}
        qty_raw = None
        for f in ("quantity", "price", "fee"):
            if f in d:
                v = _num(d[f])
                if v is None:
                    return jsonify({"error": f"«{campo_es[f]}» no es un número"}), 400
                if f == "quantity":
                    # El SIGNO se guarda aparte antes de perderlo: es lo que
                    # desempata el lado cuando la palabra que llega no está en
                    # el vocabulario, y la base guarda siempre el valor absoluto.
                    qty_raw = v
                upd[f] = abs(v) if f != "fee" else v
        if "date" in d:
            upd["date"] = _norm_date(d["date"]) if d["date"] else ""
        if "note" in d:
            upd["note"] = str(d["note"]).strip()
        if "side" in d:
            # La cantidad que manda es la NUEVA si viene en la misma edición: el
            # signo de la vieja no dice nada del movimiento que se está guardando.
            upd["side"] = _norm_side(d["side"], qty_raw if qty_raw is not None else cur["quantity"])
        if "ticker" in d and str(d["ticker"]).strip():
            tk = str(d["ticker"]).strip().upper()
            name, kind = str(d.get("name", "")).strip(), str(d.get("kind", "")).strip()
            if not d.get("symbol"):            # ISIN o texto libre -> símbolo
                sym, rn, kd = _resolve_symbol(tk)
                if sym:
                    tk, kind, name = sym, (kind or kd), (name or rn)
            if tk != cur["ticker"]:
                # Cambiar de instrumento y quedarse el nombre viejo deja una fila
                # que dice una cosa y vale otra. Si no llega nombre nuevo, se
                # borra el anterior antes que heredarlo.
                upd["ticker"], upd["name"] = tk, name
            elif name:
                upd["name"] = name
            upd["kind"] = _instrument_kind(tk, kind or cur["kind"])

        # El desglose del dividendo y el gasto (F3) se resuelven con el lado
        # FINAL: cambiar un dividendo a venta borra su desglose, y un gasto se
        # queda siempre con cantidad y comisión 0.
        lado = upd.get("side", cur["side"])
        if "cuenta" in d or (cur["cuenta"] and lado != cur["side"]):
            try:
                upd["cuenta"] = _norm_cuenta(d.get("cuenta", cur["cuenta"]), lado)
            except ValueError as e:
                return jsonify({"error": str(e)}), 400
        if lado == "gasto":
            upd["quantity"], upd["fee"] = 0.0, 0.0
        if lado == "liberadas":
            upd["price"], upd["fee"] = 0.0, 0.0
        if lado == "recompensa":
            motivo = _motivo_no_recompensa(upd.get("kind", cur["kind"]) or "")
            if motivo:
                return jsonify({"error": motivo}), 400
            upd["kind"], upd["fee"] = "Cripto", 0.0
        if lado != cur["side"] or any(k in d for k in ("div_pais", "ret_origen", "ret_es")) \
                or ("fee" in upd and lado == "div"):
            try:
                desg, fee = _desglose_dividendo(d, lado, upd.get("fee", cur["fee"]), cur)
            except ValueError as e:
                return jsonify({"error": str(e)}), 400
            upd.update(desg)
            if lado == "div":
                upd["fee"] = fee

        if not upd:
            return jsonify(_cartera_payload())
        sets = ", ".join(f"{k}=?" for k in upd)
        c.execute(f"UPDATE movements SET {sets} WHERE id=?", (*upd.values(), mid))
    if "ticker" in upd:
        _seed_geo_async(_geo_unknown([upd["ticker"]]))
    return jsonify(_cartera_payload())


@app.route("/api/cartera/ter", methods=["POST"])
def api_cartera_ter():
    """Declarar el TER de un instrumento, en porcentaje anual.

    Se guarda en su propia tabla y sobrevive a que se borren todos los
    movimientos de ese activo: el folleto de un fondo no cambia porque tú lo
    vendas, y volver a teclearlo al recomprarlo sería trabajo repetido para un
    dato que no ha variado.
    """
    d = request.get_json(force=True, silent=True) or {}
    tk = str(d.get("ticker", "")).strip().upper()
    if not tk:
        return jsonify({"error": "falta el instrumento"}), 400
    raw = d.get("ter")
    if raw in (None, ""):
        ter = None                                  # borrar es declarar que no se sabe
    else:
        ter = _num(raw)
        if ter is None or ter < 0 or ter > 10:
            # Un TER por encima del 10% anual no existe; casi siempre es un
            # 0,12 tecleado como 12. Rechazarlo evita que el coste proyectado
            # a veinte años salga por las nubes y nadie entienda por qué.
            return jsonify({"error": "el TER va en % anual (p. ej. 0,12). "
                                     "Fuera del rango 0–10 no es un TER."}), 400
    with _cartera_conn() as c:
        if ter is None:
            c.execute("UPDATE instrument_meta SET ter=NULL, ter_source=NULL, "
                      "ter_date=NULL WHERE ticker=?", (tk,))
            c.execute("DELETE FROM instrument_meta WHERE ter IS NULL AND target IS NULL")
        else:
            fuente = str(d.get("source", "")).strip() or "declarado a mano"
            hoy = time.strftime("%Y-%m-%d")
            c.execute("INSERT INTO instrument_meta(ticker,ter,ter_source,ter_date) "
                      "VALUES(?,?,?,?) ON CONFLICT(ticker) DO UPDATE SET "
                      "ter=excluded.ter, ter_source=excluded.ter_source, "
                      "ter_date=excluded.ter_date", (tk, ter, fuente, hoy))
    return jsonify(_cartera_payload())


@app.route("/api/cartera/objetivo", methods=["POST"])
def api_cartera_objetivo():
    """Peso objetivo de un instrumento, en % de la cartera.

    Vive en la misma tabla que el TER porque es lo mismo: una decisión sobre el
    INSTRUMENTO que no se puede deducir de los movimientos. Los objetivos no
    tienen que sumar 100 exacto — el reparto los normaliza — porque exigirlo
    sería pedir una aritmética que nadie hace a mano.
    """
    d = request.get_json(force=True, silent=True) or {}
    tk = str(d.get("ticker", "")).strip().upper()
    if not tk:
        return jsonify({"error": "falta el instrumento"}), 400
    raw = d.get("target")
    if raw in (None, ""):
        tgt = None
    else:
        tgt = _num(raw)
        if tgt is None or tgt < 0 or tgt > 100:
            return jsonify({"error": "el peso objetivo va en % de la cartera (0–100)"}), 400
    with _cartera_conn() as c:
        c.execute("INSERT INTO instrument_meta(ticker,target) VALUES(?,?) "
                  "ON CONFLICT(ticker) DO UPDATE SET target=excluded.target", (tk, tgt))
        # Una fila que ya no dice nada se borra: si no, la tabla acumula
        # instrumentos fantasma que nadie volverá a mirar.
        c.execute("DELETE FROM instrument_meta WHERE ter IS NULL AND target IS NULL")
    return jsonify(_cartera_payload())


def _cartera_aportaciones():
    """Calendario de aportaciones: qué entró, qué salió y qué se cobró, por mes.

    Sale de la MISMA reconstrucción que la rentabilidad, así que no puede
    discrepar de ella. Y mide lo que se despliega en TÍTULOS, no lo que entra
    en la cuenta del bróker: este programa no ve transferencias, sólo compras.
    Un mes con dinero parado en efectivo aparece aquí como un mes sin aportar,
    y eso hay que decirlo en vez de dejar que se lea como otra cosa.
    """
    r = _reconstruct_portfolio("SPY")
    if r.get("empty"):
        return {"rows": [], "stats": _contrib_stats([]), "empty": True,
                "base": BASE_CCY}
    fechas = [str(d)[:10] for d in r["idx"]]
    filas = _monthly_flows(fechas, [float(x) for x in r["flows"]],
                           [float(x) for x in r["divs"]])
    hoy = str(pd.Timestamp.today().normalize())[:7]
    return {"rows": filas, "stats": _contrib_stats(filas, today=hoy),
            "empty": False, "excluded": r["excluded"], "base": BASE_CCY}


@app.route("/api/cartera/aportaciones")
def api_cartera_aportaciones():
    try:
        return _json_response(_cartera_aportaciones(), max_age=0)
    except Exception as e:
        return jsonify({"error": str(e)}), 502


@app.route("/api/cartera/plan", methods=["POST"])
def api_cartera_plan():
    """Declarar el objetivo propio: capital, horizonte y aportación prevista.

    Los tres son opcionales y borrables. Un campo vacío significa «no lo he
    decidido», que no es lo mismo que cero: por eso se guarda NULL y no 0, y
    por eso el progreso correspondiente desaparece en vez de salir a cero.
    """
    d = request.get_json(force=True, silent=True) or {}
    campos, limites = {}, {"capital": (0, 1e12), "horizon_years": (0, 100),
                           "monthly": (0, 1e9), "pending_losses": (0, 1e9)}
    es = {"capital": "capital objetivo", "horizon_years": "horizonte",
          "monthly": "aportación mensual", "pending_losses": "minusvalías pendientes"}
    for k, (lo, hi) in limites.items():
        if k not in d:
            continue
        raw = d[k]
        if raw in (None, ""):
            campos[k] = None
            continue
        v = _num(raw)
        if v is None or not (lo <= v <= hi):
            return jsonify({"error": f"«{es[k]}» fuera de rango"}), 400
        campos[k] = v
    if not campos:
        return jsonify({"error": "no llegó ningún campo"}), 400
    with _cartera_conn() as c:
        c.execute("INSERT INTO portfolio_goal(id) VALUES(1) "
                  "ON CONFLICT(id) DO NOTHING")
        sets = ", ".join(f"{k}=?" for k in campos)
        (antes,) = c.execute("SELECT pending_losses FROM portfolio_goal WHERE id=1").fetchone()
        c.execute(f"UPDATE portfolio_goal SET {sets} WHERE id=1", tuple(campos.values()))
        # El formulario del plan manda TODOS sus campos en cada guardado. Solo un
        # cambio real del número toca el saldo «sin año»: si no, guardar el
        # capital objetivo resucitaría un saldo que se borró o se fechó a mano.
        if "pending_losses" in campos and campos["pending_losses"] != antes:
            _reflejar_minusvalias_del_plan(c, campos["pending_losses"])
        # Un plan sin ningún campo declarado se borra: así `_portfolio_goal`
        # devuelve None y la pantalla vuelve a ofrecer declararlo, en vez de
        # enseñar una ficha vacía que parece rota.
        c.execute("DELETE FROM portfolio_goal WHERE capital IS NULL "
                  "AND horizon_years IS NULL AND monthly IS NULL "
                  "AND pending_losses IS NULL")
    return jsonify(_cartera_estado())


def _cartera_estado(benchmark: str = "SPY"):
    """El bloque de cabecera: qué tengo, cómo voy, y qué merece una mirada.

    Junta en una sola llamada lo que si no serían cinco, porque es lo que se
    lee en los primeros diez segundos y no puede aparecer a trozos.

    LA COBERTURA ES LA PIEZA QUE HACE HONESTO A TODO LO DEMÁS. Rentabilidad,
    caída y correlación se calculan sobre las posiciones que tienen serie de
    precios utilizable; si eso es el 70% del patrimonio, esas cifras describen
    ese 70%. Publicarlas sin decirlo las convierte en una afirmación sobre la
    cartera entera que nadie ha comprobado. `benchmark` es el índice elegido
    en pantalla, y fija la rejilla diaria de TODO, no sólo la comparación.
    """
    p = _cartera_payload()
    s = p["summary"]
    abiertas = [x for x in p["positions"] if x["qty"] > 1e-9]
    valoradas = [x for x in abiertas if x["valued"]]
    total = sum(x["market_value"] for x in valoradas) or 0.0

    # ¿De qué posiciones hay serie utilizable? Es el hecho que gobierna la
    # entrada al gráfico, a la rentabilidad y a la correlación. Pasa por
    # `_serie_de`: lo que la gráfica pinta con la serie de un hermano cuenta
    # aquí también, o la cabecera anunciaría «sin histórico» sobre líneas que
    # el gráfico dibuja perfectamente.
    con_hist = {}
    for x in abiertas:
        try:
            serie = _serie_de(x["ticker"])[0]
            con_hist[x["ticker"]] = bool(serie is not None and len(serie))
        except Exception:
            con_hist[x["ticker"]] = False

    def cuota(pred):
        v = sum(x["market_value"] for x in valoradas if pred(x))
        return round(v / total * 100, 1) if total > 1e-9 else None

    # La zona se lee de la caché y NO se fuerza: calcularla aquí obligaría a
    # descargar 25 años por instrumento antes de pintar la cabecera. Con la
    # caché fría el dato es `None` —«todavía no lo sé»— y nunca 0%, que diría
    # «ninguna tiene zona» y es una afirmación distinta y falsa.
    zonas_vistas = sum(1 for x in valoradas
                       if (_zone_cache.get(x["ticker"].upper().strip()) or (0, {}))[1].get("zone"))
    cobertura = {
        "analisis": cuota(lambda x: con_hist.get(x["ticker"])),
        "ter": cuota(lambda x: x.get("ter") is not None),
        "zona": (cuota(lambda x: (_zone_cache.get(x["ticker"].upper().strip()) or (0, {}))[1].get("zone"))
                 if zonas_vistas else None),
        "valorado": (round(len(valoradas) / len(abiertas) * 100, 1) if abiertas else None),
        "sin_valorar": len(abiertas) - len(valoradas),
    }

    # El índice con el que se compara viene de quien mira, no fijo: la casilla
    # «Frente a X» de esta tarjeta y la de Rentabilidad tienen que decir lo
    # mismo. El del año va con el mismo, aunque no lo enseñe, porque la rejilla
    # diaria se construye sobre el calendario del índice y dos índices distintos
    # darían dos TWR ligeramente distintos para la misma cartera.
    rend = ytd = corr = None
    try:
        rend = _cartera_returns(benchmark)
    except Exception:
        pass
    try:
        ytd = _cartera_returns(benchmark, rango="ytd")
    except Exception:
        pass
    try:
        # El MISMO índice: este `eff_n_corr` es el del aviso de «apuestas
        # independientes», y la tarjeta de Diversificación usa el elegido.
        corr = _cartera_correlacion(benchmark=benchmark, payload=p)
    except Exception:
        pass

    aport = None
    try:
        aport = _cartera_aportaciones()
    except Exception:
        pass

    # Capital aportado NETO: lo desplegado menos lo retirado. `invested` no
    # sirve para esto — es el coste de lo que sigue abierto, y una posición
    # cerrada con beneficio desaparece de ahí como si nunca se hubiera aportado.
    flujos = (rend or {}).get("flows") or {}
    aportado = (round(flujos.get("aportado", 0.0) - flujos.get("retirado", 0.0), 2)
                if flujos else None)

    # Lo que tengo incluye los futuros a su valor de hoy; la cobertura y los
    # análisis de arriba siguen sobre el libro, que es de lo que hay series.
    fut, fut_err = _futuros_vivos()
    _, ajustes = _ajuste_margen(valoradas, fut)
    con_fut = total - sum(a["minus_eur"] for a in ajustes) + (fut["value_eur"] if fut else 0.0)

    goal = _portfolio_goal()
    doce = None
    if aport and aport.get("rows"):
        doce = round(sum(r["in"] for r in aport["rows"][-12:]), 2)
    plan = _goal_progress(goal, con_fut, doce)

    try:
        splits = _cartera_splits(payload=p).get("pending") or []
    except Exception:
        splits = []
    hechos = {
        "splits": splits,
        "total": total,
        "positions": [{**x, "has_history": con_hist.get(x["ticker"], False)}
                      for x in abiertas],
        "n_undated": s.get("n_undated", 0),
        "months_since_contribution": (aport or {}).get("stats", {}).get("months_since"),
        "eff_n_corr": (corr or {}).get("eff_n_corr"),
        "eff_n_weights": (corr or {}).get("eff_n_weights"),
        "coverage_pct": cobertura["analisis"],
    }
    avisos = _attention(hechos)

    t = (rend or {}).get("twr") or {}
    bt = (rend or {}).get("benchmark_twr") or {}
    vs = None
    if (rend or {}).get("twr_price_only") and bt.get("total") is not None:
        vs = round(rend["twr_price_only"]["total"] - bt["total"], 6)

    return {
        "value": round(con_fut, 2),
        "spot_value": round(total, 2),
        "futures": fut,
        "futures_error": fut_err,
        "futures_adjust": ajustes,
        "contributed": aportado,
        "result": s.get("total_return"),
        "twr": t.get("total"), "twr_annualized": t.get("annualized"),
        "tir": (rend or {}).get("tir"),
        "annualizable": (rend or {}).get("annualizable", False),
        "ytd": ((ytd or {}).get("twr") or {}).get("total"),
        "ytd_from": (ytd or {}).get("from"),
        "benchmark_ticker": (rend or {}).get("benchmark_ticker", benchmark),
        "sessions_ticker": (rend or {}).get("sessions_ticker"),
        "vs_benchmark": vs,
        "drawdown": (rend or {}).get("drawdown"),
        "volatility": (rend or {}).get("volatility"),
        "coverage": cobertura,
        "attention": avisos,
        "n_attention": len([a for a in avisos if a["level"] == "warn"]),
        "goal": plan,
        "n_positions": len(abiertas),
        "base": BASE_CCY,
    }


@app.route("/api/cartera/estado")
def api_cartera_estado():
    bench = request.args.get("benchmark", "SPY")
    try:
        return _json_response(_cartera_estado(bench), max_age=0)
    except Exception as e:
        return jsonify({"error": str(e)}), 502


@app.route("/api/cartera/simular-venta")
def api_cartera_simular_venta():
    """Qué dejaría una venta: lo exacto del libro y lo estimado de la ley.

    Desde F8 el cálculo es `cartera.irpf.simulador`: la venta hipotética se
    añade al libro y se pasa por el mismo FIFO fiscal (por ISIN) y el mismo
    ejercicio que la pantalla «Ejercicio fiscal», con sus cajones, el 25 %, el
    arrastre de los saldos apuntados y la pérdida diferida. Las claves de antes
    (`qty`, `result`, `tax`…) se conservan, con el mismo significado, y se
    derivan de esa diferencia; el detalle va en `simulacion` y `escenarios`.

    `other_gains` son ganancias del año FUERA de este libro (las del libro ya
    están en el ejercicio). `pending_losses`, si se pasa, sustituye a los
    saldos apuntados por un único saldo «sin año» de ese importe.
    `date` y `date2` fijan las dos fechas a comparar; por defecto, hoy y el 1
    de enero siguiente.
    """
    tk = (request.args.get("ticker") or "").strip().upper()
    if not tk:
        return jsonify({"error": "falta el instrumento"}), 400

    p = _cartera_payload()
    pos = next((x for x in p["positions"] if x["ticker"] == tk and x["qty"] > 1e-9), None)
    if pos is None:
        return jsonify({"error": "no hay posición abierta en ese instrumento"}), 404
    if not pos.get("valued"):
        return jsonify({"error": f"esa posición no se puede valorar: {pos.get('why')}"}), 422

    def num(name, defecto=None):
        v = _num(request.args.get(name))
        return defecto if v is None else v

    qty = num("qty")
    if qty is None:
        importe = num("amount")
        # Por importe: se traduce a títulos con el ÚLTIMO precio, y se dice.
        # Un importe no es una orden: el precio al que se ejecutaría no lo sabe
        # nadie todavía.
        qty = (importe / pos["last"]) if (importe and pos.get("last")) else pos["qty"]
    # NO se recorta a lo que hay: el simulador calcula sobre los títulos que
    # existen y devuelve cuántos faltaban. Pedir 999 cuando hay 9 tiene que verse.
    qty = max(0.0, float(qty))

    hoy = str(pd.Timestamp.today().normalize())[:10]
    fechas = []
    for k in ("date", "date2"):
        raw = (request.args.get(k) or "").strip()
        if raw:
            try:
                fechas.append(datetime.date.fromisoformat(raw[:10]).isoformat())
            except ValueError:
                return jsonify({"error": f"«{k}» no es una fecha AAAA-MM-DD"}), 400
    fechas = fechas or [hoy]
    year = int(fechas[0][:4])

    movs = p["movements"]
    extra = list(_CUENTA_FE.calcular(_irpf_cuenta_eventos())["hechos"])
    ya = num("other_gains")
    auto = ya is None
    if not auto and ya > 0:
        extra.append(_irpf_hecho_externo(year, ya))
    guardadas = _minusvalias_guardadas(year)
    pend = num("pending_losses")
    if pend is not None:
        saldos = [{"id": None, "ano_origen": None, "cajon": "ganancias",
                   "importe": max(0.0, pend), "nota": "simulación"}] if pend > 0 else []
    else:
        saldos = _irpf_saldos()
        if not saldos and guardadas > 0:
            # Migración aún no hecha: el número del plan sigue mandando.
            saldos = [{"id": None, "ano_origen": None, "cajon": "ganancias",
                       "importe": guardadas, "nota": "plan"}]

    c = _irpf_comparar(movs, _Market(), fechas=fechas, ticker=tk, qty=qty,
                       price=pos["last"], fee=num("fee", 0.0), hoy=hoy,
                       saldos=saldos, extra=extra)
    s = c["escenarios"][0]
    ex, est = s["exacto"], s["estimacion"]
    res = ex["resultado"]
    tax = est["cuota"]["total"]["diferencia"]
    usadas = sum(max(0.0, a["diferencia"] or 0.0) for a in s["arrastre"]["aplicado"])
    quedan = sum(x["despues"] or 0.0 for x in s["arrastre"]["pendientes"])
    g_antes = s["exacto"]["cajones"]["ganancias"]["antes"]

    # La regla de los dos meses mirando a lo apuntado: el aviso de siempre. El
    # cálculo completo (lo que de verdad se difiere) va en `simulacion`.
    compras = [m["date"] for m in movs
               if m["ticker"] == tk and m["side"] == "buy" and m.get("date")]
    cotiza = _instrument_kind(tk, pos.get("kind") or "") != "Fondo"
    recompras = (_repurchase_risk(s["fecha"], compras, listed=cotiza)
                 if res is not None and res < 0 else [])

    return _json_response({
        # ── claves de antes, derivadas del ejercicio con y sin la venta ──
        "qty": ex["qty"], "short": ex["faltan"],
        "proceeds": ex["importe"], "cost_fifo": ex["coste"], "result": res,
        "lots": [{"qty": l["qty"], "date": l["fecha"], "cost": l["coste"],
                  "unit_cost": (None if l["coste"] is None or not l["qty"]
                                else round(l["coste"] / l["qty"], 4)),
                  "partial": bool(l.get("parcial"))} for l in ex["lotes"]],
        "losses_used": round(usadas, 2), "losses_left": round(quedan, 2),
        "taxable_base": est["base_liquidable"]["total"]["diferencia"],
        "tax": tax,
        "net": None if (tax is None or ex["importe"] is None) else round(ex["importe"] - tax, 2),
        "effective_rate": (round(tax / res * 100, 2)
                           if (tax is not None and res is not None and res > 1e-9) else None),
        "other_gains": round(max(0.0, g_antes or 0.0), 2),
        "ticker": tk, "name": pos.get("name") or tk, "ccy": pos.get("ccy"),
        "price": pos.get("last"), "fx": pos.get("fx"),
        "held": pos["qty"], "all_lots": pos.get("lots") or [],
        "other_gains_auto": auto, "year": year, "brackets_year": year,
        "losses_stored": round(float(guardadas), 2),
        "loss_note": _loss_note(res),
        "repurchase": recompras, "listed": cotiza,
        "base": BASE_CCY,
        # ── F8: el detalle ────────────────────────────────────────────────
        "simulacion": s,
        "escenarios": c["escenarios"], "diferencias": c["diferencias"],
    }, max_age=0)


def _irpf_saldos():
    with _cartera_conn() as c:
        cur = c.execute("SELECT id, ano_origen, cajon, importe, origen, nota, created "
                        "FROM irpf_saldos_pendientes ORDER BY ano_origen IS NULL, ano_origen, id")
        cols = [x[0] for x in cur.description]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


@app.route("/api/cartera/irpf/ejercicio")
def api_cartera_irpf_ejercicio():
    """El ejercicio fiscal de un año: lo exacto del libro y lo estimado, aparte.

    Los hechos salen del FIFO fiscal (`cartera.irpf.lotes`, por ISIN) y la
    integración de `cartera.irpf.ejercicio`. Los saldos apuntados a mano entran
    en el arrastre; el resto de rentas del ahorro, no, porque no se ven.
    """
    hoy = int(str(pd.Timestamp.today().normalize())[:4])
    raw = request.args.get("ano") or str(hoy)
    try:
        ano = int(raw)
    except ValueError:
        return jsonify({"error": "«año» ilegible"}), 400
    if not (1990 <= ano <= hoy + 1):
        return jsonify({"error": "«año» fuera de rango"}), 400
    movs = _cartera_payload()["movements"]
    hechos = _hechos_fiscales(movs, _Market())
    # Lo que tributa de cada disposición de la Cuenta Financia Europa entra en
    # el cajón de ganancias de su año como un hecho más (art. 95 ter.3).
    eventos = _irpf_cuenta_eventos()
    hechos += _CUENTA_FE.calcular(eventos)["hechos"]
    saldos = _irpf_saldos()
    # `hoy` decide qué ventanas de la pérdida diferida (R7) siguen abiertas.
    e = _irpf_ejercicio(hechos, ano, saldos,
                        hoy=str(pd.Timestamp.today().normalize())[:10])
    # Saldos de cripto a 31-12 por custodio (F5), para los modelos 720/721 de
    # F6. El custodio sale del `source_id`, que la carga del libro no trae.
    with _cartera_conn() as c:
        origen = dict(c.execute("SELECT id, source_id FROM movements"))
    e["cripto"]["saldos"] = _irpf_cripto.saldos_fin_de_ano(
        [dict(m, source_id=origen.get(m["id"])) for m in movs], ano, _Market(),
        hoy=str(pd.Timestamp.today().normalize())[:10])
    entidades, declarados = _irpf_entidades(), _irpf_declarados()
    e["informativas"] = _irpf_modelos_720_721(
        [dict(m, source_id=origen.get(m["id"])) for m in movs], ano, _Market(),
        entidades={x["clave"]: x for x in entidades}, declarados=declarados,
        hoy=str(pd.Timestamp.today().normalize())[:10])
    e["cuenta_fe"] = _CUENTA_FE.del_ano(eventos, movs, ano, _Market(),
                                        hoy=str(pd.Timestamp.today().normalize())[:10],
                                        hechos=hechos)
    if e["cuenta_fe"]["hay"]:
        e["supuestos"].extend(_CUENTA_FE.SUPUESTOS)
        e["avisos"].extend(e["cuenta_fe"]["avisos"])
    del_ano = [_hecho_publico(h) for h in hechos if h.get("ano") == ano]
    return _json_response({
        **e,
        "entidades": entidades, "declarados": declarados,
        "transmisiones": [h for h in del_ano if h["tipo"] == "transmision"],
        "rendimientos": [h for h in del_ano if h["tipo"] in ("dividendo", "gasto")],
        "saldos": saldos,
        "anos": sorted({h["ano"] for h in hechos if h.get("ano")} | {hoy}),
        "base": BASE_CCY,
    }, max_age=0)


def _irpf_cuenta_eventos():
    with _cartera_conn() as c:
        cur = c.execute("SELECT id, fecha, tipo, importe, valor_liquidativo, nota "
                        "FROM irpf_cuenta_fe ORDER BY fecha, id")
        cols = [x[0] for x in cur.description]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


@app.route("/api/cartera/irpf/cuenta-fe", methods=["POST"])
def api_cartera_irpf_cuenta_fe():
    """Aportación o disposición de la Cuenta Financia Europa (F7, art. 95 ter).

    `{tipo: aportacion|disposicion, fecha, importe, valor_liquidativo, nota}` la
    apunta; `{id, delete: true}` la quita. Antes de guardar se recorre la cuenta
    entera con el cambio: si deja una aportación por encima de 150.000 €
    pendientes o una disposición sin valor liquidativo, se rechaza y no se
    guarda nada. El borrado también se comprueba, porque quitar una disposición
    devuelve aportaciones a «pendientes» y puede pasar del límite.
    """
    d = request.get_json(force=True, silent=True) or {}
    eventos = _irpf_cuenta_eventos()
    if d.get("delete"):
        sid = d.get("id")
        if isinstance(sid, bool) or not str(sid or "").isdigit():
            return jsonify({"error": "«id» ilegible"}), 400
        if not any(e["id"] == int(sid) for e in eventos):
            return jsonify({"error": "no hay ningún movimiento de la cuenta con ese «id»"}), 404
        resto = [e for e in eventos if e["id"] != int(sid)]
        err = _CUENTA_FE.calcular(resto)["errores"]
        if err:
            return jsonify({"error": err[0]["error"]}), 400
        with _cartera_conn() as c:
            c.execute("DELETE FROM irpf_cuenta_fe WHERE id=?", (int(sid),))
        return jsonify({"eventos": _irpf_cuenta_eventos()})
    tipo = str(d.get("tipo") or "")
    if tipo not in ("aportacion", "disposicion"):
        return jsonify({"error": "«tipo» ha de ser aportacion o disposicion"}), 400
    fecha = _norm_date(d.get("fecha")) if d.get("fecha") else ""
    importe = _num(d.get("importe"))
    if not fecha or importe is None or not (0 < importe <= 1e9):
        return jsonify({"error": "fecha e importe positivo son obligatorios"}), 400
    vl = _num(d.get("valor_liquidativo")) if tipo == "disposicion" else None
    nuevo = {"id": 10**12, "tipo": tipo, "fecha": fecha, "importe": importe,
             "valor_liquidativo": vl}
    err = _CUENTA_FE.calcular([*eventos, nuevo])["errores"]
    if err:
        return jsonify({"error": err[0]["error"]}), 400
    with _cartera_conn() as c:
        c.execute("INSERT INTO irpf_cuenta_fe(fecha, tipo, importe, valor_liquidativo, nota) "
                  "VALUES(?,?,?,?,?)", (fecha, tipo, importe, vl,
                                        str(d.get("nota") or "").strip()[:200] or None))
    return jsonify({"eventos": _irpf_cuenta_eventos()})


def _irpf_entidades():
    with _cartera_conn() as c:
        return [{"clave": k, "entidad": e, "pais": p} for k, e, p in
                c.execute("SELECT clave, entidad, pais FROM irpf_entidades ORDER BY clave")]


def _irpf_declarados():
    with _cartera_conn() as c:
        return [{"ano": a, "modelo": m, "bloque": b, "valor": v} for a, m, b, v in
                c.execute("SELECT ano, modelo, bloque, valor FROM irpf_720_declarado "
                          "ORDER BY ano, modelo, bloque")]


@app.route("/api/cartera/irpf/entidades", methods=["POST"])
def api_cartera_irpf_entidades():
    """Dónde está custodiado un valor (o una cripto): entidad y país (F6).

    `{clave, entidad, pais}` lo apunta o lo cambia; `{clave, delete: true}` lo
    quita. La clave es el ticker, o `custodio:<nombre>` para un custodio de
    monedas virtuales. El país va en ISO de dos letras: es lo que decide si
    cuenta para el 720/721 (ES no cuenta).
    """
    d = request.get_json(force=True, silent=True) or {}
    clave = str(d.get("clave") or "").strip()
    clave = clave if clave.lower().startswith("custodio:") else clave.upper()
    if not clave or len(clave) > 80:
        return jsonify({"error": "falta la «clave» (ticker o custodio:NOMBRE)"}), 400
    with _cartera_conn() as c:
        if d.get("delete"):
            if not c.execute("DELETE FROM irpf_entidades WHERE clave=?", (clave,)).rowcount:
                return jsonify({"error": "no hay ninguna entidad con esa «clave»"}), 404
            return jsonify({"entidades": _irpf_entidades()})
        try:
            pais = _norm_pais(d.get("pais"))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        if pais is None:
            return jsonify({"error": "falta el país de la entidad"}), 400
        entidad = str(d.get("entidad") or "").strip()[:120] or None
        c.execute("INSERT INTO irpf_entidades(clave, entidad, pais) VALUES(?,?,?) "
                  "ON CONFLICT(clave) DO UPDATE SET entidad=excluded.entidad, "
                  "pais=excluded.pais", (clave, entidad, pais))
    return jsonify({"entidades": _irpf_entidades()})


_BLOQUES_720 = {("720", "cuentas"), ("720", "valores"), ("720", "inmuebles"),
                ("721", "monedas_virtuales")}


@app.route("/api/cartera/irpf/declarado", methods=["POST"])
def api_cartera_irpf_declarado():
    """El valor que determinó una declaración 720/721 ya presentada (F6).

    `{ano, modelo, bloque, valor}` lo apunta (o lo cambia); con `delete: true`
    lo quita. Es la referencia de la regla de los 20.000 € del año siguiente.
    """
    d = request.get_json(force=True, silent=True) or {}
    modelo, bloque = str(d.get("modelo") or ""), str(d.get("bloque") or "")
    if (modelo, bloque) not in _BLOQUES_720:
        return jsonify({"error": "«modelo» y «bloque» no reconocidos"}), 400
    hoy = int(str(pd.Timestamp.today().normalize())[:4])
    try:
        if isinstance(d.get("ano"), bool):
            raise ValueError
        ano = int(str(d.get("ano")))
    except ValueError:
        return jsonify({"error": "«año» ilegible"}), 400
    if not (2012 <= ano <= hoy):
        return jsonify({"error": "«año» fuera de rango"}), 400
    with _cartera_conn() as c:
        if d.get("delete"):
            if not c.execute("DELETE FROM irpf_720_declarado WHERE ano=? AND modelo=? "
                             "AND bloque=?", (ano, modelo, bloque)).rowcount:
                return jsonify({"error": "no hay ninguna declaración apuntada así"}), 404
            return jsonify({"declarados": _irpf_declarados()})
        valor = _num(d.get("valor"))
        if valor is None or not (0 <= valor <= 1e10):
            return jsonify({"error": "«valor» fuera de rango"}), 400
        c.execute("INSERT INTO irpf_720_declarado(ano, modelo, bloque, valor) VALUES(?,?,?,?) "
                  "ON CONFLICT(ano, modelo, bloque) DO UPDATE SET valor=excluded.valor",
                  (ano, modelo, bloque, valor))
    return jsonify({"declarados": _irpf_declarados()})


@app.route("/api/cartera/irpf/saldos", methods=["POST"])
def api_cartera_irpf_saldos():
    """Alta, cambio o baja de un saldo negativo pendiente de ejercicios anteriores.

    `{ano_origen, cajon, importe, nota}` da de alta (o cambia, con `id`);
    `{id, delete: true}` lo borra. Un año vacío es «sin año»: se acepta, y el
    ejercicio avisa de que su caducidad no se puede calcular.
    """
    d = request.get_json(force=True, silent=True) or {}
    sid = d.get("id")
    if sid is not None and (isinstance(sid, bool) or not str(sid).isdigit()):
        return jsonify({"error": "«id» ilegible"}), 400
    if d.get("delete"):
        if sid is None:
            return jsonify({"error": "falta el «id» del saldo"}), 400
        with _cartera_conn() as c:
            if not c.execute("DELETE FROM irpf_saldos_pendientes WHERE id=?",
                             (int(sid),)).rowcount:
                return jsonify({"error": "no hay ningún saldo con ese «id»"}), 404
        return jsonify({"saldos": _irpf_saldos()})

    hoy = int(str(pd.Timestamp.today().normalize())[:4])
    raw = d.get("ano_origen")
    if raw in (None, ""):
        ano = None
    else:
        try:
            if isinstance(raw, bool):
                raise ValueError
            ano = int(str(raw))
        except ValueError:
            return jsonify({"error": "«año de origen» ilegible"}), 400
        if not (1990 <= ano <= hoy):
            return jsonify({"error": "«año de origen» fuera de rango"}), 400
    cajon = str(d.get("cajon") or "")
    if cajon not in _IRPF_CAJONES:
        return jsonify({"error": "«cajón» tiene que ser ganancias o rendimientos"}), 400
    importe = _num(d.get("importe"))
    if importe is None or not (0 < importe <= 1e9):
        return jsonify({"error": "«importe» fuera de rango"}), 400
    nota = str(d.get("nota") or "").strip()[:200] or None
    with _cartera_conn() as c:
        if sid is None:
            c.execute("INSERT INTO irpf_saldos_pendientes(ano_origen, cajon, importe, nota) "
                      "VALUES(?,?,?,?)", (ano, cajon, importe, nota))
        # Un saldo editado aquí pasa a ser «manual»: deja de ser el reflejo del
        # campo del plan, y guardar el plan ya no lo pisa.
        elif not c.execute("UPDATE irpf_saldos_pendientes SET ano_origen=?, cajon=?, "
                           "importe=?, nota=?, origen='manual' WHERE id=?",
                           (ano, cajon, importe, nota, int(sid))).rowcount:
            return jsonify({"error": "no hay ningún saldo con ese «id»"}), 404
    return jsonify({"saldos": _irpf_saldos()})


@app.route("/api/cartera/divisa")
def api_cartera_divisa():
    """Exposición por divisa, en sus dos lecturas.

    La de COTIZACIÓN es exacta y dice poco: un fondo mundial cotizado en euros
    sale aquí al 100% en euros y dentro lleva dos tercios de dólares. La
    ECONÓMICA se deriva de la transparencia por países que ya hace el mapa, y
    es la que responde de qué depende el patrimonio de verdad.

    Se devuelven las dos porque cada una engaña por su lado si va sola.
    """
    p = _cartera_payload()
    cotiza = _ccy_quote(p["positions"], base=BASE_CCY)
    try:
        abiertas = [x for x in p["positions"] if x["qty"] > 1e-9]
        res = geo.country_exposure(abiertas, geo.load_table())
        economica = _ccy_economic(res.get("countries") or [],
                                  mapped_eur=res.get("mapped_eur"),
                                  base=BASE_CCY)
        economica["portfolio_eur"] = p["summary"]["market_value"]
        economica["no_geography_eur"] = res.get("no_geography_eur")
    except Exception as e:
        economica = {"error": str(e)}
    return _json_response({"quote": cotiza, "economic": economica,
                           "base": BASE_CCY}, max_age=0)


def _cartera_splits(payload=None):
    """Splits posteriores a alguna compra y todavía sin resolver.

    Se detecta, se enseña QUÉ cambiaría y se espera. El programa no puede saber
    si la cantidad del libro ya está en la escala nueva —«10 títulos» es el
    mismo número antes y después—, así que decidir por su cuenta sería
    reescribir el libro de alguien sobre una suposición.
    """
    p = payload or _cartera_payload()
    abiertas = [x for x in p["positions"] if x["qty"] > 1e-9]
    with _cartera_conn() as c:
        ack = {}
        for tk, fecha in c.execute("SELECT ticker, split_date FROM split_ack"):
            ack.setdefault(tk, set()).add(fecha)

    filas, sin_mirar = [], []
    for pos in abiertas:
        tk = pos["ticker"]
        sp = _splits_of(tk)
        if sp is None:
            sin_mirar.append(tk)
            continue
        movs = [m for m in p["movements"] if m["ticker"] == tk]
        for s in _splits_pending(movs, sp, acked=ack.get(tk, ())):
            prev = _splits_preview(movs, s)
            filas.append({**s, "ticker": tk, "name": pos.get("name") or tk,
                          "rows": prev, "cost_ok": _cost_ok(prev),
                          "qty_now": pos["qty"],
                          "qty_if_applied": round(pos["qty"] * s["ratio"], 6)})
    return {"pending": filas, "unchecked": sin_mirar,
            "n": len(filas), "base": BASE_CCY}


@app.route("/api/cartera/splits")
def api_cartera_splits():
    try:
        return _json_response(_cartera_splits(), max_age=0)
    except Exception as e:
        return jsonify({"error": str(e)}), 502


@app.route("/api/cartera/splits", methods=["POST"])
def api_cartera_splits_resolver():
    """Aplicar un split al libro, o marcarlo como ya tenido en cuenta.

    Aplicar REESCRIBE movimientos, que es la operación más delicada de todo el
    panel. Por eso, antes de tocar nada: se saca una copia de seguridad, se
    recalcula la previsualización desde la base (no se acepta la que mandó el
    cliente, que pudo quedarse vieja) y se comprueba que el COSTE TOTAL no se
    mueve. Si esa comprobación falla, no se escribe una sola fila.
    """
    d = request.get_json(force=True, silent=True) or {}
    tk = str(d.get("ticker", "")).strip().upper()
    fecha = str(d.get("date", ""))[:10]
    accion = str(d.get("action", "")).strip()
    if not tk or not fecha or accion not in ("apply", "ack"):
        return jsonify({"error": "faltan instrumento, fecha o acción"}), 400

    if accion == "ack":
        with _cartera_conn() as c:
            c.execute("INSERT INTO split_ack(ticker,split_date,action) VALUES(?,?,?) "
                      "ON CONFLICT(ticker,split_date) DO UPDATE SET action=excluded.action",
                      (tk, fecha, "ack"))
        return jsonify(_cartera_payload())

    sp = _splits_of(tk) or []
    split = next((s for s in sp if str(s["date"])[:10] == fecha), None)
    if split is None:
        return jsonify({"error": "ese split no consta en la fuente de datos"}), 404

    with _cartera_conn() as c:
        cur = c.execute("SELECT id,date,ticker,side,quantity,price FROM movements "
                        "WHERE ticker=?", (tk,))
        cols = [x[0] for x in cur.description]
        movs = [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]

    filas = _splits_preview(movs, split)
    if not filas:
        return jsonify({"error": "no hay movimientos anteriores a ese split"}), 400
    if not _cost_ok(filas):
        # Cinturón: el ajuste sólo es seguro porque no mueve el coste. Si aquí
        # no cuadra, escribir sería dejar el libro peor de lo que estaba.
        return jsonify({"error": "el ajuste no conserva el coste total; "
                                 "no se ha tocado nada"}), 409

    # Copia ANTES de reescribir. Es la única operación del panel que modifica
    # movimientos ya apuntados, y el libro es el único estado que no se puede
    # reconstruir desde ninguna parte. Si la copia falla, se dice y se sigue:
    # negarse a aplicar por eso dejaría el libro mal para siempre, que es peor.
    copia = None
    try:
        import backup_cartera as _bk
        # Devuelve un CÓDIGO de salida, no una ruta: 0 copia nueva, 2 idéntica a
        # la anterior (que también deja el libro a salvo), 1 fallo. Se traduce
        # aquí porque un entero suelto en la respuesta no le dice nada a nadie.
        rc = _bk.make_backup(CARTERA_DB, _backup_dir(), quiet=True)
        copia = {0: "copia nueva guardada",
                 2: "ya había una copia idéntica"}.get(rc, "la copia falló")
    except Exception as e:
        copia = f"sin copia previa ({e})"

    with _cartera_conn() as c:
        c.executemany("UPDATE movements SET quantity=?, price=? WHERE id=?",
                      [(f["qty_after"], f["price_after"], f["id"]) for f in filas])
        c.execute("INSERT INTO split_ack(ticker,split_date,action) VALUES(?,?,?) "
                  "ON CONFLICT(ticker,split_date) DO UPDATE SET action=excluded.action",
                  (tk, fecha, "applied"))
    out = _cartera_payload()
    out["split_applied"] = {"ticker": tk, "date": fecha, "ratio": split["ratio"],
                            "n": len(filas), "backup": copia}
    return jsonify(out)


@app.route("/api/cartera/clases")
def api_cartera_clases():
    """Reparto por clase de activo, con la MISMA tabla que usa el mapa.

    Reusar esa clasificación y no inventar otra es la mitad del valor: dos
    taxonomías en la misma aplicación acaban discrepando, y a partir de ahí hay
    que decidir cuál vale cada vez que se mira.
    """
    p = _cartera_payload()
    try:
        tabla = (geo.load_table() or {}).get("instruments") or {}
    except Exception:
        tabla = {}
    fut, _ = _futuros_vivos()
    posiciones, _ = _ajuste_margen(p["positions"], fut)
    # Solo un valor positivo: `by_asset_class` descarta lo que vale cero o menos
    # (no es un peso), y una fila sintética así no aparecería de todos modos.
    if fut and fut["value_eur"] > 0:
        posiciones = [*posiciones, {"ticker": FUT_TICKER, "qty": 1.0, "valued": True,
                                    "market_value": fut["value_eur"]}]
        tabla = {**tabla, FUT_TICKER: {"asset_class": "futures"}}
    return _json_response(_by_asset_class(posiciones, tabla, base=BASE_CCY),
                          max_age=0)


@app.route("/api/cartera/diario")
def api_cartera_diario():
    """Cronología de hechos PROPIOS: ni noticias, ni mercado, ni pronósticos.

    Dos fuentes y ninguna más: los movimientos, que apuntó una persona, y los
    hitos de la serie de rendimiento —máximos, la peor caída y su recuperación—,
    que se derivan de precios. Que un mes no tenga nada que contar es una
    respuesta válida y no un fallo del diario.
    """
    p = _cartera_payload()
    nav = fechas = caida = None
    try:
        r = _reconstruct_portfolio("SPY")
        if not r.get("empty"):
            con_div = [float(f - d) for f, d in zip(r["flows"], r["divs"], strict=True)]
            nav = _nav_series([float(v) for v in r["port"]], con_div)
            fechas = [str(d)[:10] for d in r["idx"]]
            caida = _drawdown(nav, list(r["idx"]))
    except Exception:
        nav = fechas = caida = None
    return _json_response({"events": _diary(p["movements"], nav=nav, dates=fechas,
                                            drawdown=caida),
                           "base": BASE_CCY}, max_age=0)


@app.route("/api/cartera/rebalanceo")
def api_cartera_rebalanceo():
    """Qué comprar con una aportación para acercarse a los pesos objetivo.

    SIN VENDER NADA, y no por comodidad: en España cada venta con plusvalía es
    un hecho imponible, así que rebalancear vendiendo lo que sobra paga
    impuestos hoy para cuadrar unos decimales de peso. Comprar lo que falta con
    dinero nuevo llega al mismo sitio sin pasar por Hacienda.
    """
    try:
        cash = float(request.args.get("cash", 0) or 0)
    except (TypeError, ValueError):
        cash = 0.0
    p = _cartera_payload()
    abiertas = [x for x in p["positions"] if x["qty"] > 1e-9 and x.get("market_value")]
    actual = {x["ticker"]: x["market_value"] for x in abiertas}
    objetivos = {x["ticker"]: x["target"] for x in abiertas if x.get("target")}
    total = sum(actual.values())
    filas = []
    if objetivos and total > 0:
        suma_obj = sum(objetivos.values())
        for x in abiertas:
            tgt = objetivos.get(x["ticker"])
            if tgt is None:
                continue
            obj_norm = tgt / suma_obj * 100
            actual_pct = x["market_value"] / total * 100
            filas.append({"ticker": x["ticker"], "name": x.get("name") or x["ticker"],
                          "kind": x.get("kind") or "",
                          "now_pct": round(actual_pct, 2), "target_pct": round(obj_norm, 2),
                          "drift_pp": round(actual_pct - obj_norm, 2),
                          "drift_eur": round(x["market_value"] - obj_norm / 100 * total, 2)})
        filas.sort(key=lambda r: r["drift_pp"])
    compras = _rebalance(actual, objetivos, cash) if cash > 0 else {}
    sin_objetivo = [x["ticker"] for x in abiertas if not x.get("target")]
    return _json_response({
        "rows": filas, "buys": compras, "cash": cash,
        "total": round(total, 2),
        "targets_sum": round(sum(objetivos.values()), 2) if objetivos else 0.0,
        # Las posiciones sin objetivo NO se reparten y NO se cuentan como cero:
        # que algo no tenga peso asignado significa que nadie ha decidido, no
        # que deba desaparecer de la cartera.
        "untargeted": sin_objetivo, "base": BASE_CCY}, max_age=0)


@app.route("/api/cartera/clear", methods=["POST"])
def api_cartera_clear():
    with _cartera_conn() as c:
        c.execute("DELETE FROM movements")
    return jsonify(_cartera_payload())


# Serie y splits viven en la MISMA entrada, no en dos cachés paralelas.
# Tenerlas separadas era un fallo silencioso: `_close_series` sólo guarda los
# splits cuando FALLA su caché, así que en cuanto la de splits se desalojaba
# —tope de 64 entradas— y la de series seguía viva, `_splits_of` llamaba,
# encontraba la serie cacheada, no repoblaba nada y devolvía `None` hasta que
# expirase el TTL. El panel decía «sin consultar» para instrumentos que sí podía
# mirar, y un split podía pasar desapercibido: justo lo que la función existe
# para impedir. Compartiendo entrada, no pueden desincronizarse.
_series_cache: dict[str, tuple[float, object, list, list]] = {}


def _splits_of(ticker: str):
    """Splits declarados por la fuente, o None si aún no se sabe.

    `None` y `[]` son respuestas distintas: la primera es «no lo he mirado» y la
    segunda «no ha habido ninguno». Devolver `[]` en los dos casos haría que un
    instrumento sin consultar pareciera limpio.
    """
    t = ticker.upper().strip()
    _close_series(t)                     # rellena la entrada, sin pedir de más
    hit = _series_cache.get(t)
    return hit[2] if hit else None


def _dividends_of(ticker: str):
    """Repartos por acción que declara la fuente ([{date, amount}]), o None."""
    t = ticker.upper().strip()
    _close_series(t)                     # rellena la entrada, sin pedir de más
    hit = _series_cache.get(t)
    return hit[3] if hit and len(hit) > 3 else None


def _close_series(ticker: str):
    """Daily close series (date-indexed), cached. None if the ticker is unavailable.

    A permanent "no bars" answer (`NoHistory`) is cached like any result; a
    transient failure is NOT, so a momentary Yahoo hiccup cannot pin a position
    out of the chart for the whole TTL.
    """
    t = ticker.upper().strip()
    hit = _series_cache.get(t)
    if hit:
        age = time.time() - hit[0]
        if age < 600:
            return hit[1]
        if age < STALE_MAX:   # answer now, refresh behind the visitor's back
            _refresh_in_background(f"series|{t}", lambda: _fetch_close_series(t))
            return hit[1]
    return _fetch_close_series(t)


def _fetch_close_series(t: str):
    """Download, cache and return the daily close series for `t` (see _close_series)."""
    splits, divs = [], []
    try:
        df = fetch_daily(t, years=25)
        # Los splits llegan en la MISMA respuesta, y se guardan con la serie:
        # este es el único sitio por el que pasa el frame entero.
        splits = df.attrs.get("splits") or []
        divs = df.attrs.get("dividends") or []
        di = pd.DatetimeIndex(pd.to_datetime(df["date"]))
        if di.tz is not None:                    # Yahoo returns tz-aware -> make naive
            di = di.tz_localize(None)
        s = pd.Series(df["close"].to_numpy(float), index=di).sort_index()
        s = s[~s.index.duplicated(keep="last")]
    except NoHistory:
        s = None                                 # settled fact -> cache it
    except Exception:
        return None                              # transient -> retry next call
    _cache_put(_series_cache, t, (time.time(), s, splits, divs), cap=CACHE_MAX)
    return s


def _proxy_series(original: str, proxy: str):
    """(series, deviation) if `proxy` may stand in for `original`, else (None, why).

    Every condition is a way the substitution could be wrong, checked at RUN
    TIME rather than trusted from the table: a listing gets delisted, a share
    class is re-denominated, a symbol is recycled. A proxy that stops agreeing
    must stop being used — silently charting the wrong instrument is worse than
    charting nothing, which is the failure this whole feature exists to fix.
    """
    s = _close_series(proxy)
    if s is None or not len(s):
        return None, "el proxy tampoco tiene histórico"
    p_orig, c_orig = _quote_meta(original)
    p_prox, c_prox = _quote_meta(proxy)
    if not c_orig or not c_prox:
        return None, "sin divisa para comparar"
    if c_orig != c_prox:
        return None, f"divisa distinta ({c_orig} vs {c_prox})"
    if not p_orig or not p_prox:
        return None, "sin cotización para comparar"
    dev = abs(p_prox / p_orig - 1.0)
    if dev <= PROXY_MAX_DEV:
        return s, dev

    # Los dos precios pueden ser del MISMO instrumento y no cuadrar: una plaza
    # cierra con su cierre del día y la otra sigue imprimiendo operaciones, y en
    # un apalancado 3x eso son varios puntos de desvío a deshora. En vez de una
    # fotografía de dos instantes, la comparación se hace contra lo que el proxy
    # ha NEGOCIADO de verdad — sus últimas sesiones y lo cotizado hoy — de modo
    # que un precio atrasado del original sigue entrando mientras siga siendo del
    # mismo orden. Lo que NO entra es otra clase de participación: si el GOLD.PA
    # a mitad de precio metiera la pata, su precio no cae en esa ventana ni con
    # suerte.
    lo = hi = None
    if len(s):
        lo, hi = float(s.tail(PROXY_VENTANA).min()), float(s.tail(PROXY_VENTANA).max())
    v_lo, v_hi = _ventana(proxy)                # hoy, si su ficha está traída
    if v_lo and v_hi:
        lo = v_lo if lo is None else min(lo, float(v_lo))
        hi = v_hi if hi is None else max(hi, float(v_hi))
    if lo is not None and lo * (1 - PROXY_MAX_DEV) <= p_orig <= hi * (1 + PROXY_MAX_DEV):
        return s, dev

    return None, f"desvío de precio {dev:.1%} (máx {PROXY_MAX_DEV:.0%})"


def _serie_de(ticker: str):
    """(serie, via, motivo): la serie del propio símbolo; si no la tiene, la de un
    hermano comprobado a mano de `HISTORY_PROXY`.

    Es el ÚNICO sitio por el que pasa la decisión de prestar una serie: la
    cabecera, la correlación, las zonas y la reconstrucción pasan por aquí, y
    así dos tarjetas de la misma pantalla no pueden contar dos cosas distintas
    sobre el mismo ticker.

    `_close_series` se queda PURA —nunca devuelve un prestado— porque el panel
    DICE de quién es la serie que pinta (`via` en el resolvedor, `proxied` en la
    gráfica): si el préstamo llegase sin nombre, quien mira no podría saber qué
    instrumento está viendo.

    Devuelve:
      * `(serie, None, None)` con serie propia;
      * `(None, None, None)` sin proxy configurado;
      * `(None, via, motivo)` cuando el hermano no pasa las comprobaciones;
      * `(serie_proxy, via, None)` cuando sí las pasa.
    """
    s = _close_series(ticker)
    if s is not None and len(s):
        return s, None, None
    via = HISTORY_PROXY.get(ticker)
    if not via:
        return None, None, None
    p, info = _proxy_series(ticker, via)
    if p is None:
        return None, via, info
    return p, via, None


def _ffill_on(series, idx):
    """Reindex a price series onto idx, forward-filling to the last known close."""
    if series is None or not len(series):
        return None
    return series.reindex(series.index.union(idx)).sort_index().ffill().reindex(idx).to_numpy(float)


# Los rangos del selector. `ytd` no es un número de días: es "desde el 1 de
# enero", y resolverlo como 365 días daría otra cosa cada día del año.
RANGOS = {"1m": 30, "3m": 91, "6m": 182, "1y": 365, "3y": 1095, "5y": 1825}


def _resolver_ventana(idx, rango=None, desde=None, hasta=None):
    """(i0, i1) sobre `idx`, o (0, len-1) para todo.

    Las fechas se resuelven contra el ÚLTIMO día de la serie y no contra el
    reloj: si Yahoo aún no ha publicado la barra de hoy, un "1 mes" medido
    desde el reloj empezaría un día antes que el que se ve en la gráfica, y el
    primer punto no coincidiría con el borde del rango.
    """
    n = len(idx)
    if n == 0:
        return 0, 0
    fin = idx[-1]
    ini = None
    if desde:
        try:
            ini = pd.to_datetime(desde)
        except Exception:
            ini = None
    if ini is None and rango:
        r = str(rango).lower()
        if r == "ytd":
            ini = pd.Timestamp(year=fin.year, month=1, day=1)
        elif r in RANGOS:
            ini = fin - pd.Timedelta(days=RANGOS[r])
    if hasta:
        try:
            fin = min(fin, pd.to_datetime(hasta))
        except Exception:
            pass
    i1 = int(np.clip(idx.searchsorted(fin, side="right") - 1, 0, n - 1))
    if ini is None:
        return 0, i1
    # El primer punto es el último cierre ESTRICTAMENTE ANTERIOR al inicio del
    # tramo. Para medir lo que hizo enero hace falta el cierre del 31 de
    # diciembre: sin él, el primer día de enero no tiene contra qué medirse y su
    # rendimiento se pierde. `side="left"` y no `"right"` porque cuando la fecha
    # de inicio CAE en día hábil —el 1 de enero lo es en media Europa— `"right"`
    # se planta encima de ella en vez de en el cierre anterior, y el primer día
    # del tramo volvía a quedarse sin referencia.
    #
    # De paso, "1 año" abarca de verdad 365 días o más, y no 364, que era justo
    # el umbral por debajo del cual el panel se niega a anualizar — y dejaba el
    # preset de un año entero sin cifra anual.
    i0 = int(np.clip(idx.searchsorted(ini, side="left") - 1, 0, i1))
    return i0, i1


def _rebasar(r, i0, i1):
    """Recorta la reconstrucción a [i0, i1] y REBASA las dos líneas de referencia.

    Recortar sin más sería cosmético y engañoso. La línea del índice se
    construye desde el PRIMER movimiento de la cartera: enseñar tres meses de
    cartera contra una posición del índice sembrada hace dos años haría que la
    diferencia visible fuese casi toda historia vieja arrastrada.

    Lo que hace una ventana honesta:

      * el índice se RESIEMBRA el primer día del tramo, comprando con el valor
        que la cartera tenía ese día, y a partir de ahí recibe los mismos
        flujos que la cartera dentro del tramo;
      * "invertido" pasa a ser el capital que había al abrir la ventana más lo
        aportado dentro, de forma que arranca pegado a la cartera y el hueco
        entre las dos líneas es exactamente lo ganado EN ESE TRAMO.

    Las tres líneas salen del mismo punto, que es lo que espera cualquiera que
    elige un rango.
    """
    idx = r["idx"][i0:i1 + 1]
    port = r["port"][i0:i1 + 1]
    flujo = r["flows"][i0:i1 + 1]
    if i0 == 0:
        return idx, port, r["invested"][i0:i1 + 1], (
            None if r["bench_val"] is None else r["bench_val"][i0:i1 + 1])

    # El flujo del día i0 ya está dentro de port[i0], así que no vuelve a sumar.
    aport = np.concatenate([[0.0], np.cumsum(flujo[1:])]) if len(flujo) > 1 else np.zeros(1)
    invested = port[0] + aport

    bench = None
    bp = r.get("bprice_eur")
    if bp is not None:
        bp = bp[i0:i1 + 1]
        if np.isfinite(bp[0]) and bp[0] > 0:
            part = np.zeros(len(bp))
            part[0] = port[0] / bp[0]
            for k in range(1, len(bp)):
                extra = (flujo[k] / bp[k]) if (np.isfinite(bp[k]) and bp[k] > 0) else 0.0
                part[k] = part[k - 1] + extra
            bench = part * bp
    return idx, port, invested, bench


def _cartera_history(benchmark: str = "SPY", max_points: int = 800,
                     rango=None, desde=None, hasta=None):
    """El gráfico: la misma reconstrucción, submuestreada a `max_points`.

    El submuestreo es SÓLO para pintar. Cualquier cuenta —rentabilidad, riesgo—
    tiene que salir de `_reconstruct_portfolio`, a resolución diaria: un TWR
    calculado sobre uno de cada cuatro días coloca los flujos en el día que no
    es y encadena tramos que nunca existieron.
    """
    r = _reconstruct_portfolio(benchmark)
    if r.get("empty"):
        return r["payload"]
    i0, i1 = _resolver_ventana(r["idx"], rango, desde, hasta)
    if i1 - i0 < 1:                      # ventana sin dos puntos: no hay línea
        i0, i1 = 0, len(r["idx"]) - 1
        rango = "all"
    idx, port, invested, bench_val = _rebasar(r, i0, i1)
    step = max(1, len(idx) // max_points)
    sl = slice(None, None, step)

    def clean(a):
        return [None if not np.isfinite(x) else round(float(x), 2) for x in a[sl]]

    return {
        "dates": [d.strftime("%Y-%m-%d") for d in idx[sl]],
        "portfolio": clean(port), "invested": clean(invested),
        "benchmark": (clean(bench_val) if bench_val is not None else None),
        "benchmark_ticker": benchmark, "base": BASE_CCY,
        "range": (rango or "all"),
        # Un tramo recortado lleva el índice RESEMBRADO en su primer día, así
        # que el cliente tiene que poder decir que lo que compara empieza ahí y
        # no en la primera compra de la cartera.
        "rebased": i0 > 0,
        "first": str(r["idx"][0])[:10], "last": str(r["idx"][-1])[:10],
        # Which holdings this chart does NOT represent, so the UI can say so
        # instead of drawing a shortfall that is really a missing data feed.
        "excluded": r["excluded"], "covered": not r["excluded"],
        # Which holdings are charted through a sibling listing, and why any
        # configured proxy was refused — a borrowed series must never be
        # indistinguishable from the instrument's own.
        "proxied": r["proxied"], "proxy_refused": r["refused"],
    }


def _reconstruct_portfolio(benchmark: str = "SPY"):
    """Reconstruct the portfolio market value over time, plus a SAME-CASHFLOW
    benchmark: every buy/sell deploys/withdraws the same cash into the index.

    INVARIANT: `portfolio` and `invested` must always describe the SAME set of
    positions. A ticker Yahoo will not chart is dropped from BOTH — valuation
    and cashflow — and named in `excluded`. Dropping it from only one side is
    what made this chart disagree with the positions table by the full cost of
    the excluded holdings.
    """
    with _cartera_conn() as c:
        cur = c.execute("SELECT date,ticker,side,quantity,price,fee FROM movements ORDER BY date")
        cols = [d[0] for d in cur.description]
        movs = [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
    movs = [m for m in movs if m["date"]]
    # Los dividendos salen del carril de la compraventa ANTES de cualquier
    # cuenta. Este bucle sólo sabe de dos cosas —títulos que entran y dinero que
    # se despliega— y un dividendo no es ninguna de las dos. Cayendo por el
    # `else` de más abajo se habría tratado como una VENTA: le habría restado
    # títulos a la posición y habría sacado del benchmark un dinero que nunca se
    # retiró, así que la línea de la cartera se separaba de la tabla de
    # posiciones un poco más con cada cobro.
    #
    # Pero NO se tiran: van a su propia serie, porque la rentabilidad sí los
    # necesita. Un reparto hace caer el precio sin que se haya perdido nada, y
    # sin contarlo el TWR restaría rentabilidad en cada cobro.
    divs = [m for m in movs if m["side"] == "div"]
    # El gasto deducible (F3) tampoco es compraventa ni renta: no entra en esta
    # curva. Su único efecto es fiscal, en el ejercicio.
    movs = [m for m in movs if m["side"] not in ("div", "gasto")]
    empty = {"dates": [], "portfolio": [], "invested": [], "benchmark": None,
             "benchmark_ticker": benchmark, "base": BASE_CCY, "excluded": [],
             "covered": True, "proxied": []}
    if not movs:
        return {"empty": True, "payload": empty}
    end = pd.Timestamp.today().normalize()
    all_tickers = sorted({m["ticker"] for m in movs})
    # Price series and quote metadata for the whole book at once: this call used
    # to cost the SUM of every instrument's round trip (~1.5 s for five).
    proxies = [HISTORY_PROXY[t] for t in all_tickers if t in HISTORY_PROXY]
    _prefetch(_close_series, all_tickers + proxies + [benchmark])
    _prefetch(_quote_meta, all_tickers + proxies + [benchmark])
    series = {t: _close_series(t) for t in all_tickers}

    # A listing with no history of its own may borrow a sibling's, if the
    # sibling still passes every agreement check. Live valuation is untouched:
    # only THE SHAPE OF THE PAST comes from the proxy. `_serie_de` is the ONE
    # place that decides this, so the chart, the coverage note and this
    # reconstruction cannot end up disagreeing about whose series a holding is
    # drawn with.
    proxied, refused = [], {}
    for t in all_tickers:
        if series.get(t) is not None and len(series[t]):
            continue
        s, via, motivo = _serie_de(t)
        if via is None:
            continue                      # no own series, and no proxy either
        if s is None:
            refused[t] = f"{via}: {motivo}"
            continue
        series[t] = s
        # `_serie_de` has already passed every agreement check; the DEVIATION
        # the chart discloses is read back from the same two warm caches rather
        # than carried in the helper's return value, so one shape serves all of
        # its callers. A refusal on this re-read means a cache expired in
        # between, and the holding then reports as refused — never as a borrowed
        # series with no number behind it.
        dev = _proxy_series(t, via)[1]
        if not isinstance(dev, (int, float)):
            refused[t] = f"{via}: {dev}"
            continue
        proxied.append({"ticker": t, "via": via, "dev": round(float(dev), 5)})

    # Keep only what can be valued across the whole window, and drop the rest
    # from the cashflow too so the two lines stay comparable. "Valued" means a
    # price series AND a known currency: an unknown currency cannot be put on a
    # EUR axis, and assuming 1.0 would plot dollars as euros.
    ccy_of = {t: _instrument_ccy(t) for t in all_tickers}
    tickers = [t for t in all_tickers
               if series.get(t) is not None and len(series[t]) and ccy_of[t]]
    excluded = [t for t in all_tickers if t not in tickers]
    movs = [m for m in movs if m["ticker"] in set(tickers)]
    if not movs:
        return {"empty": True,
                "payload": dict(empty, excluded=excluded, covered=False, proxied=proxied)}

    # AFTER the filter: if the oldest movement belonged to an excluded ticker,
    # starting there would open the chart with a stretch of flat zero.
    start = pd.to_datetime(min(m["date"] for m in movs))
    tccy = {t: ccy_of[t] for t in tickers}
    bench = _close_series(benchmark)
    bccy = _instrument_ccy(benchmark)

    idx = None
    if bench is not None and len(bench):
        bi = bench.index[(bench.index >= start) & (bench.index <= end)]
        idx = bi if len(bi) >= 2 else None
    # De QUIÉN son las sesiones que se acaban usando. Si el índice no se puede
    # descargar, la rejilla cae a los calendarios de las posiciones — y entonces
    # anunciar «sesiones de <índice>» nombraría una fuente que nadie usó.
    rejilla = benchmark if idx is not None else None
    if idx is None:
        for s in series.values():
            if s is None:
                continue
            di = s.index[(s.index >= start) & (s.index <= end)]
            idx = di if idx is None else idx.union(di)
    if idx is None or len(idx) < 2:
        return {"empty": True, "payload": empty}
    idx = idx.sort_values()
    dts = pd.to_datetime([m["date"] for m in movs])
    poss = np.clip(idx.searchsorted(dts), 0, len(idx) - 1)

    # EUR-per-unit fx array aligned to idx, per currency. `None` means "not
    # knowable" and the caller must drop the ticker — the old code substituted
    # an array of 1.0 here, which is how a USD holding got charted as if euros.
    fxcache = {}

    def fx_arr(cu):
        if cu in fxcache:
            return fxcache[cu]
        base, _f = _ccy_base_factor(cu)
        s = _fx_series_eur(cu)
        if base == BASE_CCY:
            arr = np.ones(len(idx))               # genuinely EUR: 1.0 is the rate
        else:
            a = _ffill_on(s, idx) if s is not None else None
            arr = None if a is None else pd.Series(a).ffill().bfill().to_numpy(float)
            if arr is None or not np.isfinite(arr).all():
                fxcache[cu] = None
                return None
        fxcache[cu] = arr
        return arr

    # Second pass of the same invariant: a ticker whose fx series is unavailable
    # for this window leaves BOTH lines, and says so. Do it before any maths so
    # `port` and `invested` are still built from an identical set of movements.
    no_fx = [t for t in tickers if fx_arr(tccy[t]) is None]
    if no_fx:
        tickers = [t for t in tickers if t not in set(no_fx)]
        excluded = sorted(set(excluded) | set(no_fx))
        movs = [m for m in movs if m["ticker"] in set(tickers)]
        if not movs:
            return {"empty": True,
                    "payload": dict(empty, excluded=excluded, covered=False, proxied=proxied)}
        dts = pd.to_datetime([m["date"] for m in movs])
        poss = np.clip(idx.searchsorted(dts), 0, len(idx) - 1)

    port = np.zeros(len(idx))
    # La misma cuenta, guardada también por posición: la rentabilidad por tramos
    # de cada activo y el resumen del mes necesitan saber QUIÉN movió la suma.
    # `port` sigue siendo la suma de estos valores, exactamente.
    pos_t = {t: {"value": None, "flows": np.zeros(len(idx)), "divs": np.zeros(len(idx))}
           for t in tickers}
    for t in tickers:
        # Every entry here has a series, a currency, an fx array and a matching
        # cashflow. No `continue` may drop a position at this point — that is
        # precisely how valuation and cost fell out of sync.
        price = _ffill_on(series[t], idx)
        price_eur = price * fx_arr(tccy[t])                # native -> EUR (historical fx)
        qc = np.zeros(len(idx))
        for k, m in enumerate(movs):
            if m["ticker"] == t:
                qc[poss[k]] += m["quantity"] * _signo_titulos(m["side"])
        qty = np.cumsum(qc)
        val = np.where(np.isfinite(price_eur), qty * price_eur, 0.0)
        pos_t[t]["value"] = val
        port += val

    bfx = fx_arr(bccy) if bccy else None
    bprice = _ffill_on(bench, idx)
    bprice_eur = (bprice * bfx) if (bprice is not None and bfx is not None) else None
    inv_c = np.zeros(len(idx)); bsh_c = np.zeros(len(idx))
    for k, m in enumerate(movs):
        q, px, fee = m["quantity"], m["price"], (m["fee"] or 0.0)
        rate = fx_arr(tccy[m["ticker"]])[poss[k]]          # EUR at the movement date
        # Las dos patas de un traspaso son flujos internos: la salida resta el
        # valor del origen y la entrada suma el del destino, y se anulan.
        cash = ((q * px + fee) if _signo_titulos(m["side"]) > 0 else -(q * px - fee)) * rate
        inv_c[poss[k]] += cash
        pos_t[m["ticker"]]["flows"][poss[k]] += cash
        if bprice_eur is not None and np.isfinite(bprice_eur[poss[k]]) and bprice_eur[poss[k]] > 0:
            bsh_c[poss[k]] += cash / bprice_eur[poss[k]]
    invested = np.cumsum(inv_c)
    bench_val = (np.cumsum(bsh_c) * bprice_eur) if bprice_eur is not None else None

    # Los dividendos, a su propia serie y al cambio de SU día. Sólo los de
    # instrumentos que siguen dentro: si una posición quedó fuera del gráfico
    # por falta de serie o de tipo de cambio, su reparto tiene que salir con
    # ella o la rentabilidad tendría un ingreso sin el activo que lo generó.
    dentro = set(tickers)
    div_c = np.zeros(len(idx))
    for m in divs:
        if m["ticker"] not in dentro:
            continue
        pos = int(np.clip(idx.searchsorted(pd.to_datetime(m["date"])), 0, len(idx) - 1))
        rate = fx_arr(tccy[m["ticker"]])[pos]
        neto = (m["quantity"] * m["price"] - (m["fee"] or 0.0)) * rate
        div_c[pos] += neto
        pos_t[m["ticker"]]["divs"][pos] += neto

    return {"empty": False, "idx": idx, "port": port, "invested": invested,
            "pos": pos_t,
            "grid_ticker": rejilla,
            "bench_val": bench_val, "bprice_eur": bprice_eur,
            "flows": inv_c, "divs": div_c,
            "excluded": excluded, "proxied": proxied, "refused": refused,
            "tickers": tickers}


@app.route("/api/cartera/history")
def api_cartera_history():
    bench = request.args.get("benchmark", "SPY")
    try:
        return _json_response(_cartera_history(
            bench, rango=request.args.get("range"),
            desde=request.args.get("from"), hasta=request.args.get("to")), max_age=0)
    except Exception as e:
        return jsonify({"error": str(e)}), 502


def _nombres_cartera() -> dict:
    """ticker -> nombre guardado en el libro (el último no vacío)."""
    with _cartera_conn() as c:
        rows = c.execute("SELECT ticker, MAX(COALESCE(name,'')) FROM movements "
                         "GROUP BY ticker").fetchall()
    return {t: (n or t) for t, n in rows}


def _cartera_periodos(benchmark: str = "SPY") -> dict:
    """Rentabilidad de cada posición abierta en 1D / 1S / 1M / YTD / 1A / Todo.

    Sale de la MISMA reconstrucción que la gráfica, posición a posición, así que
    la suma de una columna en euros cuadra con lo que la gráfica movió en ese
    tramo. Lo que la gráfica deja fuera (sin serie o sin cambio) también queda
    fuera aquí, y se dice en `excluded`.
    """
    r = _reconstruct_portfolio(benchmark)
    if r["empty"]:
        return {"empty": True, "windows": list(_PERIOD_WINDOWS), "positions": [],
                "total": {}, "as_of": None, "closed": [],
                "excluded": r["payload"].get("excluded", [])}
    res = _period_returns(r["idx"], r["pos"])
    nombres = _nombres_cartera()
    filas = [{"ticker": t, "name": nombres.get(t, t), "values": v}
             for t, v in res["positions"].items()]
    # Orden por lo que más pesa hoy: es el orden de la tabla de posiciones.
    peso = {t: float(r["pos"][t]["value"][-1]) for t in res["positions"]}
    filas.sort(key=lambda f: -peso[f["ticker"]])
    return {"empty": False, "windows": res["windows"], "positions": filas,
            "total": res["total"], "as_of": res["as_of"],
            "closed": [nombres.get(t, t) for t in res["closed"]],
            "excluded": r["excluded"]}


def _cartera_mensual(benchmark: str = "SPY") -> dict:
    """Rentabilidad de cada mes (TWR, dividendos dentro) y la del índice al lado.

    La cartera usa los mismos flujos que el panel de rentabilidad: compra +,
    venta −, dividendo −. El índice va por su PRECIO en euros, sin flujos: es lo
    que hizo el índice ese mes, sin depender de cuándo aportaste tú.
    """
    r = _reconstruct_portfolio(benchmark)
    if r["empty"]:
        return {"empty": True, "years": [], "benchmark_ticker": benchmark, "base": BASE_CCY}
    fechas = list(r["idx"])
    con_div = [float(f - d) for f, d in zip(r["flows"], r["divs"], strict=True)]
    years = _monthly_grid(_monthly_twr([float(v) for v in r["port"]], con_div, fechas))
    bench = {}
    if r["bprice_eur"] is not None:
        bp = [float(v) for v in r["bprice_eur"]]
        bench = {y["year"]: y for y in _monthly_grid(_monthly_twr(bp, [0.0] * len(bp), fechas))}
    for y in years:
        b = bench.get(y["year"])
        y["bench"] = b["months"] if b else [None] * 12
        y["bench_total"] = b["total"] if b else None
    return {"empty": False, "years": years, "benchmark_ticker": benchmark,
            "base": BASE_CCY, "excluded": r["excluded"]}


@app.route("/api/cartera/mensual")
def api_cartera_mensual():
    try:
        return _json_response(_cartera_mensual(request.args.get("benchmark", "SPY")),
                              max_age=0)
    except Exception as e:
        return jsonify({"error": str(e)}), 502


DIV_NOTE = ("Previsión: estimación que repite cada pago de los últimos 12 meses por "
            "tus participaciones de hoy, al cambio de hoy, en bruto (antes de "
            "retención). Cobrado: neto, al cambio de su día.")


def _cartera_dividendos(benchmark: str = "SPY") -> dict:
    """Cobrado por mes (de la reconstrucción) y previsión a 12 meses."""
    r = _reconstruct_portfolio(benchmark)
    nombres = _nombres_cartera()
    received = [] if r["empty"] else _div_received(r["idx"], r["pos"], nombres)
    hoy = datetime.date.today()
    corte = (pd.Timestamp(hoy) - pd.DateOffset(months=11)).strftime("%Y-%m")
    rec12 = sum(m["eur"] for m in received if m["month"] >= corte)
    payload = _cartera_payload()
    hold = {p["ticker"]: {"qty": p["qty"], "fx": p.get("fx"), "market_value": p.get("market_value"),
                          "name": p.get("name") or nombres.get(p["ticker"], p["ticker"])}
            for p in payload["positions"] if p["qty"] > 1e-9}
    _prefetch(_close_series, list(hold))
    # `None` es «la fuente no contestó»; `[]`, «no paga». Lo primero se nombra
    # en `unknown`: pintarlo como una previsión de cero sería inventar un dato.
    crudo = {t: _dividends_of(t) for t in hold}
    fc = _div_forecast(hold, {t: (e or []) for t, e in crudo.items()}, hoy)
    fc["unknown"] = sorted(t for t, e in crudo.items() if e is None)
    return {"received": received, "received_12m": round(rec12, 2), "forecast": fc,
            "portfolio_eur": payload["summary"]["market_value"],
            "base": BASE_CCY, "note": DIV_NOTE,
            "excluded": [] if r["empty"] else r["excluded"]}


@app.route("/api/cartera/dividendos")
def api_cartera_dividendos():
    try:
        return _json_response(_cartera_dividendos(request.args.get("benchmark", "SPY")),
                              max_age=0)
    except Exception as e:
        return jsonify({"error": str(e)}), 502


# El ciclo económico (`macro/`) no lee la cartera: es macro de EE. UU. común a
# todas las instancias. Vive en su Blueprint y aquí sólo se cuelga.
app.register_blueprint(_ciclo_bp)


_PERIODO_RE = re.compile(r"^(\d{4})(?:-(0[1-9]|1[0-2]))?$")


def _cartera_resumen(periodo: str | None, benchmark: str = "SPY"):
    """(cuerpo, código) del resumen de un mes (`YYYY-MM`) o un año (`YYYY`).

    Todo sale de la misma reconstrucción que la gráfica: el TWR del periodo con
    sus dividendos, el precio del índice en euros, lo que ganó o perdió cada
    posición (vendidas dentro incluidas), lo cobrado y lo aportado.
    """
    r = _reconstruct_portfolio(benchmark)
    if r["empty"]:
        return {"empty": True}, 200
    idx = r["idx"]
    disponibles = {"months": sorted({d.strftime("%Y-%m") for d in idx}),
                   "years": sorted({int(d.year) for d in idx})}
    periodo = periodo or disponibles["months"][-1]
    m = _PERIODO_RE.match(periodo)
    if not m:
        return {"error": f"periodo no válido: {periodo} (usa AAAA o AAAA-MM)"}, 400
    if m.group(2):
        ini = pd.Timestamp(year=int(m.group(1)), month=int(m.group(2)), day=1)
        fin = ini + pd.offsets.MonthEnd(0)
    else:
        ini = pd.Timestamp(year=int(m.group(1)), month=1, day=1)
        fin = pd.Timestamp(year=int(m.group(1)), month=12, day=31)
    i1 = int(idx.searchsorted(fin, side="right")) - 1
    if i1 < 0 or idx[i1] < ini:
        return {"error": f"no hay datos de {periodo}", "available": disponibles}, 404
    i0 = int(idx.searchsorted(ini, side="left")) - 1
    i0 = i0 if i0 >= 0 else None
    lo = 0 if i0 is None else i0
    first = 0 if i0 is None else i0 + 1

    vals = [float(v) for v in r["port"][lo:i1 + 1]]
    con_div = [float(f - d) for f, d in zip(r["flows"][lo:i1 + 1], r["divs"][lo:i1 + 1],
                                            strict=True)]
    twr = _twr(vals, con_div, list(idx[lo:i1 + 1]))["total"]
    bench = None
    bp = r["bprice_eur"]
    if bp is not None and np.isfinite(bp[lo]) and bp[lo] > 0 and np.isfinite(bp[i1]):
        bench = float(bp[i1] / bp[lo] - 1.0)

    nombres = _nombres_cartera()
    filas = sorted(({"ticker": t, "name": nombres.get(t, t), **c}
                    for t, c in _range_returns(r["pos"], i0, i1).items()),
                   key=lambda f: -f["abs"])
    divs_t = {t: float(p["divs"][first:i1 + 1].sum()) for t, p in r["pos"].items()}
    fl = r["flows"][first:i1 + 1]
    return {"empty": False, "periodo": periodo,
            "from": idx[first].date().isoformat(), "to": idx[i1].date().isoformat(),
            "partial": bool(idx[first] > ini + pd.Timedelta(days=6)
                            or idx[i1] < fin - pd.Timedelta(days=6)),
            "twr": twr, "benchmark": bench, "benchmark_ticker": benchmark,
            "gain": round(sum(f["abs"] for f in filas), 2),
            "best": filas[0] if filas else None,
            "worst": filas[-1] if len(filas) > 1 else None,
            "positions": filas,
            "dividends": round(float(r["divs"][first:i1 + 1].sum()), 2),
            "dividends_by": sorted(({"ticker": t, "name": nombres.get(t, t), "eur": round(v, 2)}
                                    for t, v in divs_t.items() if v > 1e-9),
                                   key=lambda x: -x["eur"]),
            "net_contributions": round(float(fl.sum()), 2),
            "contributed": round(float(fl[fl > 0].sum()), 2),
            "withdrawn": round(float(-fl[fl < 0].sum()), 2) + 0.0,     # sin «-0»
            "value_end": round(float(r["port"][i1]), 2),
            "available": disponibles, "excluded": r["excluded"]}, 200


@app.route("/api/cartera/resumen")
def api_cartera_resumen():
    try:
        body, code = _cartera_resumen(request.args.get("periodo") or None,
                                      request.args.get("benchmark", "SPY"))
    except Exception as e:
        return jsonify({"error": str(e)}), 502
    return (_json_response(body, max_age=0) if code == 200 else (jsonify(body), code))


@app.route("/api/cartera/periodos")
def api_cartera_periodos():
    try:
        return _json_response(_cartera_periodos(request.args.get("benchmark", "SPY")),
                              max_age=0)
    except Exception as e:
        return jsonify({"error": str(e)}), 502


SEEDER = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      "analysis", "seed_country_weights.py")
SEED_TIMEOUT = 180
_seed_lock = threading.Lock()
_seeding: set[str] = set()


def _geo_unknown(tickers) -> list[str]:
    """Which of these the country table has never seen."""
    known = geo.load_table().get("instruments") or {}
    return sorted({t for t in tickers if t and t not in known})


def _seed_geo_async(tickers) -> None:
    """Fetch country weights for newly bought instruments, off the request path.

    Buying something the table does not know would otherwise leave it stranded
    in `unmapped` until a human remembered to run the seeder. This closes that
    gap without ever putting a scrape between the user and a response: the HTTP
    reply is already on its way, and the map picks the weights up on its next
    refresh.

    A SUBPROCESS rather than an import, for two reasons. It is the same entry
    point the timer uses, so there is only one code path to trust; and a scraper
    that hangs or dies cannot take a thread of the dashboard down with it — the
    timeout is enforced from outside.
    """
    with _seed_lock:
        todo = [t for t in tickers if t not in _seeding]
        _seeding.update(todo)
    if not todo:
        return                       # already in flight: importing the same file
                                     # twice must not fan out into two scrapes

    def run():
        try:
            for t in todo:
                try:
                    subprocess.run(
                        [sys.executable, SEEDER, "--only", t, "--quiet"],
                        cwd=os.path.dirname(SEEDER), timeout=SEED_TIMEOUT,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        check=False)
                except (OSError, subprocess.SubprocessError):
                    pass             # best effort: the page still says the
                                     # instrument has no country table yet
        finally:
            with _seed_lock:
                _seeding.difference_update(todo)

    threading.Thread(target=run, name="seed-geo", daemon=True).start()


@app.route("/api/cartera/geo")
def api_cartera_geo():
    """Look-through country exposure, optionally narrowed to one asset class.

    An unknown `clase` is rejected rather than quietly widened to everything:
    a typo returning the full portfolio would read as "this class holds all of
    it", which is the most misleading answer available.
    """
    clase = request.args.get("clase", "all")
    if clase not in ("all", *geo.ASSET_CLASSES):
        return jsonify({"error": f"clase desconocida: {clase}"}), 400
    payload = _cartera_payload()
    open_pos = [p for p in payload["positions"] if p["qty"] > 1e-9]
    res = geo.country_exposure(open_pos, geo.load_table(),
                               asset_class=None if clase == "all" else clase)
    # The portfolio total the map is a view of, so the page can show what share
    # of the whole book the map is actually describing.
    res["portfolio_eur"] = payload["summary"]["market_value"]
    # Instruments whose weights are being fetched right now. Told rather than
    # inferred: the page can say "looking this up" and come back for it, instead
    # of guessing from a gap whether something is missing or merely late.
    with _seed_lock:
        res["seeding"] = sorted(_seeding)
    return _json_response(res, max_age=0)


def _abiertas_y_total():
    payload = _cartera_payload()
    return ([p for p in payload["positions"] if p["qty"] > 1e-9],
            payload["summary"]["market_value"])


@app.route("/api/cartera/sectores")
def api_cartera_sectores():
    """Reparto sectorial por transparencia, con la misma tabla que el mapa."""
    open_pos, total = _abiertas_y_total()
    res = _sector_exposure(open_pos, geo.load_table())
    res["portfolio_eur"] = total
    with _seed_lock:
        res["seeding"] = sorted(_seeding)
    return _json_response(res, max_age=0)


@app.route("/api/cartera/xray")
def api_cartera_xray():
    """Las acciones de debajo de los fondos y dónde se repiten."""
    open_pos, _total = _abiertas_y_total()
    res = _xray(open_pos, geo.load_table())
    with _seed_lock:
        res["seeding"] = sorted(_seeding)
    return _json_response(res, max_age=0)

def _prewarm() -> None:
    """Warm both caches after startup so the first click is instant.

    The REGIME list is warmed first and takes priority: /screener and /comité
    fan out over all of it at once, so a cold regime cache costs a visitor the
    whole list serially. `regime.dashboard._prewarm` never actually ran — it
    only fires under `__main__`, and that module is imported, never executed.
    """
    # The portfolio first: it is one page, a handful of symbols, and the only
    # view whose latency the user pays on every single visit.
    try:
        with _cartera_conn() as c:
            held = [r[0] for r in c.execute("SELECT DISTINCT ticker FROM movements")]
        _prefetch(_close_series, [*held, "SPY"])
        _prefetch(_quote_meta, [*held, "SPY"])
    except Exception:
        pass
    # Warm the ENCODED caches — the regime list first, since /screener and
    # /comité fan out over all of it at once. Both regime variants are built
    # back to back so the intermediate payload is reused before it is evicted.
    for sym, _ in REGIME_CURATED:
        try:
            _get_regime(sym, light=True)
            _get_regime(sym, light=False)
        except Exception:
            pass
        time.sleep(0.4)          # gentle with Yahoo, but not 1.2 s x 45 symbols
    for sym, _ in CURATED:
        try:
            _get(sym)
        except Exception:
            pass
        time.sleep(0.4)


def _serve() -> None:
    """Serve with waitress when it is available, else the Werkzeug dev server.

    The dev server spawns one thread per connection with no ceiling and no
    request timeout, so a page holding connections open is enough to exhaust
    it. Waitress gives a bounded worker pool, a connection limit and timeouts.

    It is vendored into ./vendor rather than installed into the interpreter's
    site-packages, because that venv is shared by ~60 running services
    including live trading bots — a dependency resolution there is not worth
    the risk for a read-only dashboard. The fallback keeps the service running
    if the vendor directory is ever missing.
    """
    try:
        from waitress import serve
    except ImportError:
        app.run(host="127.0.0.1", port=PORT, threaded=True)
        return
    serve(app, host="127.0.0.1", port=PORT,
          threads=8,                  # bounded pool instead of one per connection
          connection_limit=64,        # refuse rather than pile up
          channel_timeout=60,         # drop a client that stops talking
          ident="market-zones")       # no server version in the banner


def main() -> None:
    # Launched from a terminal, silence is indistinguishable from a crash: the
    # server blocks on accept() and prints nothing for as long as it works. Say
    # where the panel is, and how to stop it, before that happens.
    print(f"market-zones  ->  http://127.0.0.1:{PORT}", flush=True)
    print("Primera carga lenta: descarga las cotizaciones. Para parar: Ctrl+C",
          flush=True)
    threading.Thread(target=_prewarm, daemon=True).start()
    _serve()


if __name__ == "__main__":
    main()
