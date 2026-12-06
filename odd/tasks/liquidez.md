# liquidez — liquidity indicator for the market zones

Objective: measure system liquidity, attribute who injects and who drains it, and only let it influence the zones if a pre-registered gate says it predicts. Branch `feat/liquidez` (from `main` fdf82a4).
Delivery: ask-on-risk. Test runner: `.venv/bin/python -m pytest -o addopts="" -q`. Progress tree: `.venv/bin/python odd/arbol.py liquidez`.

## Specs

- S1 — "incorporar a nuestras zonas de mercado la liquidez que hay ahora en el sistema, saber quiene está metiendo liquidez y quien la está drenando".
- S2 — "busca información sobre esto y crea un plan para realizar un indicador de la liquidez". Plan accepted in chat (F0–F5): F0 gate, F1 data, F2 net liquidity + attribution by actor, F3 regime, F4 card + context line, F5 timer + alerts.
- S3 — F0 first: "sí, empieza con F0". Validate before building. The gate is fixed in `research/liquidity/gate.md` BEFORE the first run; results are reported whether they pass or fail. If it fails, liquidity is shown as context only and never enters the score.
- S4 — "prosigue con todas las secciones": build F1–F5. Per F0/F0b/F0c every liquidity measure is CONTEXT ONLY (never in the zone score). Actors (S1 "quién mete / quién drena"): Fed, Tesoro (TGA), RRP, bancos (crédito), BCE, BoJ, China (M2 + impulso de crédito, marked unvalidated), dólar, stablecoins.
- S5 — "sí, añade el BIS y los fondos monetarios, quiero saber toda la liquidez que tiene el sistema contando las familias, estados, organizaciones". Add BIS global USD credit outside the US and money market funds as actors, plus liquid assets by sector (households & nonprofits, companies, federal government, state & local governments) from the Fed Financial Accounts (Z.1). Scope assumption: sector detail is US-only (Z.1); outside the US only the BIS dollar credit. Context only, never scored.

## Tasks

| ID | Specs | Route | Status | Evidence |
|----|-------|-------|--------|----------|
| T0 | S3 | inline | done | gate 4a4c2d4; 1/12 pass → context-only (`research/liquidity/results.json`) |
| T0b | S3 | inline | done | M2 gate d3b9f13; 1/12 pass → context-only; signal = dollar (`results_m2.json`) |
| T0c | S3 | inline | done | China gate a5bf795; 0/9 pass → context-only (`results_china.json`) |
| T1 | S1,S4 | inline | done | c5bd09a — China M2 (Eastmoney) + stablecoins in `macro/sources.py`, 10 tests |
| T2 | S1,S4 | inline | done | 52573d4 — `macro/liquidity.py` net liquidity + 9 actors |
| T3 | S1,S4 | inline | done | 52573d4 — regime (tension = SOFR>IORB median 5d; else percentile 70/30) |
| T4 | S1,S4 | inline | done | 94164b5 card + API, 1e8f149 context line on `/`; screenshots checked |
| T6 | S5 | inline + explorer (Z.1 ids) | done | d848e6c — Z.1 by sector, OFR MMF total, BIS USD credit outside US (actor + block) |
| T5 | S1,S4 | inline | done | 87a050a — timer INSTALLED 2026-12-06 against this worktree; first run OK (tension, 5,774 bn) |

## Log

- L1 (2026-12-06) — "Ahora me gustaria incorporar a nuestras zonas de mercado la liquidez que hay ahora en el sistema, saber quiene está metiendo liquidez y quien la está drenando, busca información sobre esto y crea un plan para realizar un indicador de la liquidez"
- L2 (2026-12-06) — "sí, empieza con F0". Snapshot that day (FRED, no key): WALCL 6.738T, TGA 963B, RRP 0.5B → net ≈ 5.775T; SOFR 3.93 > IORB 3.90; stablecoins 278B (DefiLlama). Fed RMPs paused since Aug 2026, confirmed through mid-December.
- L3 (2026-12-06) — F0 run: 1/12 cells pass → liquidity is CONTEXT ONLY, never scored. Only NL_US 4w→SPX passes. 13w relationship is negative 2009–2019 and strong since 2020 (also 2022+): regime-dependent. NL_GLB 13w BTC strongest but fails the clock check (0.33). Next step: T1 (F1 data) unless the user changes direction.
- L4 (2026-12-06) — "Has usado las curvas M2 por ejemplo?" / "sí, monta la prueba con M2". New pre-registered gate `gate_m2.md` (d3b9f13). Global M2 = US+EZ+JP+UK in USD; China excluded (no current free source). Result 1/12 → context-only. US M2 and the 3-month-lead claim fail everywhere; the global-M2 edge disappears at constant FX → it is the dollar. Next: T1 unless the user changes direction.
- L5 (2026-12-06) — "Busca maneras indirectas de añadir la liquidez que china incorpora al sistema, no podemos dejarla atras" / "sí, monta la prueba con China". China M2 from Eastmoney (matches NBS within 0.0012 %), BIS credit impulse from FRED. 0/9 pass → context-only. Credit impulse is the only one positive IS and OOS on SPX/NDX/BTC but placebo p 0.18–0.30. China stays in the attribution as its own actor. Next: T1.
- L6 (2026-12-06) — /goal "prosigue con todas las secciones": start T1–T5.
- L7 (2026-12-06) — T1–T5 done in worktree `~/bots/market-zones-liquidez` (the live panels :8771/:8782/:8783 run from `~/bots/market-zones`, which I had switched to this branch for 19 min, 13:09–13:28 UTC; restored to `feat/fiscalidad-avanzada`, no restart or timer run in that window). Suite 949 passed. Live data 2026-12-02: net 5,774 bn, regime Tensión (SOFR 3.93 vs IORB 3.90, median spread 9 bp). Pending (user decision): merge into the deployed branch, then install `market-zones-liquidez.{service,timer}` adding the Telegram Environment lines from market-zones-alertas.
- L8 (2026-12-06) — gentle-ai assess main..HEAD (committed-only, untracked .venv link excluded): risk medium, review_due false (under_budget). No native review started.
- L9 (2026-12-06) — Stop hook: F5 must be finished. Installed `market-zones-liquidez.timer` in ~/.config/systemd/user pointing at the worktree (`~/bots/market-zones-liquidez`), daily 16:15 Madrid; manual run Result=success. No Telegram: market-zones-alertas has no MZ_TELEGRAM_* set either (only the commented example), so alerts go to the journal. Still the user's decision: merge feat/liquidez into the deployed branch (then repoint the unit to ~/bots/market-zones) and add Telegram credentials.
- L10 (2026-12-06) — "sí, haz la unión y subela a github". Merged feat/liquidez into feat/fiscalidad-avanzada (eb8a543, no conflicts, suite 1195 passed), restarted market-zones, @nacho, @nico (all /api/cartera/liquidez OK), timer repointed to ~/bots/market-zones (manual run success), both branches pushed. Worktree removed. Open: Telegram credentials (none configured for market-zones alerts); PR to main is the user's call.
- L11 (2026-12-06) — "abre la PR a main". Ruff fixes 6704c13 (also merged into feat/fiscalidad-avanzada 69d473e). PR #5 feat/liquidez → main: https://github.com/alejandrotp97-art/market-zones/pull/5. main CI was already red (3 ruff errors from fdf82a4, not touched).
- L12 (2026-12-06) — "Quiero que la liquidez le hagas una tarjeta en http://127.0.0.1:8771/regime". 7967b00: same card in /regime after the three signal blocks; liquidez.css now defines its own --liq-* colours (same values as ciclo) because /regime does not load ciclo.css. Merged to feat/fiscalidad-avanzada, panels restarted, both branches pushed (PR #5 updated).
- L13 (2026-12-06) — "Quiero que la grafica pued cambiar a una temporalidad de 1/3/5/10/20 años". b3e75d6: snapshot keeps 20 years (1045 weeks, from 2006-11-29); selector 1A·3A·5A·10A·20A in the card (default 3A, remembered in localStorage "liquidez-rango"); own .liq-seg styles so it works in /regime. Deployed, snapshot recomputed, panels restarted, branches pushed.
- L14 (2026-12-06) — "sí, añade el BIS y los fondos monetarios, quiero saber toda la liquidez que tiene el sistema contando las familias, estados, organizaciones".
- L15 (2026-12-06) — T6 deployed. Z.1 2026-Q2: 31,149 bn liquid assets (households & nonprofits 65 %, companies 22 %, rest of world 8 %, federal 3 %, state & local 3 %); MMF total 8,473 bn (OFR, Oct); BIS USD credit to non-banks outside US 15,133 bn (+8.1 % yoy). Federal +100 % yoy because the TGA was low in 2025-Q2. Suite 1214 passed, panels restarted, branches pushed.
