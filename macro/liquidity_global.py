"""Liquidez global: balance de los grandes bancos centrales y quién la suma o la resta.

Bloque `global` de la foto de liquidez. Es CONTEXTO, igual que el resto del
módulo: no entra en la puntuación de las zonas ni toca `actors`, `net` ni
`regime`.

- Cada banco aporta el TOTAL DE ACTIVOS de su balance, pasado a miles de millones
  de USD. La Fed usa WALCL (activos totales): la liquidez neta de EE. UU. (la que
  descuenta el TGA y el repo inverso) NUNCA se suma al total global.
- UNA sola rejilla semanal de miércoles para el total y las aportaciones. t1 es el
  último miércoles cubierto; t0 = t1 − N semanas (13, 26, 52). Cada banco aporta su
  nivel local arrastrado hasta ese miércoles y el tipo de cambio de ese miércoles
  (también arrastrado). Con A el activo local y S los USD por unidad local:
      usd = A1·S1 − A0·S0      qty = (A1 − A0)·S0      fx = A1·(S1 − S0)
  y qty + fx = usd exacto. La suma de los bancos es el cambio del historial del total
  entre t0 y t1: cabecera, sparkline y barras cuadran por construcción.
- `qty_pct` y `state` son la señal de POLÍTICA del banco, en su propia moneda y con su
  propia ventana (`policy_from`, `policy_to`): los semanales usan la rejilla; los
  mensuales, los fines de mes realmente observados 3, 6 y 12 meses atrás. Banda
  muerta de ±0,25 %.
- Estado de cada banco (`status`): "ok"; "stale" si su último dato tiene más de 14 días
  (semanal) o 75 (mensual): sale en la lista, sin cambios y fuera del total
  (`excluded_stale`); "unavailable" si no hay dato o no hay tipo de cambio para
  valorarlo. Todo banco que no es "ok" va en `total.banks_missing` y pone
  `total.partial` a true.
- Se publican 156 semanas (3 años) del total; por banco no hay historial.
- Lo que no se puede calcular es null; nunca se inventa.
"""
from __future__ import annotations

import bisect
import datetime as dt
import logging
import math
import time

log = logging.getLogger(__name__)

UNIT = "usd_bn"
DEAD_BAND_PCT = 0.25
WINDOWS = {"13w": 13, "26w": 26, "52w": 52}      # semanas; los mensuales usan 3, 6 y 12 meses
MONTHS = {"13w": 3, "26w": 6, "52w": 12}
STALE_DAYS = {"weekly": 14, "monthly": 75}
HISTORY_WEEKS = 10 * 52          # cálculo interno
OUT_WEEKS = 156                  # lo que se publica: tres años
WEDNESDAY = 2

# key, país, banco, divisa, frecuencia, serie de activos, factor a miles de millones
# de la divisa local, serie del tipo de cambio y si hay que invertirla (FRED da
# unos pares como divisa por USD), confianza y nota.
BANKS = [
    {"key": "fed", "country": "US", "bank": "Fed", "currency": "USD", "freq": "weekly",
     "src": "WALCL", "scale": 1e-3, "fx": None, "fx_invert": False, "confidence": "high",
     "note": "Activos totales de la Fed (WALCL, miércoles). No es la liquidez neta de EE. UU."},
    {"key": "ecb", "country": "EA", "bank": "BCE", "currency": "EUR", "freq": "weekly",
     "src": "ECBASSETSW", "scale": 1e-3, "fx": "DEXUSEU", "fx_invert": False,
     "confidence": "high",
     "note": "Activos totales del Eurosistema (ECBASSETSW, semanal, datos de viernes)."},
    {"key": "boj", "country": "JP", "bank": "BoJ", "currency": "JPY", "freq": "monthly",
     "src": "JPNASSETS", "scale": 0.1, "fx": "DEXJPUS", "fx_invert": True,
     "confidence": "medium",
     "note": "Mensual y sin desestacionalizar (JPNASSETS): el cambio es el real a 3, 6 y "
             "12 meses entre fines de mes, con estacionalidad incluida."},
    {"key": "snb", "country": "CH", "bank": "SNB", "currency": "CHF", "freq": "monthly",
     "src": "SNB_ASSETS", "scale": 1e-3, "fx": "DEXSZUS", "fx_invert": True,
     "confidence": "high",
     "note": "Total del activo del SNB a fin de mes (portal de datos del SNB, cubo snbbipo). "
             "Una parte son reservas en divisas: su valoración también mueve el balance."},
    {"key": "pboc", "country": "CN", "bank": "PBoC", "currency": "CNY", "freq": "monthly",
     "src": "PBOC_ASSETS", "scale": 0.1, "fx": "DEXCHUS", "fx_invert": True,
     "confidence": "low",
     "note": "Tabla mensual oficial «Balance Sheet of Monetary Authority» del PBoC, con retraso "
             "(sale hacia el día 13 del mes siguiente); sin desestacionalizar y fiable sólo "
             "como orden de magnitud."},
]


# --- fechas y series ------------------------------------------------------------

def _d(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def _month_end(date: str) -> str:
    d = _d(date)
    nxt = (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return (nxt - dt.timedelta(days=1)).isoformat()


def _month_end_back(date: str, months: int) -> str:
    """Fin de mes `months` meses antes del fin de mes de `date`."""
    d = _d(date)
    idx = d.year * 12 + (d.month - 1) - months
    return _month_end(dt.date(idx // 12, idx % 12 + 1, 1).isoformat())


def _clean(s) -> list[tuple[str, float]]:
    out = {}
    for d, v in s or []:
        if v is None or isinstance(v, bool) or not math.isfinite(v):
            continue
        out[d] = float(v)
    return sorted(out.items())


def _asof(s, date: str) -> tuple[str, float] | None:
    """Último punto (fecha, valor) con fecha <= date."""
    i = bisect.bisect_right(s, (date, math.inf))
    return s[i - 1] if i else None


def _wednesdays(last: dt.date, weeks: int) -> list[str]:
    return [(last - dt.timedelta(weeks=weeks - 1 - i)).isoformat() for i in range(weeks)]


def _latest_wednesday(date: dt.date) -> dt.date:
    return date - dt.timedelta(days=(date.weekday() - WEDNESDAY) % 7)


def _fx_series(data: dict, spec: dict):
    """USD por unidad de divisa local, [(fecha, valor)]; None si no hay tipo."""
    if spec["fx"] is None:
        return None
    raw = _clean(data.get(spec["fx"]))
    out = []
    for d, v in raw:
        if v > 0:
            out.append((d, 1.0 / v if spec["fx_invert"] else v))
    return out or None


# --- un banco -------------------------------------------------------------------

def _state(qty_pct: float | None, stale: bool) -> str | None:
    if stale:
        return "stale"
    if qty_pct is None:
        return None
    if qty_pct > DEAD_BAND_PCT:
        return "adding"
    if qty_pct < -DEAD_BAND_PCT:
        return "draining"
    return "flat"


def _empty_chg(state: str | None) -> dict:
    return {w: {"usd_bn": None, "qty_bn": None, "fx_bn": None, "qty_pct": None, "state": state,
                "policy_from": None, "policy_to": None} for w in WINDOWS}


def _price(spec, obs, fx, date: str):
    """(nivel local, USD por unidad) arrastrados a `date`, o None si falta alguno."""
    p = _asof(obs, date)
    if p is None:
        return None
    local = p[1] * spec["scale"]
    if spec["fx"] is None:
        return local, 1.0
    q = _asof(fx, date) if fx else None
    return (local, q[1]) if q else None


def _grid_change(spec, obs, fx, t1: str, window: str):
    """Aportación en la rejilla única [t0, t1]: usd, qty, fx (exactos) y el valor inicial."""
    t0 = (_d(t1) - dt.timedelta(weeks=WINDOWS[window])).isoformat()
    a, b = _price(spec, obs, fx, t0), _price(spec, obs, fx, t1)
    if a is None or b is None:
        return None
    (l0, s0), (l1, s1) = a, b
    return {"usd": l1 * s1 - l0 * s0, "qty": (l1 - l0) * s0, "fx": l1 * (s1 - s0),
            "start": l0 * s0}


def _policy(spec, obs, t1: str, window: str):
    """Señal de política (qty_pct, desde, hasta) en moneda local, o None.

    Semanales: la misma rejilla. Mensuales: fines de mes realmente observados
    (3, 6 y 12 meses atrás), no los miércoles."""
    if spec["freq"] == "weekly":
        t0 = (_d(t1) - dt.timedelta(weeks=WINDOWS[window])).isoformat()
        p0, p1 = _asof(obs, t0), _asof(obs, t1)
        if p0 is None or p1 is None or not p0[1]:
            return None
        return (p1[1] - p0[1]) / p0[1] * 100, t0, t1
    last = _asof(obs, t1)
    if last is None:
        return None
    e1 = last[0]
    e0 = _month_end_back(e1, MONTHS[window])
    have = dict(obs)
    if e0 not in have or e1 not in have or not have[e0]:
        return None
    return (have[e1] - have[e0]) / have[e0] * 100, e0, e1


def _bank(spec: dict, data: dict, grid: list[str], ref: dt.date) -> tuple[dict, dict]:
    """(fila pública, contabilidad interna: historial en USD y valor inicial por ventana)."""
    row = {"key": spec["key"], "country": spec["country"], "bank": spec["bank"],
           "currency": spec["currency"], "freq": spec["freq"], "status": "unavailable",
           "as_of": None, "data_date": None, "age_days": None,
           "stale": False, "confidence": spec["confidence"], "note": spec["note"],
           "assets_local": None, "assets_usd_bn": None, "fx": None, "fx_as_of": None,
           "chg": _empty_chg(None)}
    obs = _clean(data.get(spec["src"]))
    if spec["freq"] == "monthly":
        obs = sorted({_month_end(d): v for d, v in obs}.items())
    t1 = grid[-1]
    last = _asof(obs, t1)
    if last is None:
        return row, {}
    fx = _fx_series(data, spec)
    age = (ref - _d(last[0])).days
    row.update(as_of=t1, data_date=last[0], age_days=age, assets_local=last[1] * spec["scale"])
    price = _price(spec, obs, fx, t1)
    if price is None:                                   # sin tipo de cambio no hay USD
        row["note"] += " Sin tipo de cambio: no entra en el total."
        return row, {}
    if spec["fx"] is None:
        row.update(fx=1.0, assets_usd_bn=row["assets_local"])
    else:
        f1 = _asof(fx, t1)
        row.update(fx=f1[1], fx_as_of=f1[0], assets_usd_bn=row["assets_local"] * f1[1])
    stale = age > STALE_DAYS[spec["freq"]]
    row.update(status="stale" if stale else "ok", stale=stale)
    if stale:
        row["chg"] = _empty_chg("stale")
        return row, {}
    hist, start, chg = {}, {}, {}
    for d in grid[-HISTORY_WEEKS:]:
        p = _price(spec, obs, fx, d)
        if p is not None:
            hist[d] = p[0] * p[1]
    for w in WINDOWS:
        g = _grid_change(spec, obs, fx, t1, w)
        pol = _policy(spec, obs, t1, w)
        qty_pct, p_from, p_to = pol if pol else (None, None, None)
        chg[w] = {"usd_bn": g and g["usd"], "qty_bn": g and g["qty"], "fx_bn": g and g["fx"],
                  "qty_pct": qty_pct, "state": _state(qty_pct, False),
                  "policy_from": p_from, "policy_to": p_to}
        if g:
            start[w] = g["start"]
    row["chg"] = chg
    return row, {"hist": hist, "start": start}


# --- total ----------------------------------------------------------------------

def _total(rows: list[dict], accts: dict[str, dict], grid: list[str]) -> dict:
    inc = [r for r in rows if r["status"] == "ok"]
    missing = [r["key"] for r in rows if r["status"] != "ok"]
    out = {"value_bn": None, "as_of": None, "coverage": [r["key"] for r in inc],
           "excluded_stale": [r["key"] for r in rows if r["status"] == "stale"],
           "partial": bool(missing), "banks_missing": missing, "chg": {}, "history": []}
    hist = []
    if inc:
        for d in grid[-HISTORY_WEEKS:]:
            xs = [accts[r["key"]]["hist"].get(d) for r in inc]
            if all(x is not None for x in xs):
                hist.append((d, sum(xs)))
    if hist and hist[-1][0] == grid[-1]:
        out["value_bn"], out["as_of"] = hist[-1][1], hist[-1][0]
    for w in WINDOWS:
        vals = {f: [r["chg"][w][f] for r in inc] for f in ("usd_bn", "qty_bn", "fx_bn")}
        ok = inc and all(v is not None for xs in vals.values() for v in xs)
        if not ok:
            out["chg"][w] = {"usd_bn": None, "qty_bn": None, "fx_bn": None, "pct": None}
            continue
        usd = sum(vals["usd_bn"])
        base = sum(accts[r["key"]]["start"][w] for r in inc)      # = total en t0
        out["chg"][w] = {"usd_bn": usd, "qty_bn": sum(vals["qty_bn"]), "fx_bn": sum(vals["fx_bn"]),
                         "pct": usd / base * 100 if base else None}
    out["history"] = [[d, round(v, 1)] for d, v in hist[-OUT_WEEKS:]]
    return out


def _grid_end(data: dict, ref: dt.date) -> dt.date:
    """Último miércoles cubierto por los bancos semanales al día; si no, por cualquiera."""
    def lasts(freq=None):
        out = []
        for spec in BANKS:
            if freq and spec["freq"] != freq:
                continue
            obs = _clean(data.get(spec["src"]))
            if obs:
                d = _d(_month_end(obs[-1][0]) if spec["freq"] == "monthly" else obs[-1][0])
                if (ref - d).days <= STALE_DAYS[spec["freq"]]:
                    out.append(d)
        return out
    pool = lasts("weekly") or lasts()
    if not pool:
        pool = [_d(_clean(data[s["src"]])[-1][0]) for s in BANKS if _clean(data.get(s["src"]))]
    return _latest_wednesday(max(pool)) if pool else _latest_wednesday(ref)


def compute_global(data: dict, now: float | None = None) -> dict | None:
    ref = dt.datetime.fromtimestamp(time.time() if now is None else now, dt.UTC).date()
    if not any(_clean(data.get(s["src"])) for s in BANKS):
        return None
    end = _grid_end(data, ref)
    grid = _wednesdays(end, HISTORY_WEEKS + 52)       # margen para las ventanas a 52 semanas
    rows, accts = [], {}
    for spec in BANKS:
        try:
            row, acct = _bank(spec, data, grid, ref)
        except Exception:                               # un banco roto no tumba el bloque
            log.exception("liquidez global: falló %s", spec["key"])
            row, acct = _bank(spec, {}, grid, ref)
        rows.append(row)
        accts[spec["key"]] = acct
    return {"as_of": end.isoformat(), "unit": UNIT, "dead_band_pct": DEAD_BAND_PCT,
            "windows": list(WINDOWS), "total": _total(rows, accts, grid), "banks": rows}
