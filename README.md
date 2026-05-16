# warsh-fed-chair-spx-drawdown-forecast

Conditional Kevin Warsh Fed Chair to S&P 500 drawdown forecast system.

The product is an auditable forecast model:

> Conditional on Kevin Warsh officially becoming Federal Reserve Chair, estimate
> the S&P 500 price-index drawdown distribution over the first 126 available
> FRED `SP500` observations after official T0.

Current status: conditional until official Federal Reserve or White House
sources resolve Warsh T0. Do not mix Senate confirmation, official swearing-in,
first chaired FOMC, or first full trading-day `SP500` close.

## Active Design

Read first:

```text
docs/woshi-forecast-brief.md
```

Active model:

```text
Final Drawdown Distribution
= 25% Historical Prior
+ 55% Factor-Weighted Conditional Distribution
+ 20% Market-Implied Proxy
```

The LLM/galaxy layer produces factor posteriors and aggregation guidance. Final
quantiles, threshold probabilities, scenario probabilities, model weights, and
T0/P0 resolution are deterministic code outputs.

## Main Pipeline

```bash
./scripts/fetch_woshi_public_supplements.py --as-of 2026-05-15
./scripts/build_woshi_local_database.py --as-of 2026-05-15 --offline
./scripts/build_woshi_factor_contexts.py --as-of 2026-05-15
./scripts/run_woshi_galaxy.sh
./scripts/collect_galaxy_factor_cards.py --run-dir runs/galaxy/2026-05-15/woshi_factor_cards_v2_codex_sub2api_k2 --as-of 2026-05-15
./scripts/build_woshi_aggregate_forecast.py --as-of 2026-05-15
/Users/weichy/Desktop/Doing-Right-Things/FutureX/papers/galaxy-selfevolve/.venv/bin/python scripts/build_woshi_report.py --as-of 2026-05-15
./scripts/refresh_data_catalog.py
```

## Active Outputs

```text
data/generated/agent_card_inputs/*.json
data/generated/factor_contexts/*.json
data/generated/agent_cards/<as_of>/*.json
data/generated/capital_flow_source_ledgers/<as_of>/*.json
data/generated/woshi_aggregate_forecast_latest.json
data/forecasts/<as_of>/woshi_aggregate_forecast.json
reports/woshi_<as_of>/warsh_spx_report.md
```

The aggregate artifact now uses:

```text
factor_agent_model
aggregation_guidance
model_decision
forecast_distribution
scenario_table
monitoring_dashboard
```

Legacy hand-written house-view / investor-memo logic is not the active contract.

## Data Start Points

```text
data/context/agent_data_pack.json
data/MANIFEST.json
data/generated/woshi_calibration_context.json
data/normalized/market/series_coverage.csv
```

FRED `SP500` is the resolution price source. Wind is paid supplementary data and
must be labeled as such. Extended SPX is alternate calibration only.

Large raw snapshots, normalized row-level ledgers, and galaxy run transcripts
are local reproducibility artifacts and are intentionally ignored by git. Use
the refresh commands below to regenerate them when needed.

## Question Inputs

```text
data/questions/woshi-factor-card-prompts-v2.jsonl
data/questions/woshi-capital-flow-source-scout-prompts.jsonl
```

`data/questions/woshi-source-scout-prompts.jsonl` is retained only for legacy
Warsh/AI source-ledger tasks. Future galaxy work should be bounded factor cards
or source ledgers; final forecast construction belongs to local deterministic
scripts.

## Checks

```bash
node -e 'for (const l of require("fs").readFileSync("data/questions/woshi-factor-card-prompts-v2.jsonl","utf8").trim().split(/\n/)) JSON.parse(l)'
node -e 'for (const l of require("fs").readFileSync("data/questions/woshi-capital-flow-source-scout-prompts.jsonl","utf8").trim().split(/\n/)) JSON.parse(l)'
bash -n scripts/run_woshi_galaxy.sh
python3 -m py_compile scripts/fetch_woshi_public_supplements.py scripts/build_woshi_local_database.py scripts/build_woshi_factor_contexts.py scripts/build_woshi_aggregate_forecast.py scripts/build_woshi_report.py scripts/collect_galaxy_factor_cards.py scripts/collect_galaxy_source_ledgers.py scripts/check_woshi_galaxy_run.py scripts/refresh_data_catalog.py
```

## Research-Grade Gates

Not research-grade until rolling backtests, CRPS/Brier/calibration coverage,
true SPX 6M options surface, OIS/futures path, AI revenue/cloud revenue/semis
revisions, and explicit reviewer pass/fail layers are implemented.
