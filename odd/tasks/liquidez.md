# liquidez — liquidity indicator for the market zones

Objective: measure system liquidity, attribute who injects and who drains it, and only let it influence the zones if a pre-registered gate says it predicts. Branch `feat/liquidez` (from `main` fdf82a4).
Delivery: ask-on-risk. Test runner: `.venv/bin/python -m pytest -o addopts="" -q`. Progress tree: `.venv/bin/python odd/arbol.py liquidez`.

## Specs

- S1 — "incorporar a nuestras zonas de mercado la liquidez que hay ahora en el sistema, saber quiene está metiendo liquidez y quien la está drenando".
- S2 — "busca información sobre esto y crea un plan para realizar un indicador de la liquidez". Plan accepted in chat (F0–F5): F0 gate, F1 data, F2 net liquidity + attribution by actor, F3 regime, F4 card + context line, F5 timer + alerts.
- S3 — F0 first: "sí, empieza con F0". Validate before building. The gate is fixed in `research/liquidity/gate.md` BEFORE the first run; results are reported whether they pass or fail. If it fails, liquidity is shown as context only and never enters the score.
- S4 — "prosigue con todas las secciones": build F1–F5. Per F0/F0b/F0c every liquidity measure is CONTEXT ONLY (never in the zone score). Actors (S1 "quién mete / quién drena"): Fed, Tesoro (TGA), RRP, bancos (crédito), BCE, BoJ, China (M2 + impulso de crédito, marked unvalidated), dólar, stablecoins.

## Tasks

| ID | Specs | Route | Status | Evidence |
|----|-------|-------|--------|----------|
| T0 | S3 | inline | done | gate 4a4c2d4; 1/12 pass → context-only (`research/liquidity/results.json`) |
| T0b | S3 | inline | done | M2 gate d3b9f13; 1/12 pass → context-only; signal = dollar (`results_m2.json`) |
| T0c | S3 | inline | done | China gate a5bf795; 0/9 pass → context-only (`results_china.json`) |
| T1 | S1 | — | pending | F1 data sources in `macro/sources.py` |
| T2 | S1 | — | pending | F2 net liquidity + attribution |
| T3 | S1 | — | pending | F3 regime |
| T4 | S1 | — | pending | F4 card on /cartera + context line |
| T5 | S1 | — | pending | F5 timer + Telegram text alerts |

## Log

- L1 (2026-12-06) — "Ahora me gustaria incorporar a nuestras zonas de mercado la liquidez que hay ahora en el sistema, saber quiene está metiendo liquidez y quien la está drenando, busca información sobre esto y crea un plan para realizar un indicador de la liquidez"
- L2 (2026-12-06) — "sí, empieza con F0". Snapshot that day (FRED, no key): WALCL 6.738T, TGA 963B, RRP 0.5B → net ≈ 5.775T; SOFR 3.93 > IORB 3.90; stablecoins 278B (DefiLlama). Fed RMPs paused since Aug 2026, confirmed through mid-December.
- L3 (2026-12-06) — F0 run: 1/12 cells pass → liquidity is CONTEXT ONLY, never scored. Only NL_US 4w→SPX passes. 13w relationship is negative 2009–2019 and strong since 2020 (also 2022+): regime-dependent. NL_GLB 13w BTC strongest but fails the clock check (0.33). Next step: T1 (F1 data) unless the user changes direction.
- L4 (2026-12-06) — "Has usado las curvas M2 por ejemplo?" / "sí, monta la prueba con M2". New pre-registered gate `gate_m2.md` (d3b9f13). Global M2 = US+EZ+JP+UK in USD; China excluded (no current free source). Result 1/12 → context-only. US M2 and the 3-month-lead claim fail everywhere; the global-M2 edge disappears at constant FX → it is the dollar. Next: T1 unless the user changes direction.
- L5 (2026-12-06) — "Busca maneras indirectas de añadir la liquidez que china incorpora al sistema, no podemos dejarla atras" / "sí, monta la prueba con China". China M2 from Eastmoney (matches NBS within 0.0012 %), BIS credit impulse from FRED. 0/9 pass → context-only. Credit impulse is the only one positive IS and OOS on SPX/NDX/BTC but placebo p 0.18–0.30. China stays in the attribution as its own actor. Next: T1.
- L6 (2026-12-06) — /goal "prosigue con todas las secciones": start T1–T5.
