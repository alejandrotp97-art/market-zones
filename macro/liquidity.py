"""Liquidez del sistema: cuánta hay, quién la mete y quién la drena.

Es CONTEXTO, no una señal: tres pruebas pre-registradas (research/liquidity/
gate.md, gate_m2.md, gate_china.md) no encontraron poder predictivo suficiente
(1/12, 1/12 y 0/9 celdas). Nada de aquí entra en la puntuación de las zonas.

- Liquidez neta = balance de la Fed − cuenta del Tesoro (TGA) − repo inverso.
- Actores, en miles de millones de USD; positivo = inyecta, negativo = drena:
  Fed, Tesoro, repo inverso, bancos (crédito), BCE, BoJ, China (M2),
  stablecoins y, en %, el dólar (un dólar más fuerte drena fuera de EE. UU.).
- BCE, BoJ y China se pasan a USD al tipo de HOY, para que el actor mida lo que
  hizo su banco y no lo que hizo la divisa.
- BoJ y M2 chino son mensuales y sin desestacionalizar: se da el RITMO del
  último año (cambio interanual / 12 por mes) para no confundir estacionalidad
  con inyección.
- Bloque `global` (macro/liquidity_global.py): activos de los grandes bancos centrales
  en USD y quién suma o resta a 13, 26 y 52 semanas. Aparte de lo anterior: no
  cambia `actors`, `net` ni el régimen.
- Régimen: Tensión si el SOFR cotiza por encima del tipo de las reservas (IORB)
  (mediana de las 5 últimas sesiones, > 0,5 pb);
  si no, Expansión / Neutral / Contracción según dónde cae el cambio a 13
  semanas de la liquidez neta en su propia historia (percentil ≥ 70 / ≤ 30).

Ejecutar: `python -m macro.liquidity` (lo hace el timer market-zones-liquidez).
"""
from __future__ import annotations

import bisect
import datetime as dt
import json
import logging
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from . import liquidity_global as G
from . import sources as S

SNAPSHOT_PATH = os.path.join(S.DEFAULT_DIR, "liquidez.json")
FRED_IDS_CORE = ["WALCL", "WDTGAL", "RRPONTSYD", "TOTBKCR", "WRESBAL", "ECBASSETSW",
            "JPNASSETS", "DEXUSEU", "DEXJPUS", "DEXCHUS", "DTWEXBGS", "SOFR", "IORB",
            "CRDQCNAPABIS", "DEXSZUS"]
CORE = ("WALCL", "WDTGAL", "RRPONTSYD")
# Cuentas Financieras de la Fed (Z.1): dinero líquido por sector, trimestral, en
# millones de USD. FRED publica varias con ID corto, no con el código BOGZ1.
# (clave, nombre, depósitos y efectivo, participaciones en fondos monetarios)
SECTORS = [
    ("hogares", "Familias y organizaciones sin ánimo de lucro",
     ["CDCABSHNO", "TSDABSHNO"], ["MMFSABSHNO"]),
    ("empresas", "Empresas",
     ["BOGZ1FL103020005Q", "TSDABSNNCB", "NNBCDCA", "TSDABSNNB"], ["BOGZ1FL103034000Q", "MMFSABSNNB"]),
    ("estados", "Gobiernos estatales y locales",
     ["SLGCDRQ027S", "BOGZ1FL203030000Q"], ["SLGMMFQ027S"]),
    # El Gobierno federal no tiene fondos monetarios en Z.1; su depósito es
    # casi todo la cuenta del Tesoro en la Fed.
    ("federal", "Gobierno federal", ["FGCDCAQ027S", "BOGZ1FL313030003Q"], []),
    ("exterior", "Resto del mundo (dólares en EE. UU.)",
     ["BOGZ1FL263020005Q", "ROWTDAQ027S"], ["ROWMMMQ027S"]),
]
Z1_IDS = [sid for _, _, dep, mmf in SECTORS for sid in dep + mmf]
FRED_IDS = FRED_IDS_CORE + Z1_IDS
HISTORY_WEEKS = 20 * 52 + 5          # 20 años para el selector de la tarjeta (1A…20A)
EXPANSION_PCT, CONTRACTION_PCT = 70.0, 30.0
TENSION_BP = 0.5
DISCLAIMER = ("Contexto: la liquidez no entra en la puntuación de las zonas. "
              "Tres pruebas fijadas de antemano no le encontraron poder predictivo suficiente.")
REGIMES = {
    "expansion": "Expansión",
    "neutral": "Neutral",
    "contraction": "Contracción",
    "tension": "Tensión",
}


log = logging.getLogger(__name__)


class LiquidityError(RuntimeError):
    pass


# --- helpers sobre Series = [(fecha ISO, valor)] ------------------------------

def _asof(s, date: str) -> float | None:
    """Último valor con fecha <= date."""
    i = bisect.bisect_right(s, (date, math.inf))
    return s[i - 1][1] if i else None


def _shift(date: str, days: int) -> str:
    return (dt.date.fromisoformat(date) - dt.timedelta(days=days)).isoformat()


def _pace(s, months: int) -> float | None:
    """Ritmo del último año de una serie mensual: (X_t − X_t−12) / 12 × months."""
    if len(s) < 13:
        return None
    return (s[-1][1] - s[-13][1]) / 12 * months


def _rank(history: list[float], x: float) -> float:
    if not history:
        return 50.0
    below = sum(h < x for h in history)
    ties = sum(h == x for h in history)
    return 100.0 * (below + 0.5 * ties) / len(history)


# --- cálculo -------------------------------------------------------------------

def _net(data) -> tuple[list[str], list[float]]:
    grid = [d for d, _ in data["WALCL"]]
    out = []
    for d, walcl in data["WALCL"]:
        tga = _asof(data["WDTGAL"], d)
        rrp = _asof(data["RRPONTSYD"], d)
        out.append(None if tga is None else (walcl - tga - (rrp or 0.0) * 1e3) / 1e3)
    keep = [(d, v) for d, v in zip(grid, out, strict=True) if v is not None]
    if len(keep) < 14:
        raise LiquidityError("Faltan semanas para calcular la liquidez neta")
    return [d for d, _ in keep], [v for _, v in keep]


def _weekly_actor(s, grid, scale=1.0, sign=1.0):
    now, w4, w13 = (_asof(s, grid[i]) for i in (-1, -5, -14))
    if now is None or w4 is None or w13 is None:
        return None
    return sign * (now - w4) * scale, sign * (now - w13) * scale, s[-1][0]


def _actors(data, grid) -> list[dict]:
    out = []

    def add(key, name, role, chg, unit="bn", freq="semanal", note=""):
        if chg is None:
            return
        c4, c13, as_of = chg
        out.append({"key": key, "name": name, "role": role, "chg_4w": c4, "chg_13w": c13,
                    "unit": unit, "as_of": as_of, "freq": freq, "note": note})

    has = data.get
    add("fed", "Fed", "Compra activos (inyecta) o reduce su balance (drena)",
        _weekly_actor(data["WALCL"], grid, 1e-3))
    add("tesoro", "Tesoro (TGA)", "Gasta su saldo (inyecta) o lo llena con deuda e impuestos (drena)",
        _weekly_actor(data["WDTGAL"], grid, 1e-3, -1.0))
    add("rrp", "Repo inverso", "Los fondos monetarios lo vacían (inyecta) o aparcan dinero (drena)",
        _weekly_actor(data["RRPONTSYD"], grid, 1.0, -1.0))
    if has("TOTBKCR"):
        add("bancos", "Bancos (crédito)", "Prestan más (crea depósitos) o recortan crédito",
            _weekly_actor(data["TOTBKCR"], grid))
    if has("ECBASSETSW") and has("DEXUSEU"):
        fx = data["DEXUSEU"][-1][1]
        add("bce", "BCE", "Amplía o reduce su balance (a tipo de cambio de hoy)",
            _weekly_actor(data["ECBASSETSW"], grid, fx / 1e3))
    if has("JPNASSETS") and has("DEXJPUS"):
        k = 1e2 / data["DEXJPUS"][-1][1] / 1e3
        p1, p3 = _pace(data["JPNASSETS"], 1), _pace(data["JPNASSETS"], 3)
        if p1 is not None:
            add("boj", "BoJ", "Amplía o reduce su balance (a tipo de cambio de hoy)",
                (p1 * k, p3 * k, data["JPNASSETS"][-1][0]), freq="mensual",
                note="Ritmo medio del último año: la serie no está desestacionalizada.")
    if has("CN_M2") and has("DEXCHUS"):
        k = 1e8 / data["DEXCHUS"][-1][1] / 1e9
        p1, p3 = _pace(data["CN_M2"], 1), _pace(data["CN_M2"], 3)
        if p1 is not None:
            add("china", "China (M2)", "Su masa monetaria crece (inyecta) o se frena",
                (p1 * k, p3 * k, data["CN_M2"][-1][0]), freq="mensual",
                note="Ritmo medio del último año: la serie no está desestacionalizada. "
                     "Fuente Eastmoney, contrastada con la NBS.")
    if has("BIS_USD") and len(data["BIS_USD"]) >= 2:
        s = data["BIS_USD"]
        q = s[-1][1] - s[-2][1]
        add("dolares_fuera", "Dólares fuera de EE. UU. (BIS)",
            "Crece el crédito en dólares a no bancos fuera de EE. UU. (inyecta) o se contrae (drena)",
            (q / 3, q, s[-1][0]), freq="trimestral",
            note="Último trimestre; 4 sem = un tercio. El BIS publica con unos 5 meses de retraso.")
    if has("STABLECOINS"):
        s = data["STABLECOINS"]
        last = s[-1][0]
        v4, v13 = _asof(s, _shift(last, 28)), _asof(s, _shift(last, 91))
        if v4 is not None and v13 is not None:
            add("stablecoins", "Stablecoins", "Se emiten (entra dinero en cripto) o se queman",
                (s[-1][1] - v4, s[-1][1] - v13, last), freq="diaria")
    if has("DTWEXBGS"):
        s = data["DTWEXBGS"]
        last = s[-1][0]
        v4, v13 = _asof(s, _shift(last, 28)), _asof(s, _shift(last, 91))
        if v4 and v13:
            add("dolar", "Dólar", "Se debilita (inyecta fuera de EE. UU.) o se fortalece (drena)",
                (-(s[-1][1] / v4 - 1) * 100, -(s[-1][1] / v13 - 1) * 100, last),
                unit="%", freq="diaria", note="Índice amplio del dólar de la Fed; en %.")
    return out


def _tension(data) -> dict | None:
    sofr, iorb = data.get("SOFR"), data.get("IORB")
    if not sofr or not iorb:
        return None
    iorb_d = dict(iorb)
    pairs = [(d, v - _asof(iorb, d)) for d, v in sofr[-15:] if _asof(iorb, d) is not None]
    pairs = pairs[-5:]
    if not pairs:
        return None
    # Mediana, no media: un solo pico de fin de mes no debe declarar tensión.
    spread = sorted(p for _, p in pairs)[len(pairs) // 2] * 100
    out = {"sofr": sofr[-1][1], "iorb": iorb_d.get(sofr[-1][0], iorb[-1][1]),
           "spread_bp": spread, "as_of": sofr[-1][0]}
    if data.get("WRESBAL"):
        out["reserves_bn"] = data["WRESBAL"][-1][1] / 1e3
    return out


def _china(data) -> dict | None:
    out = {}
    if data.get("CN_M2") and data.get("DEXCHUS") and len(data["CN_M2"]) >= 13:
        m2 = data["CN_M2"]
        out["m2_usd_bn"] = m2[-1][1] * 1e8 / data["DEXCHUS"][-1][1] / 1e9
        out["m2_yoy_pct"] = (m2[-1][1] / m2[-13][1] - 1) * 100
        out["m2_as_of"] = m2[-1][0]
    c = data.get("CRDQCNAPABIS")
    if c and len(c) >= 9:
        g = lambda i: math.log(c[i][1] / c[i - 4][1])
        out["impulse"] = g(len(c) - 1) - g(len(c) - 5)
        out["impulse_as_of"] = c[-1][0]
    if not out:
        return None
    out["validated"] = False
    out["note"] = ("Impulso de crédito (BIS): aceleración del crédito privado. Es la señal "
                   "china más coherente de las pruebas, pero no superó el placebo.")
    return out


def _holders(data) -> dict | None:
    """Dinero líquido por sector en EE. UU.: depósitos + efectivo + fondos monetarios."""
    if not all(data.get(sid) for sid in Z1_IDS):
        return None
    as_of = min(data[sid][-1][0] for sid in Z1_IDS)
    year_ago = _shift(as_of, 365)
    sectors = []
    for key, name, dep, mmf in SECTORS:
        def level(ids, when):
            return sum(_asof(data[s], when) or 0.0 for s in ids) / 1e3     # millones → miles de millones
        deposits, funds = level(dep, as_of), level(mmf, as_of)
        prev = level(dep + mmf, year_ago)
        total = deposits + funds
        sectors.append({"key": key, "name": name, "deposits_bn": deposits, "mmf_bn": funds,
                        "total_bn": total, "yoy_pct": (total / prev - 1) * 100 if prev else None})
    grand = sum(s["total_bn"] for s in sectors)
    for s in sectors:
        s["share_pct"] = s["total_bn"] / grand * 100 if grand else 0.0
    return {"as_of": as_of, "total_bn": grand, "sectors": sectors,
            "note": ("Cuentas Financieras de la Fed (Z.1), trimestral, unas 10 semanas de retraso. "
                     "Depósitos a la vista, de ahorro y a plazo, efectivo y participaciones en "
                     "fondos monetarios. Solo EE. UU.")}


def _money_funds(data) -> dict | None:
    s = data.get("MMF_TOTAL")
    if not s or len(s) < 13:
        return None
    return {"total_bn": s[-1][1], "chg_1m_bn": s[-1][1] - s[-2][1], "chg_3m_bn": s[-1][1] - s[-4][1],
            "yoy_pct": (s[-1][1] / s[-13][1] - 1) * 100, "as_of": s[-1][0],
            "note": ("Activos de todos los fondos monetarios de EE. UU. (OFR, mensual). Una parte ya "
                     "está dentro de las cifras por sector como participaciones: no sumar.")}


def _offshore(data) -> dict | None:
    s = data.get("BIS_USD")
    if not s or len(s) < 5:
        return None
    return {"total_bn": s[-1][1], "yoy_pct": (s[-1][1] / s[-5][1] - 1) * 100, "as_of": s[-1][0],
            "note": "Crédito en dólares a no bancos fuera de EE. UU. (BIS): préstamos y bonos."}


def _global(data: dict, now: float | None) -> dict | None:
    """Bloque `global`: nunca tumba la foto, aunque un banco venga roto."""
    try:
        return G.compute_global(data, now)
    except Exception:
        log.exception("no se pudo calcular la liquidez global")
        return None


def compute(data: dict, now: float | None = None) -> dict:
    missing = [k for k in CORE if not data.get(k)]
    if missing:
        raise LiquidityError("Faltan series básicas: " + ", ".join(missing))
    grid, net = _net(data)
    chg13 = [net[i] / net[i - 13] - 1 for i in range(13, len(net))]
    cur = chg13[-1] * 100
    pct_rank = _rank([c * 100 for c in chg13[:-1]], cur)
    tension = _tension(data)
    if tension and tension["spread_bp"] > TENSION_BP:
        key = "tension"
        reason = (f"El SOFR cotiza {tension['spread_bp']:.1f} pb por encima del tipo de las "
                  "reservas: el dinero entre bancos escasea.")
    else:
        key = ("expansion" if pct_rank >= EXPANSION_PCT
               else "contraction" if pct_rank <= CONTRACTION_PCT else "neutral")
        reason = (f"La liquidez neta cambió {cur:+.1f} % en 13 semanas, "
                  f"percentil {pct_rank:.0f} de su historia.")
    return {
        "generated_at": time.time() if now is None else now,
        "as_of": grid[-1],
        "scored": False,
        "disclaimer": DISCLAIMER,
        "net": {"value_bn": net[-1], "as_of": grid[-1],
                "chg_4w_bn": net[-1] - net[-5], "chg_13w_bn": net[-1] - net[-14],
                "chg_13w_pct": cur,
                "history": [[d, v] for d, v in zip(grid[-HISTORY_WEEKS:], net[-HISTORY_WEEKS:], strict=True)]},
        "regime": {"key": key, "label": REGIMES[key], "reason": reason, "pct_rank": pct_rank},
        "tension": tension,
        "actors": _actors(data, grid),
        "china": _china(data),
        "holders": _holders(data),
        "money_funds": _money_funds(data),
        "offshore": _offshore(data),
        "global": _global(data, now),
    }


# --- descarga, foto y avisos -------------------------------------------------

def collect(cache: S.Cache, pboc_offline: bool = False) -> tuple[dict, list[dict]]:
    """`pboc_offline`: el PBoC sólo se lee de disco (camino web); lo baja el timer."""
    jobs = {sid: (lambda sid=sid: S.fred(sid, cache, start="2005-01-01")) for sid in FRED_IDS}
    jobs["CN_M2"] = lambda: S.china_m2(cache)
    jobs["STABLECOINS"] = lambda: S.stablecoins(cache)
    jobs["BIS_USD"] = lambda: S.bis_gli(S.BIS_USD_OUTSIDE_US, cache)
    jobs["MMF_TOTAL"] = lambda: S.ofr(S.OFR_MMF_TOTAL, cache)
    jobs["SNB_ASSETS"] = lambda: S.snb_assets(cache)
    jobs["PBOC_ASSETS"] = lambda: S.pboc_assets(cache, offline=pboc_offline)
    data, status = {}, []

    def one(item):
        key, fn = item
        try:
            series, got = fn()
            return key, series, {"id": key, "ok": True, "stale": got.stale,
                                 "fetched_at": got.fetched_at}
        except Exception as e:                       # una fuente caída no tumba la foto
            return key, None, {"id": key, "ok": False, "error": type(e).__name__}

    with ThreadPoolExecutor(6) as ex:
        for key, series, st in ex.map(one, jobs.items()):
            status.append(st)
            if series:
                data[key] = series
    return data, status


def snapshot(data: dict, status: list[dict], now: float | None = None) -> dict:
    snap = compute(data, now)
    snap["sources"] = {"status": status,
                       "failed": [s["id"] for s in status if not s["ok"]],
                       "stale": [s["id"] for s in status if s.get("stale")]}
    return snap


def write_snapshot(snap: dict, path: str | None = None) -> dict:
    S.atomic_write_text(path or SNAPSHOT_PATH, json.dumps(snap, ensure_ascii=False))
    return snap


def read_snapshot(path: str | None = None) -> dict | None:
    try:
        with open(path or SNAPSHOT_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def refresh(cache: S.Cache | None = None, pboc_offline: bool = False) -> dict:
    data, status = collect(cache or S.Cache(), pboc_offline=pboc_offline)
    return write_snapshot(snapshot(data, status))


def alert_text(prev: dict | None, now: dict) -> str | None:
    """Texto plano (sin Markdown) si el régimen cambió; None si no hay nada que avisar."""
    if not prev or not prev.get("regime") or prev["regime"]["key"] == now["regime"]["key"]:
        return None
    net = now["net"]
    return (f"Liquidez del sistema: {prev['regime']['label']} → {now['regime']['label']}\n"
            f"{now['regime']['reason']}\n"
            f"Liquidez neta: {net['value_bn']:,.0f} mil M$ ({net['chg_13w_bn']:+,.0f} en 13 semanas)\n"
            f"{DISCLAIMER}").replace(",", ".")


def notify(text: str) -> None:
    print(text, flush=True)
    token = os.environ.get("MZ_TELEGRAM_TOKEN")
    chat = os.environ.get("MZ_TELEGRAM_CHAT_ID")
    if not token or not chat:
        return
    body = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            r.read()
    except (urllib.error.URLError, OSError) as e:
        print(f"aviso: no pude entregar por Telegram ({e})", file=sys.stderr)


def main() -> int:
    prev = read_snapshot()
    try:
        snap = refresh()
    except LiquidityError as e:
        print(f"liquidez: {e}", file=sys.stderr)
        return 1
    print(json.dumps({"as_of": snap["as_of"], "regime": snap["regime"]["key"],
                      "net_bn": round(snap["net"]["value_bn"]),
                      "failed": snap["sources"]["failed"], "stale": snap["sources"]["stale"]}))
    text = alert_text(prev, snap)
    if text:
        notify(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
