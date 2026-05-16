#!/usr/bin/env python3
"""Build the Warsh factor-agent SPX drawdown model report with figures.

Core responsibility: turn the already-generated Woshi forecast artifacts into a
source-bounded, figure-rich Markdown report. The report explains the model,
factor-agent posteriors, supervisor aggregation guidance, and deterministic
forecast output without introducing new market data.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import textwrap
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_AS_OF = "2026-05-15"

FORECAST_PATH = ROOT / "data" / "generated" / "woshi_aggregate_forecast_latest.json"
CALIBRATION_PATH = ROOT / "data" / "generated" / "woshi_calibration_context.json"
ROLLING_PATH = ROOT / "data" / "normalized" / "market" / "sp500_rolling_126_drawdowns.csv"
EXTENDED_ROLLING_PATH = ROOT / "data" / "normalized" / "market" / "extended_spx_rolling_126_drawdowns.csv"
FRED_SERIES_PATH = ROOT / "data" / "normalized" / "market" / "fred_series.csv"
MARKET_STATE_PATH = ROOT / "data" / "normalized" / "market" / "market_state_features.csv"
WIND_SERIES_PATH = ROOT / "data" / "normalized" / "market" / "wind_series.csv"
WIND_INDICATORS_PATH = ROOT / "data" / "normalized" / "market" / "wind_derived_indicators.csv"
CHAIR_TRANSITIONS_EXTENDED_PATH = ROOT / "data" / "normalized" / "events" / "fed_chair_transitions_extended_spx.csv"
CAPITAL_FLOW_LEDGER_ROOT = ROOT / "data" / "generated" / "capital_flow_source_ledgers"

PLOT_STYLE = {
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "axes.edgecolor": "#333333",
    "axes.labelcolor": "#222222",
    "axes.titlecolor": "#111111",
    "xtick.color": "#333333",
    "ytick.color": "#333333",
    "grid.color": "#D9DEE7",
    "grid.linewidth": 0.8,
    "font.size": 10,
    "axes.titlesize": 13,
    "axes.labelsize": 10,
    "legend.fontsize": 9,
    "axes.unicode_minus": False,
}

PALETTE = {
    "navy": "#2B4C7E",
    "teal": "#0F8B8D",
    "green": "#4E937A",
    "gold": "#D99A30",
    "red": "#C44E52",
    "purple": "#7B68A6",
    "gray": "#68737D",
    "light_gray": "#EEF1F5",
}

FACTOR_SHORT_LABELS = {
    "F1_rates_liquidity": "F1\nRates\nLiquidity",
    "F2_macro_growth_inflation": "F2\nMacro\nInflation",
    "F3_equity_valuation_market_structure": "F3\nValuation\nStructure",
    "F4_ai_bubble_productivity": "F4\nAI\nProductivity",
    "F5_warsh_policy_reaction": "F5\nWarsh\nReaction",
    "F6_credit_financial_stability": "F6\nCredit\nStability",
    "F7_positioning_options_technicals": "F7\nPositioning\nTechnicals",
    "F8_fiscal_geo_structural_regime": "F8\nFiscal\nGeo",
}


def load_aggregate_module() -> Any:
    module_path = ROOT / "scripts" / "build_woshi_aggregate_forecast.py"
    spec = importlib.util.spec_from_file_location("woshi_aggregate_model", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot import aggregate model from {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def repo_rel(path: Path) -> str:
    return path.resolve().relative_to(ROOT).as_posix()


def pct(value: float, digits: int = 1) -> str:
    return f"{100 * value:.{digits}f}%"


def signed_pct(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}%"


def format_float(value: Any, digits: int = 1, suffix: str = "") -> str:
    try:
        return f"{float(value):.{digits}f}{suffix}"
    except (TypeError, ValueError):
        return "NA"


def translate_assumption_item(value: Any) -> str:
    mapping = {
        "Model weights": "模型三块权重",
        "Risk-score to distribution shift": "风险分数如何变成回撤分布",
        "Market-implied proxy": "市场定价代理",
        "Factor scores": "因子 agent 分数",
        "Scenario probabilities": "情景概率",
        "Warsh policy reaction factor": "Warsh 政策反应因子",
    }
    return mapping.get(str(value), str(value))


def translate_judgment_level(value: Any) -> str:
    mapping = {
        "high": "高",
        "medium_high": "中高",
        "medium": "中",
        "low": "低",
    }
    return mapping.get(str(value), str(value))


def translate_assumption_reason(value: Any) -> str:
    mapping = {
        "Weights are design choices, not learned from rolling backtests yet.": "25/55/20 是建模选择，还没有通过滚动回测学出来。",
        "The shift size is a heuristic mapping from factor score to drawdown distribution.": "风险分数左移多少回撤分布，目前是规则设定，不是统计估计。",
        "It is not a true SPX 6M option surface and does not use skew or put-cost directly.": "现在只用 VIX/VXV 近似市场风险，没有直接用 6 个月期权分布、偏斜或保护成本。",
        "Agent scores synthesize evidence but are not yet statistically estimated coefficients.": "因子 agent 是证据综合，不是由历史样本估计出的回归系数。",
        "Scenario base rates and sensitivities are manually specified.": "情景的基础概率和调节幅度是人工设定的。",
        "Reaction-function interpretation depends on primary corpus and market response that are incomplete.": "Warsh 的政策反应还缺官方文本、上任后的市场反应和利率市场证据。",
    }
    return mapping.get(str(value), str(value))


def translate_assumption_upgrade(value: Any) -> str:
    mapping = {
        "Estimate or grid-search weights with rolling out-of-sample CRPS/Brier/calibration metrics.": "用滚动样本外回测来估计或搜索权重，并检查校准误差。",
        "Calibrate with historical factor vectors, nearest-neighbor windows, or a supervised distributional model.": "用历史因子向量、相似窗口或监督式分布模型来校准左移幅度。",
        "Replace with SPX 6M implied distribution, downside skew, put-cost, dealer gamma, and rates-vol inputs.": "接入 SPX 6 个月期权隐含分布、下跌保护成本、交易商 gamma 和利率波动率。",
        "Add reviewer pass/fail, score-change logs, and historical calibration of factor-score vectors.": "增加 reviewer 通过/拒绝、分数修改日志，并回测因子分数向量。",
        "Treat scenarios as narrative stress tests until backtested base rates exist.": "在有回测基础概率前，只把情景当作解释路径的压力测试。",
        "Use official speeches, first communications, OIS/fed-funds path, and event windows after T0 resolves.": "等 T0 官方确认后，加入官方讲话、首次沟通、利率期货路径和事件窗口反应。",
    }
    return mapping.get(str(value), str(value))


def translate_missing_data(value: Any) -> str:
    mapping = {
        "SPX 6M option surface, downside skew, put-cost and dealer-gamma table.": "缺 SPX 6 个月期权隐含分布、下跌偏斜、保护成本和交易商 gamma 数据。",
        "OIS / fed-funds futures path through the 126-observation horizon.": "缺未来半年利率市场对 Fed 路径的定价，例如 OIS 和 fed-funds futures。",
        "AI revenue, cloud revenue, semis EPS revision, and company-specific capex tags where SEC primary tags are unavailable.": "缺 AI 收入、云收入、半导体盈利预期修正，以及公司层面的 AI 资本开支标签。",
        "Official Warsh T0, if any; current official ledger leaves T0 unresolved.": "缺 Warsh 官方上任日；当前官方状态台账仍未确认 T0。",
        "True SPX 6M option surface, dealer-gamma, CTA/HF positioning, and exact put-cost ledger.": "缺真实 SPX 6 个月期权曲面、交易商 gamma、CTA/HF 仓位和精确保护成本台账。",
    }
    return mapping.get(str(value), str(value))


def translate_trigger(value: Any) -> str:
    mapping = {
        "official Warsh T0/P0 resolves": "Warsh 官方上任日 T0 和起点价格 P0 确认",
        "factor-card reviewer rejects or materially revises any factor posterior": "reviewer 拒绝或大幅修改任一因子判断",
        "credit/funding gatekeeper changes state": "信用或融资压力从“平稳”变成“恶化”",
        "SPX 6M option surface or OIS/futures path becomes available": "拿到 SPX 6 个月期权分布或利率期货路径",
        "AI payback evidence changes F4 score by at least 0.5": "AI 回报证据足以让 F4 分数变化至少 0.5",
    }
    return mapping.get(str(value), str(value))


def translate_event_status(value: Any) -> str:
    mapping = {
        "unresolved_no_official_t0": "官方上任日尚未确认",
        "resolved_official_t0": "官方上任日已确认",
    }
    return mapping.get(str(value), str(value))


def translate_confidence(value: Any) -> str:
    mapping = {
        "high": "高",
        "medium": "中",
        "low": "低",
    }
    return mapping.get(str(value), str(value))


def translate_regime(value: Any) -> str:
    mapping = {
        "balanced": "尚可",
        "fragile": "脆弱",
        "strained": "偏紧",
        "stressed": "压力",
        "unknown": "未知",
    }
    return mapping.get(str(value), str(value))


def translate_early_warning(value: Any) -> str:
    mapping = {
        "RSP/SPY stabilizes; HY OAS remains below 350bp": "多数股票相对标普企稳，同时高收益债利差保持在 3.5% 以下。",
        "DFII10 > 2.25% or DGS2 +50bp in one month": "10 年真实利率高于 2.25%，或 2 年国债利率一个月上升 0.5 个百分点。",
        "DGS10 +50bp with SPX multiple compression": "10 年国债利率上升 0.5 个百分点，同时标普估值被压低。",
        "QQQ/SPY turns down while RSP/SPY stays weak": "纳指相对标普转弱，而多数股票仍然弱。",
        "long yields rise on dovish policy headlines": "政策新闻看似偏宽松，但长期利率反而上升。",
        "HY OAS +75bp in 30d or NFCI above zero": "高收益债利差 30 天内扩大 0.75 个百分点，或 NFCI 升到 0 以上。",
    }
    return mapping.get(str(value), str(value))


def translate_monitor_current(indicator: Any, value: Any) -> str:
    name = str(indicator)
    text = str(value)
    if name == "VIX / VIX curve":
        return f"{text}；VIX-VXV 是近期期权恐慌减远期期权恐慌。"
    if name == "AI capex/OCF":
        return text.replace("3 SEC ratios; SPY Mag7", "SEC 披露计算的 3 个比例；Mag7 在 SPY 中约")
    if name == "Oil / tariffs / geopolitics" and text == "NA local oil/DXY ledger":
        return "本地还没有油价/美元指数台账。"
    if name == "Warsh communications" and text == "T0 dynamic; corpus incomplete":
        return "T0 未确认；Warsh 文本库还不完整。"
    return text


def explain_monitor_threshold(value: Any) -> str:
    text = str(value)
    mapping = {
        "cuts priced while 10Y rises": "市场开始押注降息，但 10 年国债利率仍上升。",
        ">2.25% or +40bp/3m": "高于 2.25%，或三个月上升 0.4 个百分点。",
        ">5% or +75bp/30d": "高于 5%，或 30 天内扩大 0.75 个百分点。",
        "backwardation or VIX >25": "VIX > 25，或近期期权恐慌超过远期期权恐慌",
        "<-8%": "20 个观察期内等权指数相对标普跌超 8%。",
        "capex/OCF rises while cloud revenue slows": "AI 资本开支占现金流比例上升，同时云收入放缓。",
        "oil shock or tariff escalation": "油价冲击或关税升级。",
        "long-end rises on dovish or political headlines": "偏宽松或政治化新闻出现时，长期利率反而上升。",
        "RSP/SPY breaks lower": "等权指数继续明显弱于标普，说明多数股票在掉队",
        "credit/funding stress": "信用或融资市场开始显著紧张",
        "more hawkish than expected": "Warsh 表态比市场预期更鹰派",
    }
    return mapping.get(text, text)


def density_line(ax: plt.Axes, values: np.ndarray, bins: np.ndarray, label: str, color: str, linestyle: str = "-") -> None:
    counts, edges = np.histogram(values, bins=bins, density=True)
    mids = (edges[:-1] + edges[1:]) / 2
    ax.plot(mids, counts, label=label, color=color, linewidth=2.2, linestyle=linestyle)


def apply_axis_style(ax: plt.Axes) -> None:
    ax.grid(True, axis="y", alpha=0.8)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def save_fig(fig: plt.Figure, path: Path) -> None:
    ensure_dir(path.parent)
    fig.savefig(path, dpi=180, bbox_inches="tight")
    plt.close(fig)


def build_distributions(aggregate: Any) -> dict[str, np.ndarray]:
    rolling_rows = aggregate.read_csv_rows(ROLLING_PATH)
    feature_rows = aggregate.read_csv_rows(MARKET_STATE_PATH)
    features = aggregate.feature_map(feature_rows)
    forecast = read_json(FORECAST_PATH)
    score = float(forecast["model"]["risk_score"])

    baseline = np.array(
        [
            value
            for value in (aggregate.parse_float(row.get("DD_entry_6m")) for row in rolling_rows)
            if value is not None
        ],
        dtype=float,
    )
    conditional = np.array(aggregate.conditional_distribution_values(baseline.tolist(), score), dtype=float)
    market = np.array(aggregate.market_implied_values(baseline.tolist(), features, score), dtype=float)
    final = np.array(
        aggregate.weighted_mixture(
            {
                "historical_prior": baseline.tolist(),
                "factor_weighted_conditional": conditional.tolist(),
                "market_implied": market.tolist(),
            }
        ),
        dtype=float,
    )
    return {
        "Historical prior": baseline,
        "Factor conditional": conditional,
        "Market implied proxy": market,
        "Final mixture": final,
    }


def plot_drawdown_distribution(fig_dir: Path, distributions: dict[str, np.ndarray], forecast: dict[str, Any]) -> Path:
    fig, ax = plt.subplots(figsize=(9.0, 5.1))
    all_values = np.concatenate(list(distributions.values()))
    bins = np.linspace(min(-36, float(all_values.min()) - 1), 1, 80)
    colors = [PALETTE["gray"], PALETTE["gold"], PALETTE["teal"], PALETTE["red"]]
    styles = ["--", "-.", ":", "-"]
    for (label, values), color, style in zip(distributions.items(), colors, styles):
        density_line(ax, values, bins, label, color, style)
    q = forecast["forecast_distribution"]["DD_entry_6m_quantiles"]
    ax.axvline(q["q50"], color=PALETTE["red"], linewidth=1.4, alpha=0.85)
    ax.axvline(q["q10"], color=PALETTE["red"], linewidth=1.1, alpha=0.65, linestyle="--")
    ax.axvline(q["q90"], color=PALETTE["red"], linewidth=1.1, alpha=0.65, linestyle="--")
    ax.text(q["q50"] - 0.2, ax.get_ylim()[1] * 0.88, "median", ha="right", color=PALETTE["red"])
    ax.set_title("DD_entry_6m distribution: historical prior vs final mixture")
    ax.set_xlabel("126-observation entry drawdown from P0 (%)")
    ax.set_ylabel("Density")
    ax.legend(frameon=False, ncol=2)
    apply_axis_style(ax)
    path = fig_dir / "drawdown_distribution.png"
    save_fig(fig, path)
    return path


def plot_threshold_probabilities(fig_dir: Path, forecast: dict[str, Any]) -> Path:
    thresholds = ["P_le_neg5", "P_le_neg10", "P_le_neg15", "P_le_neg20", "P_le_neg30"]
    x_labels = ["<= -5", "<= -10", "<= -15", "<= -20", "<= -30"]
    fig, ax = plt.subplots(figsize=(8.7, 4.8))
    components = forecast["component_distributions"]
    series = {
        "Historical prior": components["historical_prior"]["threshold_probabilities_DD_entry"],
        "Factor conditional": components["factor_weighted_conditional"]["threshold_probabilities_DD_entry"],
        "Market implied proxy": components["market_implied"]["threshold_probabilities_DD_entry"],
        "Final mixture": forecast["forecast_distribution"]["threshold_probabilities_DD_entry"],
    }
    colors = [PALETTE["gray"], PALETTE["gold"], PALETTE["teal"], PALETTE["red"]]
    for (label, values), color in zip(series.items(), colors):
        y = [100 * float(values[key]) for key in thresholds]
        ax.plot(x_labels, y, marker="o", linewidth=2.1, label=label, color=color)
    ax.set_title("Probability of crossing drawdown thresholds")
    ax.set_xlabel("DD_entry_6m threshold (%)")
    ax.set_ylabel("Probability (%)")
    ax.legend(frameon=False)
    apply_axis_style(ax)
    path = fig_dir / "threshold_probabilities.png"
    save_fig(fig, path)
    return path


def plot_factor_contributions(fig_dir: Path, forecast: dict[str, Any]) -> Path:
    rows = pd.DataFrame(forecast["factor_scorecard"]).copy()
    rows = rows.sort_values("weighted_contribution")
    fig, ax = plt.subplots(figsize=(9.0, 5.4))
    colors = [PALETTE["green"] if value < 0 else PALETTE["red"] if value > 0 else PALETTE["gray"] for value in rows["weighted_contribution"]]
    ax.barh(rows["factor"], rows["weighted_contribution"], color=colors, alpha=0.86)
    ax.axvline(0, color="#222222", linewidth=1)
    ax.set_title("Factor contributions to current risk score")
    ax.set_xlabel("Weighted contribution to risk score")
    ax.set_ylabel("")
    for y_pos, value in enumerate(rows["weighted_contribution"]):
        x_pos = value + (0.006 if value >= 0 else -0.006)
        ha = "left" if value >= 0 else "right"
        ax.text(x_pos, y_pos, f"{value:.3f}", va="center", ha=ha, fontsize=8.5)
    apply_axis_style(ax)
    path = fig_dir / "factor_contributions.png"
    save_fig(fig, path)
    return path


def plot_factor_radar(fig_dir: Path, forecast: dict[str, Any]) -> Path:
    rows = pd.DataFrame(forecast["factor_scorecard"]).copy()
    rows["label"] = rows["factor_id"].map(FACTOR_SHORT_LABELS).fillna(rows["factor"])
    rows["score"] = rows["score"].astype(float)
    rows["risk_intensity"] = rows["score"].clip(lower=0.0) / 2.0
    rows["weighted_risk"] = rows["weighted_contribution"].astype(float)

    angles = np.linspace(0, 2 * np.pi, len(rows), endpoint=False)
    closed_angles = np.concatenate([angles, [angles[0]]])
    closed_intensity = np.concatenate([rows["risk_intensity"].to_numpy(), [rows["risk_intensity"].iloc[0]]])

    fig = plt.figure(figsize=(8.8, 8.8))
    ax = fig.add_subplot(111, projection="polar")
    ax.set_theta_offset(np.pi / 2)
    ax.set_theta_direction(-1)
    ax.plot(closed_angles, closed_intensity, color=PALETTE["red"], linewidth=2.4, label="Bearish pressure")
    ax.fill(closed_angles, closed_intensity, color=PALETTE["red"], alpha=0.18)

    positive = rows["score"] > 0
    negative = rows["score"] < 0
    neutral_mask = rows["score"] == 0
    ax.scatter(angles[positive], rows.loc[positive, "risk_intensity"], s=70, color=PALETTE["red"], zorder=3)
    ax.scatter(angles[negative], np.full(negative.sum(), 0.03), s=80, color=PALETTE["green"], marker="v", zorder=3, label="Offset / crash brake")
    if neutral_mask.any():
        ax.scatter(angles[neutral_mask], rows.loc[neutral_mask, "risk_intensity"], s=70, color=PALETTE["gray"], zorder=3)

    ax.set_xticks(angles)
    ax.set_xticklabels(rows["label"], fontsize=9)
    ax.tick_params(axis="x", pad=16)
    ax.set_ylim(0, 1)
    ax.set_yticks([0, 0.25, 0.5, 0.75, 1.0])
    ax.set_yticklabels(["0", "+0.5", "+1", "+1.5", "+2"], fontsize=8, color=PALETTE["gray"])
    ax.grid(color="#D8DEE8", linewidth=0.9)
    ax.spines["polar"].set_color("#AAB3C2")
    ax.set_title("Bearish-pressure radar; F6 is an offset, not a trigger", pad=28, fontsize=14)

    for angle, row in zip(angles, rows.itertuples(index=False)):
        risk_intensity = float(row.risk_intensity)
        if risk_intensity >= 0.9:
            radius = 0.88
        elif risk_intensity <= 0.05:
            radius = 0.18
        else:
            radius = min(risk_intensity + 0.12, 0.92)
        ax.text(
            angle,
            radius,
            f"{float(row.score):+.1f}",
            ha="center",
            va="center",
            fontsize=8.5,
            color=PALETTE["red"] if row.score > 0 else PALETTE["green"] if row.score < 0 else PALETTE["gray"],
            fontweight="bold",
        )

    ax.legend(loc="lower center", bbox_to_anchor=(0.5, -0.13), frameon=False, ncol=2)
    path = fig_dir / "factor_radar.png"
    save_fig(fig, path)
    return path


def plot_scenarios(fig_dir: Path, forecast: dict[str, Any]) -> Path:
    rows = pd.DataFrame(forecast["scenario_table"]).sort_values("expected_DD_entry_6m", ascending=False)
    x = np.arange(len(rows))
    fig, ax = plt.subplots(figsize=(10.8, 5.6))
    ax.plot(x, rows["expected_DD_entry_6m"], marker="o", linewidth=2.3, color=PALETTE["navy"], label="SPX DD_entry_6m")
    ax.plot(x, rows["expected_MDD_path_6m"], marker="s", linewidth=2.0, color=PALETTE["red"], label="SPX MDD_path_6m")
    ax.plot(x, rows["NDX_DD_6m"], marker="^", linewidth=2.0, color=PALETTE["purple"], label="NDX DD_6m")
    typical = float(forecast["model_decision"]["headline_drawdown_DD_entry_6m"])
    expected = float(forecast["model_decision"]["expected_drawdown_DD_entry_6m"])
    ax.axhline(typical, color=PALETTE["gold"], linewidth=1.6, linestyle="--", label=f"Typical case {typical:.1f}%")
    ax.axhline(expected, color=PALETTE["gray"], linewidth=1.4, linestyle=":", label=f"Tail-sensitive mean {expected:.1f}%")
    ax.set_title("Stress path map: drawdown depth, not scenario probabilities")
    ax.set_ylabel("Expected drawdown (%)")
    ax.set_xticks(x)
    ax.set_xticklabels([textwrap.fill(label, 16) for label in rows["scenario"]], rotation=0)
    ax.legend(frameon=False, ncol=3)
    apply_axis_style(ax)
    path = fig_dir / "scenario_expected_drawdowns.png"
    save_fig(fig, path)
    return path


def plot_credit_offset(fig_dir: Path, forecast: dict[str, Any]) -> Path:
    rows = pd.DataFrame(forecast["factor_scorecard"]).copy()
    f6 = rows[rows["factor_id"].eq("F6_credit_financial_stability")].iloc[0]
    monitor = {str(row["indicator"]): str(row["current_value"]) for row in forecast["monitoring_dashboard"]}
    raw_indicators = f6.get("raw_indicators")
    if isinstance(raw_indicators, str):
        try:
            raw_indicators = json.loads(raw_indicators)
        except json.JSONDecodeError:
            raw_indicators = []
    indicator_values: dict[str, float] = {}
    if isinstance(raw_indicators, list):
        for item in raw_indicators:
            if isinstance(item, dict) and item.get("id") and item.get("latest_value") is not None:
                try:
                    indicator_values[str(item["id"])] = float(item["latest_value"])
                except (TypeError, ValueError):
                    continue

    def number_from_text(text: str) -> float:
        match = re.search(r"-?\d+(?:\.\d+)?", text)
        return float(match.group(0)) if match else 0.0

    data = pd.DataFrame(
        [
            {"name": "HY OAS", "value": indicator_values.get("BAMLH0A0HYM2_level", number_from_text(monitor.get("HY OAS", ""))), "threshold": 5.00, "unit": "%"},
            {"name": "IG OAS", "value": indicator_values.get("BAMLC0A0CM_level", 0.0), "threshold": 1.50, "unit": "%"},
            {"name": "NFCI", "value": indicator_values.get("NFCI_level", 0.0), "threshold": 0.00, "unit": ""},
            {"name": "F6 score", "value": float(f6["score"]), "threshold": 0.00, "unit": ""},
        ]
    )
    x = np.arange(len(data))
    fig, ax = plt.subplots(figsize=(8.8, 4.8))
    colors = [PALETTE["green"], PALETTE["green"], PALETTE["green"], PALETTE["green"]]
    ax.bar(x, data["value"], color=colors, alpha=0.86)
    ax.scatter(x, data["threshold"], color=PALETTE["red"], s=55, zorder=3, label="Bearish trigger")
    ax.axhline(0, color="#222222", linewidth=0.9)
    for idx, row in enumerate(data.itertuples(index=False)):
        offset = 0.12 if row.value >= 0 else -0.18
        ax.text(idx, row.value + offset, f"{row.value:.2f}{row.unit}", ha="center", va="center", fontsize=9, fontweight="bold")
    ax.set_xticks(x)
    ax.set_xticklabels(data["name"])
    ax.set_title("F6 credit is an offset: no active credit/funding trigger")
    ax.set_ylabel("Latest value / score")
    ax.legend(frameon=False)
    apply_axis_style(ax)
    path = fig_dir / "credit_offset_f6.png"
    save_fig(fig, path)
    return path


def normalize_to_100(series: pd.Series) -> pd.Series:
    series = series.dropna()
    if series.empty:
        return series
    return 100 * series / series.iloc[0]


def plot_market_breadth_lines(fig_dir: Path) -> Path:
    wind = pd.read_csv(WIND_SERIES_PATH, parse_dates=["date"])
    wind = wind[wind["field"].str.upper().eq("CLOSE")].copy()
    start_date = wind["date"].max() - pd.Timedelta(days=365)
    wind = wind[wind["date"].ge(start_date)]
    pivot = wind.pivot_table(index="date", columns="code", values="value", aggfunc="last").sort_index()
    lines: dict[str, pd.Series] = {}
    if "SPX.GI" in pivot:
        lines["S&P 500"] = normalize_to_100(pivot["SPX.GI"])
    if {"QQQ.O", "SPY.P"}.issubset(pivot.columns):
        lines["QQQ/SPY"] = normalize_to_100(pivot["QQQ.O"] / pivot["SPY.P"])
    if {"RSP.P", "SPY.P"}.issubset(pivot.columns):
        lines["RSP/SPY"] = normalize_to_100(pivot["RSP.P"] / pivot["SPY.P"])
    if {"XLK.P", "SPY.P"}.issubset(pivot.columns):
        lines["XLK/SPY"] = normalize_to_100(pivot["XLK.P"] / pivot["SPY.P"])

    fig, ax = plt.subplots(figsize=(10.2, 5.3))
    colors = [PALETTE["navy"], PALETTE["purple"], PALETTE["green"], PALETTE["gold"]]
    for (label, values), color in zip(lines.items(), colors):
        ax.plot(values.index, values.values, linewidth=2.0, label=label, color=color)
    ax.axhline(100, color="#333333", linewidth=0.8, alpha=0.5)
    ax.set_title("One-year market path and leadership/breadth proxies")
    ax.set_xlabel("")
    ax.set_ylabel("Indexed to 100 at first available date")
    ax.legend(frameon=False, ncol=4)
    apply_axis_style(ax)
    fig.autofmt_xdate()
    path = fig_dir / "market_breadth_lines.png"
    save_fig(fig, path)
    return path


def plot_rates_credit_vol(fig_dir: Path) -> Path:
    fred = pd.read_csv(FRED_SERIES_PATH, parse_dates=["date"])
    fred["value"] = pd.to_numeric(fred["value"], errors="coerce")
    start_date = fred["date"].max() - pd.Timedelta(days=365)
    fred = fred[fred["date"].ge(start_date)]
    pivot = fred.pivot_table(index="date", columns="series_id", values="value", aggfunc="last").sort_index()

    fig, axes = plt.subplots(2, 2, figsize=(10.4, 6.6), sharex=False)
    panels = [
        (axes[0, 0], ["DGS10", "DFII10"], "Rates pressure", "Percent"),
        (axes[0, 1], ["BAMLH0A0HYM2", "BAMLC0A0CM"], "Credit spreads", "Percent"),
        (axes[1, 0], ["VIXCLS", "VXVCLS"], "Volatility curve proxies", "Index"),
        (axes[1, 1], ["SP500"], "S&P 500 level", "Index"),
    ]
    color_cycle = [PALETTE["navy"], PALETTE["red"], PALETTE["teal"]]
    for ax, columns, title, ylabel in panels:
        for column, color in zip(columns, color_cycle):
            if column in pivot:
                ax.plot(pivot.index, pivot[column], linewidth=1.9, label=column, color=color)
        ax.set_title(title)
        ax.set_ylabel(ylabel)
        ax.legend(frameon=False, loc="best")
        apply_axis_style(ax)
    for ax in axes.ravel():
        ax.tick_params(axis="x", labelrotation=25)
    fig.suptitle("Rates, credit and volatility monitoring inputs", y=1.02, fontsize=14)
    path = fig_dir / "rates_credit_vol_lines.png"
    save_fig(fig, path)
    return path


def plot_chair_transition_extended(fig_dir: Path) -> Path:
    rows = pd.read_csv(CHAIR_TRANSITIONS_EXTENDED_PATH)
    rows["DD_entry_6m"] = pd.to_numeric(rows["DD_entry_6m"], errors="coerce")
    rows = rows.dropna(subset=["DD_entry_6m"]).copy()
    rows["chair_short"] = rows["chair"].str.replace(r"\s*\(conditional\)", "", regex=True)
    rows = rows.sort_values("T0")
    fig, ax = plt.subplots(figsize=(9.6, 5.2))
    colors = [PALETTE["red"] if value <= -15 else PALETTE["gold"] if value <= -8 else PALETTE["teal"] for value in rows["DD_entry_6m"]]
    x = np.arange(len(rows))
    ax.bar(x, rows["DD_entry_6m"], color=colors, alpha=0.88)
    ax.axhline(0, color="#222222", linewidth=1)
    ax.set_title("Fed Chair transition windows in alternate extended SPX layer")
    ax.set_ylabel("DD_entry_6m from official chair start (%)")
    ax.set_xlabel("Alternate calibration only; FRED remains resolution source")
    ax.set_xticks(x)
    ax.set_xticklabels([textwrap.fill(label, 12) for label in rows["chair_short"]], rotation=35, ha="right")
    apply_axis_style(ax)
    path = fig_dir / "chair_transition_extended.png"
    save_fig(fig, path)
    return path


def latest_market_values(calibration: dict[str, Any]) -> dict[str, Any]:
    snapshot = calibration.get("current_market_snapshot", {})
    wind_indicators = calibration.get("wind_derived_indicators", {})
    spy_holdings = calibration.get("spy_holdings", {})
    valuation = calibration.get("valuation_snapshot", {})
    return {
        "sp500": snapshot.get("SP500", {}),
        "vix": snapshot.get("VIXCLS", {}),
        "dgs10": snapshot.get("DGS10", {}),
        "dfii10": snapshot.get("DFII10", {}),
        "hy_oas": snapshot.get("BAMLH0A0HYM2", {}),
        "forward_pe": valuation.get("forward_12m_pe"),
        "forward_pe_5y": valuation.get("forward_12m_pe_5y_avg"),
        "forward_pe_10y": valuation.get("forward_12m_pe_10y_avg"),
        "eps_growth": valuation.get("cy2026_eps_growth_pct"),
        "rsp_spy_20d": wind_indicators.get("equal_weight_vs_cap_weight_proxy", {}).get("change_20_obs_pct"),
        "qqq_spy_20d": wind_indicators.get("growth_vs_sp500_proxy", {}).get("change_20_obs_pct"),
        "xlk_spy_20d": wind_indicators.get("technology_sector_vs_sp500_proxy", {}).get("change_20_obs_pct"),
        "mag7_weight": spy_holdings.get("mag7_weight_pct"),
        "top10_weight": spy_holdings.get("top_10_weight_pct"),
    }


def markdown_table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    header = rows[0]
    body = rows[1:]
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in body)
    return "\n".join(lines)


def read_capital_flow_ledgers(as_of: str = DEFAULT_AS_OF) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    ledger_dir = CAPITAL_FLOW_LEDGER_ROOT / as_of
    if not ledger_dir.exists():
        return [], {}
    ledgers: list[dict[str, Any]] = []
    for path in sorted(ledger_dir.glob("capital_flow_*.json")):
        try:
            ledgers.append(read_json(path))
        except json.JSONDecodeError:
            continue
    manifest_path = ledger_dir / "manifest.json"
    manifest = read_json(manifest_path) if manifest_path.exists() else {}
    return ledgers, manifest


def status_counts(ledger: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for source in ledger.get("source_ledger") or []:
        status = str(source.get("access_status") or "unknown")
        counts[status] = counts.get(status, 0) + 1
    return counts


def source_quality_label(ledger: dict[str, Any]) -> str:
    counts = status_counts(ledger)
    accessed = sum(count for status, count in counts.items() if "accessed" in status)
    total = len(ledger.get("source_ledger") or [])
    blocked = sum(count for status, count in counts.items() if "blocked" in status)
    search_only = sum(count for status, count in counts.items() if "search" in status or "identified_not_opened" in status)
    return f"{accessed}/{total} direct; {search_only} lead-only; {blocked} blocked"


def short_claim(text: Any, limit: int = 170) -> str:
    if isinstance(text, dict):
        preferred_keys = ["bottom_line", "summary", "balanced_read", "flow_direction"]
        parts = [str(text[key]) for key in preferred_keys if text.get(key)]
        if not parts:
            parts = [f"{key}: {value}" for key, value in text.items() if value not in (None, "")]
        text = "; ".join(parts)
    elif isinstance(text, list):
        text = "; ".join(str(item) for item in text if item not in (None, ""))
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return textwrap.shorten(value, width=limit, placeholder="...")


def first_source_claim(ledger: dict[str, Any], source_name: str) -> str:
    for source in ledger.get("source_ledger") or []:
        if source_name.lower() in str(source.get("source_name", "")).lower():
            return short_claim(source.get("value_or_claim"), 420)
    return ""


def canonical_capital_flow_module(module: Any) -> str:
    text = str(module or "")
    for suffix in ["_2026_05_15", "_v1", "_v2"]:
        if text.endswith(suffix):
            text = text[: -len(suffix)]
    return text


def ledger_by_module(ledgers: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    mapped: dict[str, dict[str, Any]] = {}
    for ledger in ledgers:
        module = str(ledger.get("module") or "")
        if module:
            mapped[module] = ledger
            mapped[canonical_capital_flow_module(module)] = ledger
        source_module = str(ledger.get("source_module") or "")
        if source_module:
            mapped[source_module] = ledger
            mapped[canonical_capital_flow_module(source_module)] = ledger
    return mapped


def build_report_text(
    output_dir: Path,
    figures: dict[str, Path],
    forecast: dict[str, Any],
    calibration: dict[str, Any],
    distributions: dict[str, np.ndarray],
    card_manifest: dict[str, Any],
    capital_flow_ledgers: list[dict[str, Any]],
    capital_flow_manifest: dict[str, Any],
) -> str:
    q = forecast["forecast_distribution"]["DD_entry_6m_quantiles"]
    mdd_q = forecast["forecast_distribution"]["MDD_path_6m_quantiles"]
    probs = forecast["forecast_distribution"]["threshold_probabilities_DD_entry"]
    market = latest_market_values(calibration)
    warsh_status = calibration.get("warsh_official_status", {})
    model = forecast["model"]
    decision = forecast.get("model_decision") if isinstance(forecast.get("model_decision"), dict) else {}
    guidance = forecast.get("aggregation_guidance") if isinstance(forecast.get("aggregation_guidance"), dict) else {}
    factor_agent = forecast.get("factor_agent_model") if isinstance(forecast.get("factor_agent_model"), dict) else {}
    capital_flow = forecast.get("capital_flow_framework", {})
    fig = {key: path.relative_to(output_dir).as_posix() for key, path in figures.items()}

    typical_label = str(decision.get("headline_drawdown_label") or signed_pct(float(q["q50"])))
    expected_label = str(decision.get("expected_drawdown_label") or signed_pct(float(forecast["forecast_distribution"]["mean_DD_entry_6m"])))
    stress_label = str(decision.get("stress_drawdown_q25_label") or signed_pct(float(q["q25"])))
    tail_label = str(decision.get("tail_drawdown_q10_label") or signed_pct(float(q["q10"])))

    component_rows = []
    component_names = {
        "historical_prior": "历史基准",
        "factor_weighted_conditional": "因子调整后",
        "market_implied": "市场价格代理",
    }
    for name, component in forecast["component_distributions"].items():
        component_q = component["DD_entry_6m_quantiles"]
        component_p = component["threshold_probabilities_DD_entry"]
        component_rows.append([
            component_names.get(name, name),
            pct(float(component["weight"]), 0),
            signed_pct(float(component_q["q50"])),
            signed_pct(float(component_q["q10"])),
            pct(float(component_p["P_le_neg10"])),
            pct(float(component_p["P_le_neg20"])),
        ])

    simple_factor_names = {
        "F1_rates_liquidity": "利率和流动性",
        "F2_macro_growth_inflation": "经济增长和通胀",
        "F3_equity_valuation_market_structure": "估值和市场结构",
        "F4_ai_bubble_productivity": "AI 集中度和回报兑现",
        "F5_warsh_policy_reaction": "Warsh 政策反应",
        "F6_credit_financial_stability": "信用和金融稳定",
        "F7_positioning_options_technicals": "仓位和期权",
        "F8_fiscal_geo_structural_regime": "财政、地缘和美元体系",
    }
    simple_factor_explain = {
        "F1_rates_liquidity": "借钱成本偏高，股票估值更容易被压低。",
        "F2_macro_growth_inflation": "经济和盈利还没有坏，但通胀压力没有完全解除。",
        "F3_equity_valuation_market_structure": "股票不便宜，而且上涨集中在少数大公司。",
        "F4_ai_bubble_productivity": "AI 仍有收入支撑，但资金太集中，一旦回报被质疑会放大回撤。",
        "F5_warsh_policy_reaction": "Warsh 是否改变市场对 Fed 救市和抗通胀优先级的理解。",
        "F6_credit_financial_stability": "信用市场还平稳，所以目前不像金融危机式下跌。",
        "F7_positioning_options_technicals": "市场保护还不紧张，但宽度变窄，拥挤交易有风险。",
        "F8_fiscal_geo_structural_regime": "财政、油价、美元和地缘风险目前更像背景风险。",
    }
    factor_rows = []
    for row in forecast["factor_scorecard"]:
        factor_id = str(row["factor_id"])
        factor_rows.append([
            simple_factor_names.get(factor_id, str(row["factor"])),
            f"{float(row['score']):+.1f}",
            translate_confidence(row["confidence"]),
            simple_factor_explain.get(factor_id, str(row["latest_signal"])),
        ])

    axis_names = {"flow_quantity": "流量：钱够不够", "flow_direction": "流向：钱往哪去", "flow_velocity": "流速：重定价快不快"}
    axis_explain = {
        "flow_quantity": "看市场有没有足够资金和信用来吸收冲击。",
        "flow_direction": "看资金是扩散到多数股票，还是只堆在 AI/大科技。",
        "flow_velocity": "看坏消息会慢慢消化，还是通过利率、期权、仓位快速放大。",
    }
    axis_rows = []
    for axis in capital_flow.get("axes", []) if isinstance(capital_flow, dict) else []:
        if not isinstance(axis, dict):
            continue
        axis_id = str(axis.get("axis"))
        axis_rows.append([
            axis_names.get(axis_id, axis_id),
            f"{float(axis.get('score', 0)):+.2f}",
            translate_regime(axis.get("regime", "")),
            axis_explain.get(axis_id, str(axis.get("interpretation", ""))),
        ])

    assumption_rows = []
    for item in forecast.get("model_assumption_audit", []):
        if not isinstance(item, dict):
            continue
        assumption_rows.append([
            translate_assumption_item(item.get("item", "")),
            translate_judgment_level(item.get("judgment_level", "")),
            translate_assumption_reason(item.get("why_it_is_judgmental", "")),
            translate_assumption_upgrade(item.get("upgrade_path", "")),
        ])

    local_rows = [
        ["当前标普位置", f"FRED SP500 = {format_float(market['sp500'].get('value'), 2)}", "只是当前快照，不是最终 P0。"],
        ["长期利率", f"10Y Treasury {format_float(market['dgs10'].get('value'), 2, '%')}；10Y real yield {format_float(market['dfii10'].get('value'), 2, '%')}", "利率越高，高估值股票越难撑。"],
        ["市场恐慌程度", f"VIX {format_float(market['vix'].get('value'), 2)}", "现在不是恐慌状态。"],
        ["信用压力", f"HY OAS {format_float(market['hy_oas'].get('value'), 2, '%')}；NFCI {format_float(calibration['current_market_snapshot'].get('NFCI', {}).get('value'), 3)}", "信用市场还平稳，所以不该轻易写成崩盘。"],
        ["市场宽度", f"RSP/SPY {format_float(market['rsp_spy_20d'], 1, '%')}；QQQ/SPY +{format_float(market['qqq_spy_20d'], 1, '%')}", "少数大科技强，多数股票弱。"],
        ["集中度", f"SPY top-10 {format_float(market['top10_weight'], 1, '%')}；Mag7 {format_float(market['mag7_weight'], 1, '%')}", "指数越来越依赖少数公司。"],
    ]

    scenario_names = {
        "Soft landing + AI productivity": "软着陆 + AI 继续兑现",
        "Sticky inflation / higher for longer": "通胀偏粘，利率更久偏高",
        "Bond-market tightening / fiscal dominance": "债券市场收紧 / 财政压力",
        "AI bubble deflation": "AI 交易降温",
        "Fed credibility / independence shock": "Fed 可信度 / 独立性冲击",
        "Growth shock / credit event": "增长和信用一起转坏",
    }
    scenario_rows = []
    for row in forecast["scenario_table"]:
        scenario_rows.append([
            scenario_names.get(row["scenario"], row["scenario"]),
            pct(float(row["probability"])),
            signed_pct(float(row["expected_DD_entry_6m"])),
            translate_early_warning(row["early_warning_indicator"]),
        ])

    monitoring_rows = []
    monitor_translate = {
        "Fed funds target / effective rate": "政策利率",
        "10Y real yield": "10年真实利率",
        "HY OAS": "高收益债利差",
        "VIX / VIX curve": "市场恐慌和期权曲线",
        "RSP/SPY breadth": "市场宽度",
        "AI capex/OCF": "AI 投入强度",
        "Oil / tariffs / geopolitics": "油价、关税、地缘",
        "Warsh communications": "Warsh 公开表态",
    }
    for row in forecast["monitoring_dashboard"]:
        monitoring_rows.append([
            monitor_translate.get(row["indicator"], row["indicator"]),
            translate_monitor_current(row["indicator"], row["current_value"]),
            explain_monitor_threshold(row["bearish_threshold"]),
        ])

    missing_text = "\n".join(f"- {translate_missing_data(item)}" for item in forecast.get("missing_data", []))
    rerun_text = "\n".join(f"- {translate_trigger(item)}" for item in decision.get("rerun_triggers", []))

    source_ledgers_note = ""
    if capital_flow_ledgers:
        source_ledgers_note = f"本次还有 {len(capital_flow_ledgers)} 组 source-scout ledger，用来补充政策路径、国债需求、AI 回报、全球冲击、期权仓位等证据。它们只辅助解释，不直接改最终概率。"

    return f"""# Warsh 条件上任后的 S&P 500 回撤模型报告

As of: {forecast['as_of']}  
性质：这是 forecast-agent 建模报告，不是投资建议。Warsh 的正式上任日还没有由 Federal Reserve 或 White House 官方来源确认，所以所有结论都是条件判断。

## 1. 先说人话

模型现在说的不是“标普一定跌 7.9%”。更准确的读法是：

- **典型情况**：回撤大约 **{typical_label}**。这是分布的中位数，也就是最适合当作“普通读法”的数字。
- **风险预算上的平均情况**：回撤 **{expected_label}**。这个数字被少数较深下跌情景拉大，所以不该单独当作最可能结果。
- **压力情况**：较差四分之一情景约 **{stress_label}**，较差十分之一情景约 **{tail_label}**。
- **超过 -10% 的概率**：{pct(float(probs['P_le_neg10']))}。
- **超过 -20% 的概率**：{pct(float(probs['P_le_neg20']))}。

所以，`-7.9%` 合理吗？作为**均值回撤**可以解释；作为一个单点预测不够合理。报告以后应该优先展示“典型回撤 {typical_label} + 均值回撤 {expected_label} + 深跌概率”，而不是只写一个数字。

## 2. 这套模型到底在回答什么

问题只有一个：如果 Warsh 正式成为 Fed Chair，从他正式上任后的第一个完整交易日开始，未来约半年内 S&P 500 最低会比起点低多少？

| 事项 | 口径 |
| --- | --- |
| 起点 T0 | Warsh 官方宣誓或第一天正式任 Fed Chair |
| 起点价格 P0 | T0 当天或之后第一个完整美国交易日的 FRED `SP500` 收盘价 |
| 窗口 | 从 P0 开始的 126 个 FRED `SP500` 观察值，大约半年 |
| 主指标 | `DD_entry_6m`，也就是窗口内最低点相对 P0 的跌幅 |
| 当前状态 | {translate_event_status(warsh_status.get('status', 'unresolved'))} |

不能把 Senate confirmation、正式上任日、第一次主持 FOMC 混在一起。

## 3. 为什么模型偏谨慎

核心不是“Warsh 一个人让股市下跌”，而是当前市场结构对 Fed 反应函数很敏感：

1. 股票估值不低。
2. 上涨越来越集中在 AI 和少数大科技公司。
3. 长期利率和真实利率仍有压力。
4. 信用市场还没坏，所以目前不该叫崩盘。
5. 如果 Warsh 让市场觉得 Fed 不会很快救市，或者更容忍长期利率上行，高估值股票会先承压。

一句话：**现在的主风险是估值和集中度带来的回撤，不是信用危机。**

## 4. 模型怎么合成

```text
最终回撤分布 = 25% 历史基准 + 55% 因子调整 + 20% 市场价格代理
```

| 模块 | 含义 |
| --- | --- |
| 历史基准 | 过去类似 126 个交易观察窗口里，标普通常会怎么回撤。 |
| 因子调整 | 让 8 个因子 agent 判断当前环境比历史基准更危险还是更安全。 |
| 市场价格代理 | 用市场恐慌指数 VIX 等价格粗略表示市场当前定价的风险。这个模块还很粗。 |

{markdown_table([["模块", "权重", "典型回撤", "较差十分之一", "跌超 -10%", "跌超 -20%"]] + component_rows)}

![回撤分布](figures/drawdown_distribution.png)

## 5. 哪些是数据，哪些是判断

这部分最重要。模型不是纯数据，也不是纯拍脑袋。

{markdown_table([["环节", "拍脑袋程度", "为什么", "怎么升级"]] + assumption_rows)}

我的判断：现在最“拍脑袋”的不是因子 agent 读证据，而是三处：

1. **25/55/20 的权重** 还没有通过 backtest 学出来。
2. **风险分数怎么映射成回撤分布左移** 目前是规则设定。
3. **情景概率** 是手工设定后再按风险分数调整，只能当叙事压力测试。

因此现在可以叫“有来源边界、可复现的初版模型”，不应该叫“经过回测校准的研究级模型”。

## 6. 因子 agent 给了什么信息

分数越高，代表越增加半年回撤风险；分数越低，代表越缓和风险。

{markdown_table([["因素", "分数", "置信度", "人话解释"]] + factor_rows)}

最重要的三条：

- **估值和市场结构是最大风险**：股票不便宜，涨幅集中在少数大公司。
- **AI 是双刃剑**：有收入和现金流支撑，但资金太集中，一旦市场质疑回报，指数会被拖得很快。
- **信用市场还稳**：这使得“马上崩盘”不是模型的主判断。

![因子贡献](figures/factor_contributions.png)

## 7. 本地数据怎么支持这个结论

{markdown_table([["数据", "当前读数", "含义"]] + local_rows)}

![市场宽度和科技股集中](figures/market_breadth_lines.png)

![利率、信用、波动率](figures/rates_credit_vol_lines.png)

## 8. 资金流框架：钱够不够、往哪去、跑多快

这个框架是为了让报告不变成 8 个因子的流水账。

{markdown_table([["问题", "分数", "状态", "解释"]] + axis_rows)}

现在最清楚的是 **流向问题**：资金更多集中在 AI/大科技，而不是广泛扩散到整个市场。流量还没有恶化到危机，流速也没有进入踩踏状态。

{source_ledgers_note}

## 9. 情景不是最终答案，只是帮助理解路径

{markdown_table([["情景", "模型权重", "该情景下回撤", "提前观察什么"]] + scenario_rows)}

这些情景概率还没有经过严格校准，所以不要把它们当精确概率。更好的读法是：它们告诉我们“什么机制会让回撤变浅或变深”。

![情景回撤](figures/scenario_expected_drawdowns.png)

## 10. 接下来盯什么

{markdown_table([["指标", "当前", "如果恶化到什么程度要重跑"]] + monitoring_rows)}

最关键的重跑触发器：

{rerun_text}

## 11. 目前最大缺口

{missing_text}

其中最影响模型质量的是：

1. 缺真实的 SPX 6 个月期权隐含分布、偏斜、保护成本、交易商 gamma。
2. 缺 OIS / fed-funds futures path，也就是利率市场对未来 Fed 路径的定价。
3. 缺滚动回测，所以 25/55/20 和“风险分数如何改变回撤分布”还没有被校准。
4. 缺明确的 reviewer 审核层，用来判断因子卡是否通过、是否需要返工。

## 12. 结论

当前模型可以支持这句话：**Warsh 条件上任后，S&P 500 半年内的回撤风险高于普通历史基准；典型回撤约 {typical_label}，但尾部风险会把均值拉到 {expected_label}。**

它还不能支持这句话：**S&P 500 最可能精确下跌 {expected_label}。** 这句话太伪精确。

所以报告里的表达应该从“单点预测 = {expected_label}”改成：

```text
典型回撤：{typical_label}
尾部敏感均值：{expected_label}
较差四分之一情景：{stress_label}
较差十分之一情景：{tail_label}
跌超 -10% 概率：{pct(float(probs['P_le_neg10']))}
跌超 -20% 概率：{pct(float(probs['P_le_neg20']))}
```

这才是这个模型现在能诚实表达的东西。
"""

def build_report(args: argparse.Namespace) -> dict[str, str]:
    plt.rcParams.update(PLOT_STYLE)
    output_dir = args.output_dir or ROOT / "reports" / f"woshi_{args.as_of}"
    fig_dir = output_dir / "figures"
    ensure_dir(fig_dir)

    aggregate = load_aggregate_module()
    forecast = read_json(FORECAST_PATH)
    calibration = read_json(CALIBRATION_PATH)
    card_manifest_path = ROOT / forecast["input_artifacts"]["factor_cards_dir"] / "manifest.json"
    card_manifest = read_json(card_manifest_path) if card_manifest_path.exists() else {}
    capital_flow_ledgers, capital_flow_manifest = read_capital_flow_ledgers(args.as_of)
    distributions = build_distributions(aggregate)

    figures = {
        "distribution": plot_drawdown_distribution(fig_dir, distributions, forecast),
        "thresholds": plot_threshold_probabilities(fig_dir, forecast),
        "factors": plot_factor_contributions(fig_dir, forecast),
        "factor_radar": plot_factor_radar(fig_dir, forecast),
        "credit_offset": plot_credit_offset(fig_dir, forecast),
        "scenarios": plot_scenarios(fig_dir, forecast),
        "market_breadth": plot_market_breadth_lines(fig_dir),
        "rates_credit_vol": plot_rates_credit_vol(fig_dir),
        "chair_transition": plot_chair_transition_extended(fig_dir),
    }

    report_text = build_report_text(
        output_dir,
        figures,
        forecast,
        calibration,
        distributions,
        card_manifest,
        capital_flow_ledgers,
        capital_flow_manifest,
    )
    report_path = output_dir / args.report_name
    ensure_dir(report_path.parent)
    report_path.write_text(report_text, encoding="utf-8")

    manifest = {
        "report_path": repo_rel(report_path),
        "figures": {key: repo_rel(value) for key, value in figures.items()},
        "as_of": args.as_of,
        "forecast_path": repo_rel(FORECAST_PATH),
        "calibration_path": repo_rel(CALIBRATION_PATH),
        "factor_cards_dir": forecast["input_artifacts"]["factor_cards_dir"],
        "card_manifest_path": card_manifest_path.relative_to(ROOT).as_posix(),
        "capital_flow_ledger_dir": repo_rel(CAPITAL_FLOW_LEDGER_ROOT / args.as_of),
        "capital_flow_ledger_count": len(capital_flow_ledgers),
        "source_runs": card_manifest.get("source_runs", {}),
    }
    manifest_path = output_dir / "report_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    manifest["manifest_path"] = repo_rel(manifest_path)
    return manifest


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", default=DEFAULT_AS_OF)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--report-name", default="warsh_spx_report.md")
    return parser.parse_args()


def main() -> int:
    manifest = build_report(parse_args())
    print(json.dumps(manifest, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
