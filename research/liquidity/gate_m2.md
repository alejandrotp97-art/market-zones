# F0b gate — does M2 predict returns? (pre-registered 2026-12-06)

New test, separate from `gate.md`. Written before the first run; any later change
is appended with its date and reason.

## Predictors (monthly, all free without key)

- `M2_US`  = FRED `M2SL` (seasonally adjusted, USD billions).
- `M2_GLB` = M2_US + euro area + Japan + UK, in USD billions:
  - Euro area: ECB `BSI.M.U2.Y.V.M20.X.1.U2.2300.Z01.E` (M2, SA, EUR millions) × `DEXUSEU`.
  - Japan: BoJ `MAM1NAM2M2MO` (M2 average outstanding, NOT seasonally adjusted,
    100 million yen) / `DEXJPUS`.
  - UK: BoE `LPMVWYW` (M2 on the EMU definition, SA, GBP millions) × `DEXUSUK`.
  - FX = month-end value of the same month.
  - **China is excluded**: the FRED series stop in 2018/2019 and no current free
    source was found (DBnomics NBS keeps only 13 months; IMF IFS retired). The
    usual "global M2" includes China; this one does not, and is labelled so.
- Signal = 3-month change of log level (levels trend with time → never used).

## Timing (no look-ahead)

Month m is treated as public **35 days after the end of month m** (all four
publishers release within that window). Entry = first daily close on or after
public date + LEAD. Exit = first close on or after entry + 91 days.

LEAD ∈ {0, 91 days}. 91 days is the popular "M2 leads by 10–12 weeks" claim;
it is fixed here and NOT searched.

## Targets and samples

Forward log return of SPX (^GSPC), NDX (^NDX), BTC (BTC-USD). One observation per
month. In-sample 2009–2019, out-of-sample 2020 → end. BTC starts 2014-09.

12 cells = 2 predictors × 2 leads × 3 assets.

## Pass criteria (per cell, ALL must hold) — same as gate.md, monthly

1. IC (Spearman) IS > 0 and OOS ≥ +0.05.
2. Placebo: circular shift of the predictor (≥ 12 months, 1000 shifts) over the
   full sample; p < 0.01.
3. Not a clock: |corr(signal, time)| < 0.3.
4. Partial IC OOS controlling for the asset's own trailing 3-month return ≥ +0.03.

## Decision

- M2 ENTERS the zone score only if ≥ 4 cells pass AND at least one is SPX.
  Otherwise it is context only, like net liquidity.
- Report every cell.

## Result (2026-12-06, data through 2026-10, run after d3b9f13)

Bug found in the first run (spotted from the BTC sample size): dates before BTC existed took BTC's first
close as entry (BTC n_is 132 instead of 63). Fixed (`entry_t < first close` →
no entry) and rerun; the numbers below are the fixed run. SPX/NDX unaffected; the verdict (1/12) is the same in both runs.

**1/12 cells pass → verdict: context-only.** Only `M2_GLB lead0 SPX` passes
(IC IS +0.195, OOS +0.340, placebo p 0.000, partial +0.435).

- `M2_US` fails every cell; OOS ICs are ≤ +0.02 or negative.
- The "M2 leads by ~3 months" claim (lead91) fails every cell, OOS negative.
- `M2_GLB lead0 BTC`: IS +0.361, OOS +0.329 but placebo p 0.021 (> 0.01) → fail.

Observation, NOT used to change the verdict: the global M2 signal is the DOLLAR,
not the money. Same SPX lead0 cell with FX frozen at 2009-01: IC IS −0.072,
OOS −0.061. FX component alone (M2_GLB / constant-FX M2_GLB): IS +0.176, OOS
+0.388. A weaker dollar inflates "global M2 in USD" and coincides with risk-on.
