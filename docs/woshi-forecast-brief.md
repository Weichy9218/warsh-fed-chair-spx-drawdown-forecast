# Warsh 6M SPX Drawdown Factor-Agent Model

Last updated: 2026-05-16

## 1. Objective

本项目不是预测 Kevin Warsh 是否上任，也不是写宏观观点文章。产品是一个
auditable factor-agent forecast model：

> Conditional on Kevin Warsh officially becoming Federal Reserve Chair, estimate
> the distribution of S&P 500 price-index drawdown over the first 126 available
> FRED `SP500` observations after official T0.

输出必须包含：factor-agent posterior cards、aggregation guidance、deterministic
forecast artifact、scenario/monitoring tables、missing-data ledger、detailed
model report。金融输出不是投资建议。

## 2. Resolution Rule

```text
T0_primary = official swearing-in / first official day as Federal Reserve Chair
P0 = FRED SP500 close on first full U.S. trading day on or after T0_primary
Window = 126 consecutive available FRED SP500 observations, P0 as day 1

DD_entry_6m = 100 * (min(SP500_t in Window) / P0 - 1)
MDD_path_6m = 100 * min_v(SP500_v / max_u<=v(SP500_u) - 1)
```

主模型使用 `DD_entry_6m`；报告附带 `MDD_path_6m`。FRED `SP500` 是唯一
resolution price source。Wind 是 paid supplementary market-state layer，不能替代
FRED resolution。

事件口径：

| Anchor | Use |
|---|---|
| Senate confirmation date | event-study / market reaction only |
| official swearing-in / first official day | primary T0 and P0 baseline |
| first chaired FOMC | policy-event study only |

## 3. System Architecture

```text
local/public data
  -> factor contexts
  -> galaxy factor-posterior agents
  -> card collection and validation
  -> LLM aggregation guidance / supervisor diagnostics
  -> deterministic aggregation model
  -> detailed model report
```

The LLM is not the final probability engine. Its high-value roles are:

1. produce bounded factor posterior cards;
2. scout and summarize source ledgers;
3. guide aggregation by identifying double counting, nonlinear gates, and
   missing-data severity;
4. write a readable model report from fixed artifacts.

Final quantiles, threshold probabilities, scenario probabilities, model weights,
and T0/P0 resolution are deterministic code outputs.

## 4. Top-Level Model

当前 active model:

```text
Final Drawdown Distribution
= 25% Historical Prior
+ 55% Factor-Weighted Conditional Distribution
+ 20% Market-Implied Proxy
```

| Module | Weight | Role |
|---|---:|---|
| Historical Prior | 25% | FRED `SP500` rolling 126-observation drawdown baseline |
| Factor-Weighted Conditional | 55% | 8 factor-agent posteriors shift the historical distribution |
| Market-Implied Proxy | 20% | VIX/VXV/VIX-level proxy until true SPX 6M option surface exists |

Do not confuse the model with a linear “factor score = drawdown” rule. The score
selects/warps a distribution; the output remains a distribution with threshold
probabilities.

## 5. Factor-Agent Posterior Contract

Each factor agent outputs one JSON object. It estimates a bounded posterior for
one factor, not the final forecast.

Required role:

```text
factor_score in {-2, -1.5, -1, -0.5, 0, 0.5, 1, 1.5, 2}
confidence in {low, medium, high}
trigger_status in {inactive, watch, active}
weighted_contribution = weight * factor_score / 100
```

Required evidence fields:

```json
{
  "schema_version": "woshi_factor_card_v2",
  "module": "F1_rates_liquidity",
  "as_of": "2026-05-15 Asia/Shanghai",
  "factor": "F1_rates_liquidity",
  "weight": 18,
  "factor_score": 1.0,
  "weighted_contribution": 0.18,
  "confidence": "medium",
  "raw_indicators": [],
  "latest_signal": "...",
  "evidence": [
    {
      "claim": "...",
      "value": "...",
      "source": "file or URL",
      "date": "YYYY-MM-DD",
      "direction": "bearish|offset|mixed",
      "caveat": "..."
    }
  ],
  "trigger_status": "watch",
  "what_would_change_this_score": "...",
  "double_counting_guardrail": "...",
  "missing_data": [],
  "source_ledger_refs": [],
  "capital_flow_axis_impacts": [],
  "aggregation_notes": "..."
}
```

Forbidden for factor agents:

- final drawdown quantiles;
- threshold probabilities;
- model weights;
- report prose;
- investment advice;
- T0/P0 resolution without official Federal Reserve or White House source.

## 6. Factors

| Factor | Weight | Core posterior question |
|---|---:|---|
| F1 Rates & Liquidity | 18 | Are rates, real yields, curve, reserves/TGA/RRP, and liquidity conditions raising drawdown risk? |
| F2 Macro Growth & Inflation | 15 | Is the macro mix soft landing, sticky inflation, stagflation, or recessionary? |
| F3 Equity Valuation & Market Structure | 15 | Are valuation, concentration, breadth, and buyback support fragile? |
| F4 AI Bubble / Productivity | 12 | Is AI a validated cash-flow/productivity support or a crowded capex/payback risk? |
| F5 Warsh Policy Reaction Function | 12 | Does Warsh change Fed put, QT, policy path, independence, or market-rescue expectations? |
| F6 Credit & Financial Stability | 10 | Are credit, funding, CRE/banks/private credit creating a left-tail accelerator? |
| F7 Positioning / Options / Technicals | 8 | Are options, skew, dealer gamma, CTA/HF exposure, ETF flows, breadth, and momentum amplifying repricing? |
| F8 Fiscal / Geopolitical / U.S. Structural Regime | 10 | Are fiscal, Treasury demand, dollar, oil, tariffs, or geopolitics weakening the normal rescue channel? |

Risk score:

```text
Risk Score = sum(factor_weight * factor_score / 100)
```

Regime mapping:

| Risk Score | Regime |
|---:|---|
| < -0.5 | Low-risk |
| -0.5 to 0.5 | Normal |
| 0.5 to 1.1 | Elevated-risk |
| > 1.1 | Tail-risk |

## 7. Aggregation Guidance

`aggregation_guidance` is a model-supervisor layer. It is generated from factor
cards, source ledgers, and capital-flow synthesis. It guides interpretation but
does not overwrite final probabilities.

Allowed LLM influence:

- propose factor score revisions with source-dated evidence;
- flag double counting and stale evidence;
- identify nonlinear gates;
- classify missing-data severity;
- improve report narrative and caveats.

Forbidden LLM influence:

- overwrite final quantiles or probabilities;
- change model weights without an explicit code/config edit;
- resolve T0/P0 from non-official sources;
- invent prices, odds, citations, or metrics.

Nonlinear gates:

| Gate | Rule |
|---|---|
| Credit/funding | F6 is a crash gatekeeper. Benign credit caps crash language; active stress can accelerate left tail. |
| Warsh event | F5 remains conditional until official T0 or source-dated policy/market repricing evidence arrives. |
| Options surface | VIX/VXV is only a proxy until SPX 6M IV/skew/put-cost/dealer-gamma are available. |

## 8. Capital-Flow Synthesis

The 8 factors are evidence channels. The narrative mechanism is synthesized by
capital flow:

```text
Capital Flow Thesis
= flow_quantity  # 流量
+ flow_direction # 流向
+ flow_velocity  # 流速
```

| Axis | Core question |
|---|---|
| flow_quantity | How much marginal risk-bearing liquidity/cash-flow/credit capacity is available? |
| flow_direction | Is capital broadening into equities, concentrating in AI/mega-cap, or rotating to cash/Treasuries/USD? |
| flow_velocity | Can rates/options/positioning/policy/funding channels turn repricing into fast drawdown? |

Credit/funding is not an ordinary parallel factor. It decides whether a
valuation/rates/AI correction stays contained or becomes a crash regime.

## 9. Data Contract

Read order for local-data-aware work:

```text
data/context/agent_data_pack.json
data/MANIFEST.json
data/generated/woshi_calibration_context.json
data/normalized/market/series_coverage.csv
```

Main tables:

| File | Use |
|---|---|
| `data/normalized/market/fred_series.csv` | public FRED series including resolution `SP500` |
| `data/normalized/market/sp500_rolling_126_drawdowns.csv` | FRED-only rolling baseline |
| `data/normalized/events/fed_chair_transitions.csv` | official Fed chair starts where FRED windows are computable |
| `data/normalized/market/current_market_snapshot.csv` | FRED/FactSet-style current snapshot |
| `data/normalized/market/market_state_features.csv` | compact rates/credit/liquidity/VIX features |
| `data/normalized/market/wind_derived_indicators.csv` | Wind paid ratios: QQQ/SPY, RSP/SPY, HYG/LQD, XLK/SPY, TLT/IEF |
| `data/normalized/market/sec_ai_capex_ocf.csv` | SEC-derived AI capex/OCF evidence |
| `data/normalized/market/spy_concentration_metrics.csv` | SPY top-10/Mag7 concentration |
| `data/generated/agent_cards/<as_of>/*.json` | collected factor-agent posteriors |
| `data/generated/capital_flow_source_ledgers/<as_of>/*.json` | source-scout ledgers |
| `data/generated/woshi_aggregate_forecast_latest.json` | latest factor-agent forecast artifact |

Hard rules:

- FRED `SP500` is the resolution source.
- Wind must be labeled paid supplementary data.
- Extended SPX is alternate calibration only.
- Social-media images are hypothesis seeds only.
- Every load-bearing number needs source, date, value, caveat, and path/URL.

## 10. Commands

Generate factor contexts and prompts:

```bash
./scripts/build_woshi_factor_contexts.py --as-of 2026-05-15
```

Run bounded galaxy cards:

```bash
./scripts/run_woshi_galaxy.sh
```

Collect completed cards:

```bash
./scripts/collect_galaxy_factor_cards.py \
  --run-dir runs/galaxy/2026-05-15/woshi_factor_cards_v2_codex_sub2api_k2 \
  --as-of 2026-05-15
```

Collect source ledgers:

```bash
./scripts/collect_galaxy_source_ledgers.py \
  --run-dir runs/galaxy/2026-05-16/woshi_capital_flow_source_scout_codex_sub2api_haoxiang \
  --as-of 2026-05-15
```

Build deterministic aggregate:

```bash
./scripts/build_woshi_aggregate_forecast.py --as-of 2026-05-15
```

Build detailed report:

```bash
/Users/weichy/Desktop/Doing-Right-Things/FutureX/papers/galaxy-selfevolve/.venv/bin/python scripts/build_woshi_report.py --as-of 2026-05-15
```

Refresh catalog:

```bash
./scripts/refresh_data_catalog.py
```

## 11. Active Outputs

The active system should produce:

1. `factor_agent_model`: factor posteriors, evidence counts, missing-data counts.
2. `aggregation_guidance`: supervisor rules, nonlinear gates, source-ledger use.
3. `model_decision`: directional call, point estimate, rerun triggers.
4. `forecast_distribution`: mean/median/quantiles and threshold probabilities.
5. `scenario_table`: deterministic scenario probabilities and early warnings.
6. `monitoring_dashboard`: indicators, thresholds, and forecast implication.
7. `reports/woshi_<as_of>/warsh_spx_report.md`: detailed model report.

旧版 hand-written house-view / investor-memo logic is legacy and should not be
used as the active contract.

## 12. Research-Grade Upgrade Gates

Do not label the system research-grade until these are complete:

- rolling backtest versus unconditional, VIX-only, valuation-only, credit-only,
  and chair-transition-only benchmarks;
- calibration metrics: CRPS, Brier score, calibration curve, 80/90% coverage,
  false alarm rate, tail hit rate;
- true SPX 6M option surface / skew / put-cost / dealer gamma;
- OIS / fed-funds futures path through the forecast horizon;
- direct AI revenue/cloud revenue, semis EPS revisions, and broader AI payback
  evidence;
- explicit reviewer pass/fail layer for factor cards and reports.
