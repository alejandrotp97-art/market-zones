# liquidez — liquidity indicator for the market zones

Objective: measure system liquidity, attribute who injects and who drains it, and only let it influence the zones if a pre-registered gate says it predicts. Branch `feat/liquidez` (from `main` fdf82a4).
Delivery: ask-on-risk. Test runner: `.venv/bin/python -m pytest -o addopts="" -q`. Progress tree: `.venv/bin/python odd/arbol.py liquidez`.

## Specs

- S1 — "incorporar a nuestras zonas de mercado la liquidez que hay ahora en el sistema, saber quiene está metiendo liquidez y quien la está drenando".
- S2 — "busca información sobre esto y crea un plan para realizar un indicador de la liquidez". Plan accepted in chat (F0–F5): F0 gate, F1 data, F2 net liquidity + attribution by actor, F3 regime, F4 card + context line, F5 timer + alerts.
- S3 — F0 first: "sí, empieza con F0". Validate before building. The gate is fixed in `research/liquidity/gate.md` BEFORE the first run; results are reported whether they pass or fail. If it fails, liquidity is shown as context only and never enters the score.

## Tasks

| ID | Specs | Route | Status | Evidence |
|----|-------|-------|--------|----------|
| T0 | S3 | inline | in progress | gate pre-registered; study `research/liquidity/` |
| T1 | S1 | — | pending | F1 data sources in `macro/sources.py` |
| T2 | S1 | — | pending | F2 net liquidity + attribution |
| T3 | S1 | — | pending | F3 regime |
| T4 | S1 | — | pending | F4 card on /cartera + context line |
| T5 | S1 | — | pending | F5 timer + Telegram text alerts |

## Log

- L1 (2026-12-06) — "Ahora me gustaria incorporar a nuestras zonas de mercado la liquidez que hay ahora en el sistema, saber quiene está metiendo liquidez y quien la está drenando, busca información sobre esto y crea un plan para realizar un indicador de la liquidez"
- L2 (2026-12-06) — "sí, empieza con F0". Snapshot that day (FRED, no key): WALCL 6.738T, TGA 963B, RRP 0.5B → net ≈ 5.775T; SOFR 3.93 > IORB 3.90; stablecoins 278B (DefiLlama). Fed RMPs paused since Aug 2026, confirmed through mid-December.
