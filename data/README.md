# Warsh Fed Chair SPX Drawdown Forecast Data Catalog

Generated: `2026-05-16T07:30:51Z`

This directory is the local evidence database for the Warsh/Fed-chair drawdown forecast. Agents should treat it as the source-bounded starting point, not as a loose cache.

## Agent Start Here

1. Read `data/context/agent_data_pack.json` first.
2. Read `data/MANIFEST.json` for row counts, hashes, and table roles.
3. Read `data/generated/woshi_calibration_context.json` for the full current bundle.
4. Only then open large ledgers under `data/normalized/**` if a task needs row-level evidence.

Hard rule: FRED `SP500` is the resolution source. Wind is a paid supplementary market-state layer.

For mixed long-form tables, use `data/normalized/market/series_coverage.csv` to check per-series coverage before making claims. For example, broad FRED rows include older rates history, while the local FRED `SP500` layer starts in 2016.

## Table Index

| Table | Rows | Date range | Source layer | Agent use |
|---|---:|---|---|---|
| `data/normalized/market/fred_series.csv` | 118515 | 1954-07-01 to 2026-05-14 | FRED public data | Use for public, reproducible market state and the FRED SP500 resolution series. |
| `data/normalized/market/sp500_rolling_126_drawdowns.csv` | 2388 | 2016-05-16 to 2025-11-11 | derived from FRED SP500 | Use for recent-history drawdown quantiles and threshold priors. |
| `data/normalized/market/extended_spx_prices.csv` | 19212 | 1950-01-03 to 2026-05-13 | user-provided alternate SPX daily close history | Use only when present and explicitly cited as an alternate calibration layer. |
| `data/normalized/market/extended_spx_rolling_126_drawdowns.csv` | 19087 | 1950-01-03 to 2025-11-11 | derived from alternate SPX daily close history | Use for historical calibration only when the alternate source is present and accepted. |
| `data/normalized/events/fed_chair_transitions.csv` | 11 | 1936-02-01 to 2018-02-05 | official Fed chair dates plus FRED SP500 where coverage permits | Use to reason about what chair-transition evidence is known versus missing. |
| `data/normalized/events/fed_chair_transitions_extended_spx.csv` | 11 | 1936-02-01 to 2018-02-05 | official Fed chair dates plus alternate SPX daily close history | Use to reduce F1 sample fragility only when source metadata is accepted. |
| `data/normalized/events/warsh_official_status_ledger.csv` | 5 | 2026-05-15T18:21:34Z to 2026-05-15T18:21:34Z | official Federal Reserve / White House / Congress / Senate pages | Use for F5/F7 Warsh status before reading news reports. |
| `data/normalized/market/current_market_snapshot.csv` | 21 | 2026-05-08 to 2026-05-14 | FRED plus FactSet | Use as compact current public source context. |
| `data/normalized/market/market_state_features.csv` | 23 | 2026-05-08 to 2026-05-14 | derived from FRED public data | Use as the first structured table for F3/F4/F5 factor cards before opening long FRED history. |
| `data/normalized/market/wind_series.csv` | 7701 | 2025-05-15 to 2026-05-15 | Wind paid database | Use for breadth, concentration, sector, credit ETF, duration ETF, and cross-source checks. |
| `data/normalized/market/wind_market_snapshot.csv` | 32 | 2026-05-15 to 2026-05-15 | Wind paid database | Use as compact paid-data current market snapshot. |
| `data/normalized/market/wind_derived_indicators.csv` | 6 | 2026-05-15 to 2026-05-15 | derived from Wind paid database | Use as market structure and risk appetite proxy inputs. |
| `data/normalized/market/sec_ai_capex_ocf.csv` | 11 | 2025-04-27 to 2026-03-31 | SEC companyfacts API | Use for F4 AI capex/OCF evidence before web search. |
| `data/normalized/market/sec_ai_capex_ocf_diagnostics.csv` | 2 |  to  | SEC companyfacts API | Use to distinguish real missing tags from agent search failure. |
| `data/normalized/market/spy_holdings.csv` | 505 | 14-May-2026 to 14-May-2026 | State Street public SPY holdings | Use as a public S&P 500 concentration proxy. |
| `data/normalized/market/spy_concentration_metrics.csv` | 3 | 14-May-2026 to 14-May-2026 | derived from State Street public SPY holdings | Use for F3/F4 concentration evidence. |
| `data/normalized/market/series_coverage.csv` | 49 | 1954-07-01 to 2026-05-15 | derived catalog from FRED and Wind | Use before interpreting broad table date ranges; this avoids mistaking mixed-table coverage for SP500 coverage. |

## Refresh Commands

Public/FRED + FactSet layer:

```bash
./scripts/build_woshi_local_database.py --as-of YYYY-MM-DD
./scripts/build_woshi_local_database.py --as-of YYYY-MM-DD --offline
```

Wind paid-data supplement:

```bash
MCP_WIND_REMOTE_URL=<wind-mcp-url> MCP_WIND_AUTH_TOKEN=<token> \
./scripts/fetch_woshi_wind.py --as-of YYYY-MM-DD --lookback-days 365
```

Refresh this catalog after either data script:

```bash
./scripts/refresh_data_catalog.py
```

## Source Discipline

- Do not cite Wind as public evidence.
- Do not fill `NA` Fed-chair transition rows without a labeled alternate price layer.
- Do not use social-media charts as source of truth.
- Do not make Warsh `T0` factual until official Federal Reserve or White House evidence exists.
