# F0 gate — does liquidity predict returns? (pre-registered 2026-12-06)

Written before the first run. Not edited after seeing results; any later change
is appended below with its date and reason.

## Predictors (weekly, Wednesday levels, all from FRED without key)

- `NL_US`  = WALCL − WTREGEN − RRPONTSYD (Wednesday value), USD millions.
- `NL_GLB` = NL_US + ECBASSETSW·DEXUSEU + JPNASSETS·1e2/DEXJPUS (to USD millions).
  Publication lags applied so nothing is used before it was public:
  ECB weekly +7 days, BoJ monthly +35 days; FX at the same lagged date.
- Signal = change of log level over L weeks, L ∈ {4, 13}. Levels are never used
  (they trend with time: the NVT/NVM "clock" trap).

## Targets

Forward log return of SPX (^GSPC), NDX (^NDX) and BTC (BTC-USD) over H = L
weeks, entered at the FRIDAY close after the Wednesday (H.4.1 is public
Thursday 16:30 ET), so no look-ahead.

## Samples

Weekly 2009-01 → last complete. In-sample (IS) 2009–2019, out-of-sample (OOS)
2020 → end. BTC starts 2014-09 (Yahoo).

12 cells = 2 predictors × 2 horizons × 3 assets.

## Pass criteria (per cell, ALL must hold)

1. IC (Spearman) OOS ≥ +0.05 and same sign as IS IC (IS IC > 0).
2. Placebo: circular-shift the predictor (≥ 52 weeks, 1000 shifts) over the full
   sample; p(|IC_placebo| ≥ |IC_real|) < 0.01 (stricter than 0.05 because 12 cells).
3. Not a clock: |corr(signal, time)| < 0.3.
4. Adds over momentum: partial IC controlling for the asset's own trailing
   L-week return stays ≥ +0.03 OOS.

## Decision

- Liquidity ENTERS the zone score only if ≥ 4 cells pass AND at least one passes
  for SPX. Otherwise it is shown as context (card + per-asset line), never scored.
- Report every cell, passing or not.

## Result (2026-12-06, run on data through 2026-12-02, commit after 4a4c2d4)

**1/12 cells pass → verdict: context-only.** Only `NL_US 4w SPX` passes all four
checks (IC IS +0.167, OOS +0.134, placebo p 0.002, partial +0.145).

Observations, NOT used to change the verdict:
- 13-week cells: IC IS (2009–2019) NEGATIVE for SPX/NDX, OOS strongly positive
  (+0.41…+0.50) and still +0.43–0.45 when 2020–21 is removed (2022+). The
  relationship looks regime-dependent: it appears from 2020 on, not before.
  Over the full sample the placebo cannot tell it from chance.
- `NL_GLB 13w BTC` is the strongest cell (IS +0.407, OOS +0.382, p 0.000,
  partial +0.402) but fails the clock check (|corr with time| 0.33 > 0.30).
  Candidate for a NEW pre-registered test, never a retro-fit of this one.
