# F0c gate — global M2 WITH China, and China's credit impulse (pre-registered 2026-12-06)

New test, separate from `gate.md` and `gate_m2.md`. Written before the first run;
any later change is appended with its date and reason.

## Sources (free, no key)

- China M2: Eastmoney `RPT_ECONOMY_CURRENCY_SUPPLY`, field `BASIC_CURRENCY`
  (100 million yuan, month-end, NOT seasonally adjusted), 2008-01 →.
  Unofficial aggregator → every run cross-checks the last 13 months against
  DBnomics `NBS/M_A0D01/A0D0101` (official NBS); a gap > 0.1 % aborts the run.
- China credit: FRED `CRDQCNAPABIS` (BIS total credit to the private
  non-financial sector, quarterly).
- US / euro area / Japan / UK M2 and FX exactly as in `gate_m2.md`; yuan via
  FRED `DEXCHUS`.

## Predictors

- `GLB_CN`      = US + EZ + JP + UK + CN M2, in USD at month-end FX.
- `GLB_CN_CFX`  = same five, with FX FROZEN at the 2009-01 month-end rates.
  This is the "money, not the dollar" version; `gate_m2.md` showed the ex-China
  signal vanished at constant FX.
- `CN_IMPULSE`  = China credit impulse = (4-quarter change of log credit) minus
  (the same change 4 quarters earlier): acceleration of credit growth.

Signal for the M2 predictors = **12-month change of log level**. Not 3 months as
in `gate_m2.md`: Chinese and Japanese M2 are not seasonally adjusted, and a
12-month change removes seasonality without using future data.

## Timing (no look-ahead)

- M2: month m public 35 days after month end (as `gate_m2.md`).
- BIS credit: quarter q public **250 days** after quarter end (BIS releases about
  two quarters late; 250 days is conservative).
- Entry = first daily close on or after the public date; exit = first close on or
  after entry + 91 days. No lead: `gate_m2.md` already rejected the 3-month lead.
- One observation per month; the credit impulse is carried as-of to each month.

## Targets and samples

SPX (^GSPC), NDX (^NDX), BTC (BTC-USD). In-sample 2009–2019, out-of-sample
2020 → end. BTC starts 2014-09.

9 cells = 3 predictors × 3 assets.

## Pass criteria (per cell, ALL must hold) — same as before

1. IC (Spearman) IS > 0 and OOS ≥ +0.05.
2. Placebo: circular shift (≥ 12 months, 1000 shifts), full sample, p < 0.01.
3. Not a clock: |corr(signal, time)| < 0.3.
4. Partial IC OOS controlling for the asset's own trailing 3-month return ≥ +0.03.

## Decision

- China liquidity ENTERS the zone score only if ≥ 3 of 9 cells pass AND at least
  one is SPX. A pass of `GLB_CN` alone without `GLB_CN_CFX` is read as the dollar
  again, not as money.
- Otherwise China is shown as context (its own row in the attribution: who
  injects, who drains). Report every cell.

## Result (2026-12-06, China M2 through 2026-10, run after a5bf795)

Eastmoney vs NBS cross-check: 13 months, max gap 0.00115 % → OK.
China M2 = 53,962 USD bn (≈ half of the 108,510 USD bn five-economy total).

**0/9 cells pass → verdict: context-only.**

- `GLB_CN` (current FX): best SPX, IC IS +0.069 / OOS +0.154, placebo p 0.355.
  Weaker than the ex-China result in `gate_m2.md`, but NOT comparable one to one:
  this test uses 12-month changes, that one 3-month. Possible reading (unproven):
  the managed yuan moves less with the dollar and dilutes the FX effect.
- `GLB_CN_CFX` (money only): positive IS (+0.12…+0.34), negative OOS on all
  three assets. Global money growth alone does not predict since 2020.
- `CN_IMPULSE`: the only predictor with the SAME positive sign IS and OOS on all
  three assets (SPX +0.130/+0.275, NDX +0.160/+0.213, BTC +0.200/+0.325), but
  placebo p 0.18–0.30. A quarterly series carried monthly has ~70 independent
  points; the placebo cannot tell it from chance. BTC also fails the clock (0.36).

Observation, NOT used to change the verdict: the credit impulse is the most
consistent China signal and is worth showing, labelled as unvalidated.
