# Woshi Factor-Agent Forecast

Generated: 2026-05-16T07:43:26Z
As of: 2026-05-15 Asia/Shanghai
Status: factor_agent_model_forecast

## Executive Summary

- Model decision: elevated_drawdown_risk (typical -4.8%; expected -7.9%).
- Distribution role: deterministic forecast output from factor-agent posteriors and local calibration data.
- Risk regime: Elevated-risk regime (Risk Score 0.785).
- Median DD_entry_6m: -4.8%.
- P(DD <= -10%): 25.4%; P(DD <= -15%): 18.6%; P(DD <= -20%): 9.2%.
- Biggest bearish drivers: Equity Valuation & Market Structure: Valuation/structure remains the clearest bearish local factor: forward P/E is 21.0x versus 19.9x 5y and 18.9x 10y averages, RSP/SPY is down 5.319265% over 20 observations, QQQ/SPY is up 6.286567%, and SPY top-10 concentration is 39.665085% with Mag7 at 35.045032%.; Rates & Liquidity: Restrictive rates are a clear risk input: DGS10 4.46% (0.37pp/3m) and DFII10 1.99% (0.19pp/3m). Liquidity is not in acute drain mode because WRESBAL is 3102810.0mm with 163253.0mm 3m change.
- Biggest offset: Credit & Financial Stability: Credit/financial conditions remain an offset to left-tail risk: HY OAS is 2.76% and tightening, IG OAS is 0.76%, NFCI is -0.524, and HYG/LQD has improved over the past 20 observations.

## Factor Scorecard

| Factor | Weight | Score | Weighted | Confidence | Signal |
|---|---:|---:|---:|---|---|
| Rates & Liquidity | 18 | 1.00 | 0.180 | medium | Restrictive rates are a clear risk input: DGS10 4.46% (0.37pp/3m) and DFII10 1.99% (0.19pp/3m). Liquidity is not in acute drain mode because WRESBAL is 3102810.0mm with 163253.0mm 3m change. |
| Macro Growth & Inflation | 15 | 0.50 | 0.075 | medium | Inflation compensation is elevated/rising (T10YIE 2.47%, T5YIE 2.67%) and the front end is firmer, while CY2026 EPS growth around 21.0% is an offset; net signal is mildly bearish but not a hard-landing trigger. |
| Equity Valuation & Market Structure | 15 | 2.00 | 0.300 | high | Valuation/structure remains the clearest bearish local factor: forward P/E is 21.0x versus 19.9x 5y and 18.9x 10y averages, RSP/SPY is down 5.319265% over 20 observations, QQQ/SPY is up 6.286567%, and SPY top-10 concentration is 39.665085% with Mag7 at 35.045032%. |
| AI Bubble / Productivity | 12 | 1.50 | 0.180 | medium | AI/mega-cap leadership remains strong and narrow: QQQ/SPY 6.286567%, XLK/SPY 12.622661%, RSP/SPY -5.319265%, SPY Mag7 35.045032%; SEC capex/OCF ratios: MSFT 0.661454x, META 0.589493x, GOOGL 0.779078x. |
| Warsh Policy Reaction Function | 12 | 0.50 | 0.060 | medium | Warsh reaction-function risk is conditional rather than active: official-status ledger is unresolved_no_official_t0; current official chair page shows Jerome H. Powell; T0/P0 remain dynamic. |
| Credit & Financial Stability | 10 | -1.00 | -0.100 | high | Credit/financial conditions remain an offset to left-tail risk: HY OAS is 2.76% and tightening, IG OAS is 0.76%, NFCI is -0.524, and HYG/LQD has improved over the past 20 observations. |
| Positioning / Options / Technicals | 8 | 0.50 | 0.040 | medium | Positioning/technicals remain mildly bearish overall: calm vol pricing (VIX 17.26, VIX-VXV -3.59) argues against an active stress regime, but breadth is weak and leadership is increasingly narrow via RSP/SPY -5.319265% and QQQ/SPY +6.286567% over 20 observations. |
| Fiscal / Geopolitical / U.S. Structural Regime | 10 | 0.50 | 0.050 | low | Structural-regime risk remains a small watch item rather than an active left-tail trigger: local evidence shows elevated long-rate and curve proxies, but the direct auction, oil/DXY, and geopolitical shock ledgers needed to confirm broader fiscal/geopolitical stress are still missing. |

## Forecast Distribution

| Metric | Value |
|---|---:|
| mean DD_entry_6m | -7.9% |
| q10 | -19.6% |
| q25 | -10.2% |
| q50 | -4.8% |
| q75 | -2.5% |
| q90 | -1.1% |
| P(DD <= -10%) | 25.4% |
| P(DD <= -15%) | 18.6% |
| P(DD <= -20%) | 9.2% |
| P(DD <= -30%) | 2.7% |

## Caveat

This is a factor-agent model artifact, not a research-grade backtest-calibrated ensemble. It is source-bounded and reproducible, but the largest missing inputs are true SPX 6M options data, OIS/futures path, AI revenue/cloud revenue/semis revisions, and full rolling backtests.
