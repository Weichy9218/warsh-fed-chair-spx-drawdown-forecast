# AGENTS.md

## Scope

This workspace is for the Kevin Warsh / Fed-chair factor-agent market forecast
task. Forecast work must be auditable, source-bounded, model-driven, and
suitable for bounded `galaxy-selfevolve` factor-card runs.

## Working Rules

- 默认用中文总结；保留 technical terms, tickers, APIs, schema names in English.
- Forecast remains conditional until official Federal Reserve or White House
  sources resolve Warsh T0.
- T0/P0: official swearing-in / first official day, then first full U.S.
  trading day FRED `SP500` close.
- 不混用 Senate confirmation date、official swearing-in date、first chaired
  FOMC date。
- 不把社媒图片当 source of truth。图片只能作为 hypothesis / framing seed。
- 不伪造 Warsh 上台日期、市场价格、prediction-market odds 或 citations。
- 金融输出不是投资建议；目标是 forecast-agent modeling and reproducible
  forecast artifacts.

## Active Contract

Read first:

```text
docs/woshi-forecast-brief.md
```

Active pipeline:

```text
local/public data
  -> factor contexts
  -> galaxy factor-posterior agents
  -> collected factor cards
  -> aggregation guidance / supervisor diagnostics
  -> deterministic aggregate forecast
  -> detailed model report
```

Active model:

```text
Final Drawdown Distribution
= 25% Historical Prior
+ 55% Factor-Weighted Conditional Distribution
+ 20% Market-Implied Proxy
```

LLM/galaxy may guide factor posteriors, source ledgers, double-counting checks,
missing-data severity, and narrative synthesis. LLM/galaxy must not directly set
final quantiles, threshold probabilities, model weights, or T0/P0.

## Factor Posterior Contract

8-factor scorecard uses `-2..+2` scores:

```text
F1 Rates & Liquidity                              18%
F2 Macro Growth & Inflation                       15%
F3 Equity Valuation & Market Structure            15%
F4 AI Bubble / Productivity                       12%
F5 Warsh Policy Reaction Function                 12%
F6 Credit & Financial Stability                   10%
F7 Positioning / Options / Technicals              8%
F8 Fiscal / Geopolitical / U.S. Structural Regime 10%
```

Each factor card is a posterior input with score, confidence, trigger status,
source-dated evidence, missing data, and what would change the score. It is not a
macro essay and not a final forecast.

## Local Layout

```text
docs/
  woshi-forecast-brief.md
data/
  README.md
  MANIFEST.json
data/context/
  agent_data_pack.json
  current_market_snapshot.json
  wind_market_snapshot.json
data/generated/
  factor_contexts/*.json
  agent_card_inputs/*.json
  agent_cards/<as_of>/*.json
  capital_flow_source_ledgers/<as_of>/*.json
  woshi_aggregate_forecast_latest.json
  woshi_calibration_context.json
data/forecasts/<as_of>/
  woshi_aggregate_forecast.json
  factor_scorecard.csv
  README.md
reports/woshi_<as_of>/
  warsh_spx_report.md
scripts/
  build_woshi_factor_contexts.py
  run_woshi_galaxy.sh
  collect_galaxy_factor_cards.py
  build_woshi_aggregate_forecast.py
  build_woshi_report.py
```

## Agent Data Use

For local-data-aware work, read in this order:

```text
data/context/agent_data_pack.json
data/MANIFEST.json
data/generated/woshi_calibration_context.json
data/normalized/market/series_coverage.csv
```

Do not scan large normalized CSVs unless the compact pack identifies the needed
table. FRED `SP500` remains the resolution source. Wind is paid supplementary
market data and must be labeled as such. Extended SPX is alternate calibration
only.

## Galaxy Handoff

Use:

```text
data/questions/woshi-factor-card-prompts-v2.jsonl
data/questions/woshi-capital-flow-source-scout-prompts.jsonl
```

Factor workers return factor cards only. Source-scout workers return source
ledgers only. Do not ask galaxy workers to write final reports or final
drawdown probabilities.

## Low-Value / Legacy Paths

- Hand-written `house_view_decision` logic is legacy and not active.
- Investor-memo-only report logic is legacy; active report is a detailed model
  report.
- Old full-forecast prompts should not be revived.
- Generated backups, staging cards, duplicate reports, and colleague zip
  packages are derived artifacts, not system-of-record inputs.

## Verify

At minimum:

```bash
node -e 'for (const l of require("fs").readFileSync("data/questions/woshi-factor-card-prompts-v2.jsonl","utf8").trim().split(/\n/)) JSON.parse(l)'
node -e 'for (const l of require("fs").readFileSync("data/questions/woshi-capital-flow-source-scout-prompts.jsonl","utf8").trim().split(/\n/)) JSON.parse(l)'
bash -n scripts/run_woshi_galaxy.sh
python3 -m py_compile scripts/fetch_woshi_public_supplements.py scripts/build_woshi_local_database.py scripts/build_woshi_factor_contexts.py scripts/build_woshi_aggregate_forecast.py scripts/build_woshi_report.py scripts/collect_galaxy_factor_cards.py scripts/collect_galaxy_source_ledgers.py scripts/check_woshi_galaxy_run.py scripts/refresh_data_catalog.py
```
