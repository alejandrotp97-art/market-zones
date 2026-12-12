"""Liquidez global: balance de los grandes bancos centrales y quién la suma o la resta.

Bloque `global` de la foto de liquidez. Es CONTEXTO, igual que el resto del
módulo: no entra en la puntuación de las zonas ni toca `actors`, `net` ni
`regime`.

- Cada banco aporta el TOTAL DE ACTIVOS de su balance, pasado a miles de millones
  de USD. La Fed usa WALCL (activos totales): la liquidez neta de EE. UU. (la que
  descuenta el TGA y el repo inverso) NUNCA se suma al total global.
- Rejilla semanal de miércoles; un valor se arrastra hacia delante (el último
  conocido en esa fecha o antes). El tipo de cambio de cada extremo es el de la
  fecha de ESE extremo.
- Contribución de un banco en la ventana [t0, t1], con A el activo en moneda
  local y S los USD por unidad local:
      usd = A1·S1 − A0·S0      qty = (A1 − A0)·S0      fx = A1·(S1 − S0)
  y qty + fx = usd exacto: `qty` es lo que hizo el banco, `fx` lo que hizo la
  divisa. `qty_pct` es qty sobre el balance propio en t0 (en % de su moneda).
- Los bancos mensuales encajan t0 y t1 en los fines de mes realmente observados
  (cambio real a 3, 6 y 12 meses, no el ritmo medio del último año).
- Un banco está CADUCADO (stale) si su último dato tiene más de 14 días (semanal)
  o 75 (mensual), o si no hay dato ni tipo de cambio. Se lista, con su nivel
  arrastrado, pero no entra en el total (`excluded_stale`) y no da cambios.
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
HISTORY_WEEKS = 10 * 52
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


def _empty_chg(stale: bool) -> dict:
    return {w: {"usd_bn": None, "qty_bn": None, "fx_bn": None, "qty_pct": None,
                "state": "stale" if stale else None} for w in WINDOWS}


def _endpoints(spec, obs, t1: str, window: str) -> tuple[str, str] | None:
    """Fechas (t0, t1) de la ventana: rejilla semanal o fines de mes observados."""
    if spec["freq"] == "weekly":
        return (_d(t1) - dt.timedelta(weeks=WINDOWS[window])).isoformat(), t1
    last = _asof(obs, t1)
    if last is None:
        return None
    e1 = last[0]
    e0 = _month_end_back(e1, MONTHS[window])
    return e0, e1


def _change(spec, obs, fx, t1: str, window: str):
    """(usd, qty, fx, qty_pct, A0·S0) en la ventana, o None si falta algún extremo."""
    ends = _endpoints(spec, obs, t1, window)
    if ends is None:
        return None
    t0, t1w = ends
    if spec["freq"] == "monthly":
        have = dict(obs)
        if t0 not in have or t1w not in have:        # sólo fines de mes realmente observados
            return None
        a0, a1 = have[t0] * spec["scale"], have[t1w] * spec["scale"]
    else:
        p0, p1 = _asof(obs, t0), _asof(obs, t1w)
        if p0 is None or p1 is None:
            return None
        a0, a1 = p0[1] * spec["scale"], p1[1] * spec["scale"]
    qty_pct = (a1 - a0) / a0 * 100 if a0 else None
    if spec["fx"] is None:
        s0 = s1 = 1.0
    else:
        q0, q1 = (_asof(fx, t0) if fx else None), (_asof(fx, t1w) if fx else None)
        if q0 is None or q1 is None:
            return {"usd": None, "qty": None, "fx": None, "qty_pct": qty_pct, "start": None}
        s0, s1 = q0[1], q1[1]
    return {"usd": a1 * s1 - a0 * s0, "qty": (a1 - a0) * s0, "fx": a1 * (s1 - s0),
            "qty_pct": qty_pct, "start": a0 * s0}


def _bank(spec: dict, data: dict, grid: list[str], ref: dt.date) -> tuple[dict, dict]:
    """(fila pública, contabilidad interna con el valor inicial de cada ventana)."""
    row = {"key": spec["key"], "country": spec["country"], "bank": spec["bank"],
           "currency": spec["currency"], "freq": spec["freq"], "as_of": None, "age_days": None,
           "stale": True, "confidence": spec["confidence"], "note": spec["note"],
           "assets_local": None, "assets_usd_bn": None, "fx": None, "fx_as_of": None,
           "chg": _empty_chg(True), "history": []}
    obs = _clean(data.get(spec["src"]))
    if spec["freq"] == "monthly":
        obs = sorted({_month_end(d): v for d, v in obs}.items())
    t1 = grid[-1]
    last = _asof(obs, t1)
    if last is None:
        return row, {}
    fx = _fx_series(data, spec)
    age = (ref - _d(last[0])).days
    no_fx = spec["fx"] is not None and fx is None
    stale = age > STALE_DAYS[spec["freq"]] or no_fx
    row.update(as_of=last[0], age_days=age, stale=stale, assets_local=last[1] * spec["scale"])
    if no_fx:
        row["note"] += " Sin tipo de cambio: no entra en el total."
    f1 = _asof(fx, t1) if fx else None
    if spec["fx"] is None:
        row["fx"], row["assets_usd_bn"] = 1.0, row["assets_local"]
    elif f1 is not None:
        row.update(fx=f1[1], fx_as_of=f1[0], assets_usd_bn=row["assets_local"] * f1[1])
    hist = []
    for d in grid[-HISTORY_WEEKS:]:
        p = _asof(obs, d)
        if p is None:
            continue
        local = p[1] * spec["scale"]
        if spec["fx"] is None:
            usd = local
        else:
            q = _asof(fx, d) if fx else None
            usd = local * q[1] if q else None
        hist.append([d, round(local, 3), None if usd is None else round(usd, 3)])
    row["history"] = hist
    start = {}
    chg = {}
    for w in WINDOWS:
        c = None if stale else _change(spec, obs, fx, t1, w)
        if c is None:
            chg[w] = {"usd_bn": None, "qty_bn": None, "fx_bn": None, "qty_pct": None,
                      "state": _state(None, stale)}
            continue
        chg[w] = {"usd_bn": c["usd"], "qty_bn": c["qty"], "fx_bn": c["fx"],
                  "qty_pct": c["qty_pct"], "state": _state(c["qty_pct"], stale)}
        start[w] = c["start"]
    row["chg"] = chg
    return row, start


# --- total ----------------------------------------------------------------------

def _total(rows: list[dict], starts: dict[str, dict], grid: list[str]) -> dict:
    inc = [r for r in rows if not r["stale"] and r["assets_usd_bn"] is not None]
    out = {"value_bn": sum(r["assets_usd_bn"] for r in inc) if inc else None,
           "coverage": [r["key"] for r in inc],
           "excluded_stale": [r["key"] for r in rows if r not in inc],
           "chg": {}, "history": []}
    for w in WINDOWS:
        vals = {f: [r["chg"][w][f] for r in inc] for f in ("usd_bn", "qty_bn", "fx_bn")}
        ok = inc and all(v is not None for xs in vals.values() for v in xs)
        if not ok:
            out["chg"][w] = {"usd_bn": None, "qty_bn": None, "fx_bn": None, "pct": None}
            continue
        usd = sum(vals["usd_bn"])
        base = sum(starts[r["key"]].get(w) or 0.0 for r in inc)
        out["chg"][w] = {"usd_bn": usd, "qty_bn": sum(vals["qty_bn"]), "fx_bn": sum(vals["fx_bn"]),
                         "pct": usd / base * 100 if base else None}
    if inc:
        by = [{d: usd for d, _, usd in r["history"]} for r in inc]
        for d in grid[-HISTORY_WEEKS:]:
            xs = [h.get(d) for h in by]
            if all(x is not None for x in xs):
                out["history"].append([d, round(sum(xs), 3)])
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
    rows, starts = [], {}
    for spec in BANKS:
        try:
            row, start = _bank(spec, data, grid, ref)
        except Exception:                               # un banco roto no tumba el bloque
            log.exception("liquidez global: falló %s", spec["key"])
            row, start = _bank(spec, {}, grid, ref)
        rows.append(row)
        starts[spec["key"]] = start
    return {"as_of": end.isoformat(), "unit": UNIT, "dead_band_pct": DEAD_BAND_PCT,
            "windows": list(WINDOWS), "total": _total(rows, starts, grid), "banks": rows}
