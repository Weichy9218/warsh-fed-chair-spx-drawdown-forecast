#!/usr/bin/env python3
"""Build compact factor contexts and galaxy prompts for the Woshi factor-agent model.

Core responsibility: create one bounded context bundle per top-level factor in
the 25/55/20 Warsh SPX drawdown framework. The bundles are factor-posterior
inputs for the aggregation model, not final forecasts or report prose.
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONTEXT_DIR = ROOT / "data" / "generated" / "factor_contexts"
DEFAULT_AGENT_INPUT_DIR = ROOT / "data" / "generated" / "agent_card_inputs"
DEFAULT_PROMPT_PATH = ROOT / "data" / "questions" / "woshi-factor-card-prompts-v2.jsonl"
CAPITAL_FLOW_LEDGER_ROOT = ROOT / "data" / "generated" / "capital_flow_source_ledgers"
CAPITAL_FLOW_SOURCE_SCOUT_PROMPT_PATH = ROOT / "data" / "questions" / "woshi-capital-flow-source-scout-prompts.jsonl"

CONTRACT_KEYS = [
    "schema_version",
    "module",
    "as_of",
    "factor",
    "weight",
    "factor_score",
    "weighted_contribution",
    "confidence",
    "raw_indicators",
    "latest_signal",
    "evidence",
    "trigger_status",
    "what_would_change_this_score",
    "double_counting_guardrail",
    "missing_data",
    "source_ledger_dependencies",
    "source_ledger_refs",
    "capital_flow_axis_impacts",
    "aggregation_notes",
]

FACTOR_POSTERIOR_CONTRACT = {
    "schema_version": "woshi_factor_posterior_contract_v3",
    "agent_output_role": "bounded factor posterior for deterministic aggregation",
    "agent_must_model": [
        "factor score on -2..+2 drawdown-risk scale",
        "confidence based on evidence quality and recency",
        "trigger state: inactive, watch, or active",
        "source-dated evidence with value/source/date/caveat where available",
        "what evidence would move the posterior up or down",
    ],
    "agent_must_not_model": [
        "final SPX drawdown quantiles",
        "threshold probabilities",
        "global model weights",
        "investment recommendation",
        "T0/P0 resolution without official source",
    ],
    "aggregation_interface": "The aggregate script consumes factor_score, confidence, trigger_status, evidence, and missing_data. LLM narrative can guide diagnostics but cannot overwrite final probabilities.",
}

PROCESS_FAILURE_PHRASES = [
    "factor_card_seed not exposed",
    "candidate unavailable",
    "not visible in surviving transcript",
    "not visible in transcript",
    "not visible",
    "surviving transcript",
    "tool budget",
    "budget exhaustion",
    "before budget exhaustion",
    "unable to surface local seed",
    "not surfaced",
]

SOURCE_LEDGER_DEPS_BY_FACTOR = {
    "F1_rates_liquidity": ["capital_flow_policy_path", "capital_flow_treasury_demand"],
    "F2_macro_growth_inflation": ["capital_flow_global_shock", "capital_flow_ai_payback"],
    "F3_equity_valuation_market_structure": ["capital_flow_ai_payback", "capital_flow_options_positioning"],
    "F4_ai_bubble_productivity": ["capital_flow_ai_payback", "capital_flow_options_positioning"],
    "F5_warsh_policy_reaction": ["capital_flow_policy_path"],
    "F6_credit_financial_stability": ["capital_flow_treasury_demand", "capital_flow_global_shock"],
    "F7_positioning_options_technicals": ["capital_flow_policy_path", "capital_flow_options_positioning"],
    "F8_fiscal_geo_structural_regime": ["capital_flow_treasury_demand", "capital_flow_global_shock"],
}

FACTOR_SPECS = [
    {
        "factor": "F1_rates_liquidity",
        "module": "F1_rates_liquidity",
        "title": "F1 Rates & Liquidity",
        "weight": 18,
        "focus": "fed funds, 2Y/10Y/30Y, real yields, curve, Fed balance sheet, reserves, RRP, TGA, dollar, MOVE, and liquidity stress",
        "double_counting_guardrail": "Treat already-priced rates/liquidity here; Warsh-specific policy surprise belongs in F5, structural fiscal regime belongs in F8.",
        "local_sources": ["market_state_features", "current_market_snapshot", "wind_derived_indicators"],
        "web_fillable": ["30Y Treasury yield and MOVE index if not locally present", "OIS/fed-funds futures path through the 126-observation horizon"],
    },
    {
        "factor": "F2_macro_growth_inflation",
        "module": "F2_macro_growth_inflation",
        "title": "F2 Macro Growth & Inflation",
        "weight": 15,
        "focus": "CPI/PCE, payrolls, claims, unemployment, ISM, retail sales, GDP nowcast, wage growth, oil/tariff pass-through, earnings revisions",
        "double_counting_guardrail": "Score real-economy growth/inflation mix here; financial contagion belongs in F6 and structural oil/tariff/geopolitical regime belongs in F8.",
        "local_sources": ["current_market_snapshot", "market_state_features"],
        "web_fillable": ["latest CPI/PCE and labor surprise data", "ISM/retail sales/GDP nowcast if needed", "earnings revision breadth beyond current FactSet snapshot"],
    },
    {
        "factor": "F3_equity_valuation_market_structure",
        "module": "F3_equity_valuation_market_structure",
        "title": "F3 Equity Valuation & Market Structure",
        "weight": 15,
        "focus": "forward P/E, trailing P/E, CAPE, ERP, earnings yield versus real yield, top-10 weight, equal-weight versus cap-weight, breadth, buybacks",
        "double_counting_guardrail": "Score broad equity valuation and market structure here; AI-specific incremental bubble/productivity risk belongs in F4.",
        "local_sources": ["current_market_snapshot", "wind_derived_indicators", "wind_market_snapshot"],
        "web_fillable": ["CAPE / Shiller valuation", "top-10/Mag7 index weights from auditable index source", "market breadth and buyback support"],
    },
    {
        "factor": "F4_ai_bubble_productivity",
        "module": "F4_ai_bubble_productivity",
        "title": "F4 AI Bubble / Productivity",
        "weight": 12,
        "focus": "Mag7/AI concentration, AI basket valuation, hyperscaler capex, AI revenue, semis EPS revisions, data-center financing, power constraints, productivity evidence",
        "double_counting_guardrail": "Only score AI incremental risk or productivity offset here; broad valuation remains F3.",
        "local_sources": ["wind_derived_indicators", "wind_market_snapshot"],
        "web_fillable": ["hyperscaler capex/OCF and cloud revenue table", "AI revenue/productivity evidence", "semiconductor EPS revisions and AI basket valuation"],
    },
    {
        "factor": "F5_warsh_policy_reaction",
        "module": "F5_warsh_policy_reaction",
        "title": "F5 Warsh Policy Reaction Function",
        "weight": 12,
        "focus": "inflation tolerance, market drawdown tolerance, Fed put, QT/balance-sheet stance, independence, communication, Treasury coordination, AI productivity view",
        "double_counting_guardrail": "Do not score already-observed rates here; score Warsh reaction-function and event-shock risk relative to market expectations.",
        "local_sources": ["agent_cards", "brief"],
        "web_fillable": ["Warsh speeches/testimony/op-eds primary corpus", "market reaction around nomination/confirmation/swearing-in/first FOMC when available"],
        "future_event_gaps": ["first chaired FOMC and first press conference event-study rows if they have not happened yet"],
    },
    {
        "factor": "F6_credit_financial_stability",
        "module": "F6_credit_financial_stability",
        "title": "F6 Credit & Financial Stability",
        "weight": 10,
        "focus": "IG/HY spreads, leveraged loans, private credit, regional banks, CRE, lending standards, repo/funding/dollar stress",
        "double_counting_guardrail": "Score financial contagion and credit transmission here; macro growth weakness belongs in F2.",
        "local_sources": ["market_state_features", "current_market_snapshot", "wind_derived_indicators"],
        "web_fillable": ["leveraged loan/private credit stress", "regional bank/CRE stress", "repo/SOFR/basis funding stress"],
    },
    {
        "factor": "F7_positioning_options_technicals",
        "module": "F7_positioning_options_technicals",
        "title": "F7 Positioning / Options / Technicals",
        "weight": 8,
        "focus": "VIX, VIX curve, VVIX, skew, put-call, dealer gamma, CTA/HF exposure, margin debt, ETF flows, breadth divergence, momentum",
        "double_counting_guardrail": "Score positioning and market pricing here; do not treat low VIX as fundamental risk by itself.",
        "local_sources": ["market_state_features", "wind_derived_indicators"],
        "web_fillable": ["SPX 6M IV/skew and put-cost", "dealer gamma / CTA / HF positioning", "put-call and ETF-flow evidence"],
    },
    {
        "factor": "F8_fiscal_geo_structural_regime",
        "module": "F8_fiscal_geo_structural_regime",
        "title": "F8 Fiscal / Geopolitical / U.S. Structural Regime",
        "weight": 10,
        "focus": "deficit/GDP, debt/GDP, interest expense, Treasury issuance, foreign demand, dollar reserve confidence, tariffs, oil, geopolitics, political pressure on Fed, productivity/labor supply",
        "double_counting_guardrail": "Score structural fiscal/geopolitical regime here; already-priced long-rate moves belong in F1.",
        "local_sources": ["current_market_snapshot", "wind_market_snapshot"],
        "web_fillable": ["Treasury auction / issuance stress", "oil and DXY level plus 1M/3M changes", "tariff/geopolitical/funding shock ledger"],
    },
]

CAPITAL_FLOW_FRAMEWORK = {
    "schema_version": "woshi_capital_flow_framework_v1",
    "thesis": (
        "Warsh conditional SPX drawdown is treated as a capital-flow problem, "
        "not a flat macro checklist: how much risk-bearing liquidity exists, "
        "where marginal capital wants to go, and how fast repricing can propagate."
    ),
    "axes": [
        {
            "axis": "flow_quantity",
            "label": "流量",
            "question": "How much marginal risk-bearing capital is available after policy rates, reserves, TGA/RRP, credit capacity, earnings cash flow, and buyback support?",
            "bearish_state": "liquidity/credit/cash-flow capacity is too small to absorb valuation or policy shocks",
        },
        {
            "axis": "flow_direction",
            "label": "流向",
            "question": "Is marginal capital moving into broad U.S. equities, only into AI/mega-cap leaders, into cash/Treasuries/USD, or out of U.S. risk assets?",
            "bearish_state": "capital concentrates in narrow AI leadership or rotates toward cash/Treasuries/USD while equity breadth deteriorates",
        },
        {
            "axis": "flow_velocity",
            "label": "流速",
            "question": "How quickly can rates, options, positioning, policy communication, and global shocks transmit into forced repricing?",
            "bearish_state": "calm spot vol masks crowded positioning, policy uncertainty, or convexity that can turn a correction into a fast drawdown",
        },
    ],
    "synthesis_rule": (
        "Use the eight factor scores as evidence channels, but synthesize the final story by flow_quantity, "
        "flow_direction, and flow_velocity. Credit and funding conditions are gatekeepers, not ordinary parallel factors."
    ),
}

CAPITAL_FLOW_ROLE_BY_FACTOR = {
    "F1_rates_liquidity": {
        "primary_axis": "flow_quantity",
        "secondary_axis": "flow_velocity",
        "role": "Rates and liquidity define the discount-rate pressure and the amount of risk-bearing balance-sheet capacity available to absorb it.",
    },
    "F2_macro_growth_inflation": {
        "primary_axis": "flow_quantity",
        "secondary_axis": "flow_direction",
        "role": "Growth, inflation, and earnings decide whether cash-flow generation can offset higher discount rates or forces capital toward cash and defensives.",
    },
    "F3_equity_valuation_market_structure": {
        "primary_axis": "flow_direction",
        "secondary_axis": "flow_velocity",
        "role": "Valuation and breadth show whether capital is broadening into the market or clustering in fragile index leaders.",
    },
    "F4_ai_bubble_productivity": {
        "primary_axis": "flow_direction",
        "secondary_axis": "flow_quantity",
        "role": "AI is both a capital destination and a cash-flow test: productivity validates the flow, payback doubt turns it into a drawdown amplifier.",
    },
    "F5_warsh_policy_reaction": {
        "primary_axis": "flow_velocity",
        "secondary_axis": "flow_direction",
        "role": "Warsh changes the policy-reaction valve: the same market state can reprice faster if Fed put, QT, or independence expectations move.",
    },
    "F6_credit_financial_stability": {
        "primary_axis": "flow_quantity",
        "secondary_axis": "flow_velocity",
        "role": "Credit is the crash gatekeeper: benign spreads cap the left tail; widening spreads and funding stress open the path to forced selling.",
    },
    "F7_positioning_options_technicals": {
        "primary_axis": "flow_velocity",
        "secondary_axis": "flow_direction",
        "role": "Options, positioning, and technicals determine whether capital relocation is orderly or becomes fast, convex deleveraging.",
    },
    "F8_fiscal_geo_structural_regime": {
        "primary_axis": "flow_direction",
        "secondary_axis": "flow_velocity",
        "role": "Fiscal, dollar, tariffs, oil, and geopolitics decide whether global capital treats U.S. duration and equities as safe collateral or as risk to reduce.",
    },
}

SOURCE_FILES = {
    "brief": "docs/woshi-forecast-brief.md",
    "current_market_snapshot": "data/context/current_market_snapshot.json",
    "market_state_features": "data/normalized/market/market_state_features.csv",
    "wind_market_snapshot": "data/context/wind_market_snapshot.json",
    "wind_derived_indicators": "data/normalized/market/wind_derived_indicators.csv",
    "rolling_drawdowns": "data/normalized/market/sp500_rolling_126_drawdowns.csv",
    "extended_spx_prices": "data/normalized/market/extended_spx_prices.csv",
    "extended_spx_rolling_drawdowns": "data/normalized/market/extended_spx_rolling_126_drawdowns.csv",
    "fed_chair_transitions": "data/normalized/events/fed_chair_transitions.csv",
    "fed_chair_transitions_extended_spx": "data/normalized/events/fed_chair_transitions_extended_spx.csv",
    "warsh_official_status_ledger": "data/normalized/events/warsh_official_status_ledger.csv",
    "sec_ai_capex_ocf": "data/normalized/market/sec_ai_capex_ocf.csv",
    "sec_ai_capex_ocf_diagnostics": "data/normalized/market/sec_ai_capex_ocf_diagnostics.csv",
    "spy_holdings": "data/normalized/market/spy_holdings.csv",
    "spy_concentration_metrics": "data/normalized/market/spy_concentration_metrics.csv",
    "agent_cards": "data/generated/agent_cards/2026-05-15",
    "capital_flow_source_ledgers": "data/generated/capital_flow_source_ledgers/2026-05-15",
    "capital_flow_source_scout_prompts": "data/questions/woshi-capital-flow-source-scout-prompts.jsonl",
}


def read_json(path: Path) -> Any:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def relative(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def capital_flow_ledger_dependency(module: str, as_of: str) -> dict[str, Any]:
    ledger_dir = CAPITAL_FLOW_LEDGER_ROOT / as_of
    canonical_path = ledger_dir / f"{module}.json"
    legacy_matches = sorted(ledger_dir.glob(f"{module}_*.json")) if ledger_dir.exists() else []
    existing_path: Path | None = None
    if canonical_path.exists():
        existing_path = canonical_path
    elif legacy_matches:
        existing_path = legacy_matches[0]

    return {
        "module": module,
        "preferred_path": relative(canonical_path),
        "current_path": relative(existing_path) if existing_path else "",
        "fallback_glob": relative(ledger_dir / f"{module}*.json"),
        "source_prompt_path": relative(CAPITAL_FLOW_SOURCE_SCOUT_PROMPT_PATH),
        "exists": bool(existing_path and existing_path.exists()),
        "use_policy": (
            "Inspect this source ledger before fresh browsing. Use it as evidence context, "
            "not as a factor score. If a new source changes the factor score, cite the source "
            "and add its ledger_id or source_url_or_path in source_ledger_refs."
        ),
    }


def parse_float(value: Any) -> float | None:
    if value in (None, "", "NA", ".", "nan"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def compact_snapshot(snapshot: dict[str, Any], keys: Iterable[str]) -> dict[str, Any]:
    return {key: snapshot[key] for key in keys if key in snapshot}


def select_rows(rows: list[dict[str, str]], key: str, wanted: Iterable[str]) -> list[dict[str, str]]:
    wanted_set = set(wanted)
    return [row for row in rows if row.get(key) in wanted_set]


def row_map(rows: list[dict[str, str]], key: str) -> dict[str, dict[str, str]]:
    return {str(row.get(key, "")): row for row in rows}


def scalar(value: Any, digits: int = 6) -> Any:
    number = parse_float(value)
    if number is None:
        return value
    return round(number, digits)


def snapshot_value(snapshot: dict[str, Any], key: str) -> Any:
    value = snapshot.get(key)
    if isinstance(value, dict):
        return scalar(value.get("value"))
    return value


def snapshot_date(snapshot: dict[str, Any], key: str) -> str:
    value = snapshot.get(key)
    if isinstance(value, dict):
        return str(value.get("date", ""))
    return ""


def compact_feature(row: dict[str, str] | None, direction: str) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "id": row.get("feature_id"),
        "indicator": row.get("label") or row.get("feature_id"),
        "latest_value": scalar(row.get("value")),
        "unit": row.get("unit"),
        "date": row.get("date"),
        "change_1m": scalar(row.get("change_1m")),
        "change_3m": scalar(row.get("change_3m")),
        "direction_for_drawdown_risk": direction,
        "source": row.get("source_name"),
        "source_url": row.get("source_url"),
        "caveat": row.get("caveat"),
    }


def compact_wind_indicator(row: dict[str, str] | None, direction: str) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "id": row.get("item_id"),
        "indicator": row.get("label") or row.get("item_id"),
        "latest_value": scalar(row.get("value")),
        "unit": row.get("unit"),
        "date": row.get("date"),
        "change_20_obs_pct": scalar(row.get("change_20_obs_pct")),
        "direction_for_drawdown_risk": direction,
        "source": row.get("source_name"),
        "source_codes": row.get("source_codes"),
        "caveat": row.get("caveat"),
    }


def compact_concentration(row: dict[str, str] | None, direction: str) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "id": row.get("metric_id"),
        "indicator": row.get("metric_id"),
        "latest_value": scalar(row.get("value")),
        "unit": row.get("unit"),
        "date": row.get("as_of"),
        "components": row.get("component_tickers"),
        "direction_for_drawdown_risk": direction,
        "source": row.get("source_name"),
        "source_url": row.get("source_url"),
        "caveat": row.get("caveat"),
    }


def compact_sec_ratio(row: dict[str, str] | None, direction: str) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "id": f"{row.get('ticker')}_capex_to_ocf",
        "indicator": f"{row.get('ticker')} capex / operating cash flow",
        "latest_value": scalar(row.get("value_usd")),
        "unit": row.get("unit"),
        "date": row.get("period_end"),
        "filed": row.get("filed"),
        "direction_for_drawdown_risk": direction,
        "source": row.get("source_name"),
        "source_url": row.get("source_url"),
        "caveat": row.get("caveat"),
    }


def evidence(
    claim: str,
    value: Any,
    source: str,
    date: str,
    direction: str,
    caveat: str = "",
    source_url: str = "",
) -> dict[str, Any]:
    row = {
        "claim": claim,
        "value": value,
        "source": source,
        "date": date,
        "direction": direction,
    }
    if caveat:
        row["caveat"] = caveat
    if source_url:
        row["source_url"] = source_url
    return row


def build_factor_card_seed(spec: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """Build a small evidence-first seed so worker confidence is not transcript-bound."""

    features = row_map(context.get("market_state_features", []), "feature_id")
    wind = row_map(context.get("wind_derived_indicators", []), "item_id")
    concentration = row_map(context.get("spy_concentration_metrics", []), "metric_id")
    sec_ratios = {
        str(row.get("ticker", "")): row
        for row in context.get("sec_ai_capex_ocf", [])
        if row.get("metric") == "capex_to_operating_cash_flow"
    }
    snapshot = context.get("current_market_snapshot", {})
    missing_data = list(context.get("missing_data", []))
    factor = spec["factor"]
    weight = float(spec["weight"])

    seed: dict[str, Any] = {
        "schema_version": "woshi_factor_card_seed_v1",
        "purpose": "Compact first-read evidence ledger for this factor. Use it before scanning the larger context arrays.",
        "candidate": {
            "factor_score": 0.0,
            "confidence": "medium",
            "trigger_status": "inactive",
            "weighted_contribution": 0.0,
        },
        "raw_indicators": [],
        "latest_signal": "",
        "evidence": [],
        "scoring_rationale": "",
        "what_would_change_this_score": "",
        "missing_data": missing_data,
        "source_boundary": "Local evidence is bounded by source_files. Browse only for gap_policy.web_fillable_missing_data.",
        "process_guardrail": (
            "Do not lower confidence because data was not visible in a transcript/tool output. "
            "Confidence should reflect evidence quality, source coverage, and recency. "
            "Never output runtime/tool-visibility phrases as missing data."
        ),
    }

    def set_candidate(score: float, confidence: str, trigger_status: str) -> None:
        seed["candidate"] = {
            "factor_score": score,
            "confidence": confidence,
            "trigger_status": trigger_status,
            "weighted_contribution": round(weight * score / 100, 6),
        }

    def add_indicator(item: dict[str, Any] | None) -> None:
        if item:
            seed["raw_indicators"].append(item)

    if factor == "F1_rates_liquidity":
        set_candidate(1.0, "medium", "watch")
        for feature_id, direction in [
            ("DGS10_level", "higher 10Y yield raises duration/multiple-compression risk"),
            ("DGS2_level", "higher 2Y yield raises policy-path repricing risk"),
            ("DFII10_level", "higher real yield raises valuation pressure"),
            ("T10YIE_level", "higher breakeven raises sticky-inflation risk"),
            ("WRESBAL_level", "falling reserves can tighten liquidity"),
            ("WTREGEN_level", "rising TGA can drain private liquidity"),
            ("WALCL_level", "balance-sheet expansion offsets liquidity stress"),
        ]:
            add_indicator(compact_feature(features.get(feature_id), direction))
        dgs10 = features.get("DGS10_level", {})
        real = features.get("DFII10_level", {})
        reserves = features.get("WRESBAL_level", {})
        seed["latest_signal"] = (
            f"Restrictive rates are a clear risk input: DGS10 {dgs10.get('value')}% "
            f"({dgs10.get('change_3m')}pp/3m) and DFII10 {real.get('value')}% "
            f"({real.get('change_3m')}pp/3m). Liquidity is not in acute drain mode because "
            f"WRESBAL is {reserves.get('value')}mm with {reserves.get('change_3m')}mm 3m change."
        )
        seed["evidence"] = [
            evidence("10Y nominal yield rose over three months.", f"{dgs10.get('value')}%, {dgs10.get('change_3m')}pp/3m", dgs10.get("source_name", ""), dgs10.get("date", ""), "bearish"),
            evidence("10Y real yield is near 2%.", f"{real.get('value')}%, {real.get('change_3m')}pp/3m", real.get("source_name", ""), real.get("date", ""), "bearish"),
            evidence("Reserve balances are not showing an acute 3m drain.", f"{reserves.get('value')}mm, {reserves.get('change_3m')}mm/3m", reserves.get("source_name", ""), reserves.get("date", ""), "offset"),
        ]
        seed["scoring_rationale"] = "Rates pressure is bearish, while local liquidity indicators do not yet show funding stress."
        seed["what_would_change_this_score"] = "Raise on a 10Y/30Y bear-steepening or funding/MOVE stress; lower if real yields and nominal yields decline while reserves rise."

    elif factor == "F2_macro_growth_inflation":
        set_candidate(0.5, "medium", "watch")
        for feature_id, direction in [
            ("T10YIE_level", "higher long breakevens raise inflation-risk pressure"),
            ("T5YIE_level", "higher 5Y breakevens raise near/intermediate inflation-risk pressure"),
            ("DGS2_level", "higher front-end yield can reflect sticky inflation or tighter expected policy"),
        ]:
            add_indicator(compact_feature(features.get(feature_id), direction))
        eps_value = snapshot_value(snapshot, "cy2026_eps_growth_pct")
        eps_date = snapshot_date(snapshot, "cy2026_eps_growth_pct")
        seed["raw_indicators"].append({
            "id": "cy2026_eps_growth_pct",
            "indicator": "CY2026 EPS growth estimate",
            "latest_value": eps_value,
            "unit": "percent",
            "date": eps_date,
            "direction_for_drawdown_risk": "strong EPS growth offsets macro drawdown risk",
            "source": snapshot.get("cy2026_eps_growth_pct", {}).get("source_name") if isinstance(snapshot.get("cy2026_eps_growth_pct"), dict) else "",
            "caveat": "Earnings breadth/revisions are not fully covered in local data.",
        })
        t10yie = features.get("T10YIE_level", {})
        t5yie = features.get("T5YIE_level", {})
        seed["latest_signal"] = (
            f"Inflation compensation is elevated/rising (T10YIE {t10yie.get('value')}%, "
            f"T5YIE {t5yie.get('value')}%), while CY2026 EPS growth around {eps_value}% is an offset."
        )
        seed["evidence"] = [
            evidence("10Y breakeven inflation rose over three months.", f"{t10yie.get('value')}%, {t10yie.get('change_3m')}pp/3m", t10yie.get("source_name", ""), t10yie.get("date", ""), "bearish"),
            evidence("5Y breakeven inflation also rose.", f"{t5yie.get('value')}%, {t5yie.get('change_3m')}pp/3m", t5yie.get("source_name", ""), t5yie.get("date", ""), "bearish"),
            evidence("Consensus earnings growth is still positive.", f"CY2026 EPS growth {eps_value}%", "current_market_snapshot", eps_date, "offset"),
        ]
        seed["scoring_rationale"] = "Sticky-inflation market pricing is mildly bearish, but growth/earnings evidence is not yet a hard-landing signal."
        seed["what_would_change_this_score"] = "Raise on hot CPI/PCE, claims/payroll deterioration, ISM weakness, or broad EPS downgrades; lower on clean disinflation with stable labor and earnings breadth."

    elif factor == "F3_equity_valuation_market_structure":
        set_candidate(2.0, "high", "watch")
        for feature_id, direction in [
            ("DFII10_level", "high real yields make elevated equity multiples more fragile"),
        ]:
            add_indicator(compact_feature(features.get(feature_id), direction))
        for item_id, direction in [
            ("equal_weight_vs_cap_weight_proxy", "underperformance signals weak breadth"),
            ("growth_vs_sp500_proxy", "growth outperformance signals narrow leadership"),
        ]:
            add_indicator(compact_wind_indicator(wind.get(item_id), direction))
        for metric_id, direction in [
            ("top_10_weight_pct", "higher top-10 weight raises concentration risk"),
            ("mag7_weight_pct", "higher Mag7 weight raises concentration risk"),
        ]:
            add_indicator(compact_concentration(concentration.get(metric_id), direction))
        forward_pe = snapshot_value(snapshot, "forward_12m_pe")
        pe5 = snapshot_value(snapshot, "forward_12m_pe_5y_avg")
        pe10 = snapshot_value(snapshot, "forward_12m_pe_10y_avg")
        top10 = concentration.get("top_10_weight_pct", {})
        mag7 = concentration.get("mag7_weight_pct", {})
        rsp = wind.get("equal_weight_vs_cap_weight_proxy", {})
        qqq = wind.get("growth_vs_sp500_proxy", {})
        seed["raw_indicators"].append({
            "id": "forward_12m_pe",
            "indicator": "S&P 500 forward 12m P/E",
            "latest_value": forward_pe,
            "unit": "x",
            "date": snapshot_date(snapshot, "forward_12m_pe"),
            "comparators": {"5y_avg": pe5, "10y_avg": pe10},
            "direction_for_drawdown_risk": "higher multiple versus history raises drawdown risk",
            "source": snapshot.get("forward_12m_pe", {}).get("source_name") if isinstance(snapshot.get("forward_12m_pe"), dict) else "",
        })
        seed["latest_signal"] = (
            f"Valuation/structure is the strongest bearish local factor: forward P/E {forward_pe}x "
            f"vs {pe5}x 5y avg and {pe10}x 10y avg; RSP/SPY {rsp.get('change_20_obs_pct')}% "
            f"over 20 obs; SPY top-10 {top10.get('value')}%, Mag7 {mag7.get('value')}%."
        )
        seed["evidence"] = [
            evidence("Forward multiple is above 5y and 10y averages.", f"{forward_pe}x vs {pe5}x / {pe10}x", "current_market_snapshot", snapshot_date(snapshot, "forward_12m_pe"), "bearish"),
            evidence("Equal-weight proxy underperformed cap-weight proxy.", f"RSP/SPY {rsp.get('change_20_obs_pct')}% over 20 obs", rsp.get("source_name", ""), rsp.get("date", ""), "bearish"),
            evidence("SPY top-10 and Mag7 weights are high.", f"top-10 {top10.get('value')}%, Mag7 {mag7.get('value')}%", top10.get("source_name", ""), top10.get("as_of", ""), "bearish"),
        ]
        seed["scoring_rationale"] = "High valuation, weak breadth, and high concentration are mutually reinforcing drawdown-risk evidence."
        seed["what_would_change_this_score"] = "Lower if breadth broadens and multiples compress through earnings growth; raise if real yields rise while mega-cap concentration increases further."

    elif factor == "F4_ai_bubble_productivity":
        set_candidate(1.5, "medium", "watch")
        for item_id, direction in [
            ("growth_vs_sp500_proxy", "AI/growth outperformance can signal crowding"),
            ("technology_sector_vs_sp500_proxy", "tech outperformance can signal AI-led concentration"),
            ("equal_weight_vs_cap_weight_proxy", "weak equal-weight confirms narrow AI/mega-cap leadership"),
        ]:
            add_indicator(compact_wind_indicator(wind.get(item_id), direction))
        add_indicator(compact_concentration(concentration.get("mag7_weight_pct"), "higher Mag7 weight raises AI concentration risk"))
        for ticker in ["MSFT", "META", "GOOGL"]:
            add_indicator(compact_sec_ratio(sec_ratios.get(ticker), "higher capex/OCF raises AI payback risk if revenue evidence lags"))
        qqq = wind.get("growth_vs_sp500_proxy", {})
        xlk = wind.get("technology_sector_vs_sp500_proxy", {})
        rsp = wind.get("equal_weight_vs_cap_weight_proxy", {})
        mag7 = concentration.get("mag7_weight_pct", {})
        capex_values = ", ".join(
            f"{ticker} {scalar(row.get('value_usd'))}x"
            for ticker, row in sec_ratios.items()
            if ticker in {"MSFT", "META", "GOOGL"}
        )
        seed["latest_signal"] = (
            f"AI/mega-cap leadership remains strong and narrow: QQQ/SPY {qqq.get('change_20_obs_pct')}%, "
            f"XLK/SPY {xlk.get('change_20_obs_pct')}%, RSP/SPY {rsp.get('change_20_obs_pct')}%, "
            f"SPY Mag7 {mag7.get('value')}%; SEC capex/OCF ratios: {capex_values}."
        )
        seed["evidence"] = [
            evidence("Growth and technology leadership outperformed over 20 observations.", f"QQQ/SPY {qqq.get('change_20_obs_pct')}%, XLK/SPY {xlk.get('change_20_obs_pct')}%", qqq.get("source_name", ""), qqq.get("date", ""), "bearish"),
            evidence("Equal-weight proxy underperformed, indicating narrow leadership.", f"RSP/SPY {rsp.get('change_20_obs_pct')}%", rsp.get("source_name", ""), rsp.get("date", ""), "bearish"),
            evidence("Hyperscaler capex/OCF ratios are directly available for MSFT/META/GOOGL.", capex_values, "SEC companyfacts API / derived locally", "2026-03-31", "mixed"),
        ]
        seed["scoring_rationale"] = "AI concentration and capex intensity are bearish, but the local pack still lacks complete AI revenue/productivity and semis revision evidence."
        seed["what_would_change_this_score"] = "Raise if AI revenue/payback evidence disappoints or semis EPS revisions roll over; lower if capex is matched by broad free-cash-flow and productivity evidence."

    elif factor == "F5_warsh_policy_reaction":
        set_candidate(0.5, "medium", "watch")
        warsh_status = context.get("warsh_official_status", {})
        status = warsh_status.get("status", "unresolved_no_official_t0") if isinstance(warsh_status, dict) else "unresolved_no_official_t0"
        current_chair = warsh_status.get("official_current_chair", "") if isinstance(warsh_status, dict) else ""
        status_date = warsh_status.get("retrieved_at", "") if isinstance(warsh_status, dict) else ""
        ledger = context.get("warsh_official_status_ledger", [])
        official_sources = [row for row in ledger if row.get("fetch_status") == "downloaded"]
        seed["raw_indicators"] = [
            {
                "id": "warsh_official_status",
                "indicator": "Official Warsh T0/status ledger",
                "latest_value": status,
                "current_official_chair": current_chair,
                "source_count": len(official_sources),
                "date": status_date,
                "direction_for_drawdown_risk": "unresolved official T0 keeps event-study evidence unavailable",
                "source": "data/normalized/events/warsh_official_status_ledger.csv",
            }
        ]
        seed["latest_signal"] = (
            f"Warsh reaction-function risk is conditional rather than active: official-status ledger is {status}; "
            f"current official chair page shows {current_chair or 'NA'}; T0/P0 remain dynamic."
        )
        seed["evidence"] = [
            evidence("Official ledger has not resolved Warsh T0.", status, "warsh_official_status_ledger", status_date, "neutral"),
            evidence("Fed official chair page is still the source of truth for current chair.", current_chair or "NA", "Federal Reserve official page via local ledger", status_date, "offset"),
        ]
        seed["scoring_rationale"] = "Policy reaction uncertainty is a watch item, but local official-status evidence does not support an active market shock yet."
        seed["what_would_change_this_score"] = "Raise if official T0 resolves and first communications steepen long yields or weaken Fed-independence credibility; lower if communications anchor inflation and market expectations."
        seed["event_status_rule"] = (
            "Senate confirmation, nomination, or committee action may support a transition-status note, "
            "but cannot resolve official T0/P0, cannot by itself set trigger_status=active, "
            "and cannot justify factor_score above +0.5. Scores above +0.5 require official first-day/"
            "swearing-in evidence or concrete source-dated market/policy evidence that changes the reaction-function risk."
        )

    elif factor == "F6_credit_financial_stability":
        set_candidate(-1.0, "high", "inactive")
        for feature_id, direction in [
            ("BAMLH0A0HYM2_level", "wider HY spreads raise credit drawdown risk"),
            ("BAMLC0A0CM_level", "wider IG spreads raise credit drawdown risk"),
            ("NFCI_level", "higher NFCI means tighter financial conditions"),
        ]:
            add_indicator(compact_feature(features.get(feature_id), direction))
        add_indicator(compact_wind_indicator(wind.get("hy_credit_vs_ig_credit_proxy"), "higher HYG/LQD indicates credit risk appetite versus IG"))
        hy = features.get("BAMLH0A0HYM2_level", {})
        ig = features.get("BAMLC0A0CM_level", {})
        nfci = features.get("NFCI_level", {})
        hyg_lqd = wind.get("hy_credit_vs_ig_credit_proxy", {})
        seed["latest_signal"] = (
            f"Credit/financial conditions are the clearest offset: HY OAS {hy.get('value')}% "
            f"({hy.get('change_1m')}pp/1m), IG OAS {ig.get('value')}%, NFCI {nfci.get('value')}, "
            f"HYG/LQD {hyg_lqd.get('change_20_obs_pct')}% over 20 obs."
        )
        seed["evidence"] = [
            evidence("HY spreads are low/tightening rather than stress-widening.", f"{hy.get('value')}%, {hy.get('change_1m')}pp/1m", hy.get("source_name", ""), hy.get("date", ""), "offset"),
            evidence("IG spreads are also tight.", f"{ig.get('value')}%, {ig.get('change_1m')}pp/1m", ig.get("source_name", ""), ig.get("date", ""), "offset"),
            evidence("NFCI is negative, consistent with loose financial conditions.", nfci.get("value"), nfci.get("source_name", ""), nfci.get("date", ""), "offset"),
        ]
        seed["scoring_rationale"] = "Credit is not confirming equity tail risk; this should reduce the factor-weighted drawdown pressure."
        seed["what_would_change_this_score"] = "Raise sharply if HY OAS widens toward/above 500bp, NFCI rises above zero, or repo/bank/CRE stress appears."

    elif factor == "F7_positioning_options_technicals":
        set_candidate(0.5, "medium", "watch")
        for feature_id, direction in [
            ("VIXCLS_level", "lower VIX can indicate complacency, but is not bearish alone"),
            ("VIXCLS_minus_VXVCLS", "negative VIX-VXV indicates contango rather than spot panic"),
            ("SP500_level", "strong index momentum can offset near-term technical risk"),
        ]:
            add_indicator(compact_feature(features.get(feature_id), direction))
        for item_id, direction in [
            ("equal_weight_vs_cap_weight_proxy", "weak breadth is a bearish technical divergence"),
            ("growth_vs_sp500_proxy", "growth outperformance can indicate crowded leadership"),
        ]:
            add_indicator(compact_wind_indicator(wind.get(item_id), direction))
        vix = features.get("VIXCLS_level", {})
        vix_curve = features.get("VIXCLS_minus_VXVCLS", {})
        spx = features.get("SP500_level", {})
        rsp = wind.get("equal_weight_vs_cap_weight_proxy", {})
        seed["latest_signal"] = (
            f"Positioning/technicals are mixed: VIX {vix.get('value')} and VIX-VXV {vix_curve.get('value')} "
            f"show no acute vol stress, while SPX momentum is strong and RSP/SPY {rsp.get('change_20_obs_pct')}% shows weak breadth."
        )
        seed["evidence"] = [
            evidence("VIX is below stress levels and down over 3m.", f"{vix.get('value')}, {vix.get('change_3m')} over 3m", vix.get("source_name", ""), vix.get("date", ""), "offset"),
            evidence("VIX-VXV is negative, consistent with contango rather than backwardation.", vix_curve.get("value"), vix_curve.get("source_name", ""), vix_curve.get("date", ""), "offset"),
            evidence("Equal-weight underperformance remains a bearish breadth divergence.", f"RSP/SPY {rsp.get('change_20_obs_pct')}%", rsp.get("source_name", ""), rsp.get("date", ""), "bearish"),
        ]
        seed["scoring_rationale"] = "Weak breadth/crowding is bearish, but volatility term structure does not show an active stress regime."
        seed["what_would_change_this_score"] = "Raise if skew/put-cost/gamma data shows fragility or VIX curve inverts; lower if breadth improves and vol remains orderly."

    elif factor == "F8_fiscal_geo_structural_regime":
        set_candidate(0.5, "low", "watch")
        for feature_id, direction in [
            ("DGS10_level", "higher long rates may reflect term-premium/fiscal pressure, but this is primarily scored in F1"),
            ("T10Y2Y_level", "curve shape is a weak proxy for fiscal/term-premium regime"),
        ]:
            add_indicator(compact_feature(features.get(feature_id), direction))
        dgs10 = features.get("DGS10_level", {})
        curve = features.get("T10Y2Y_level", {})
        seed["latest_signal"] = (
            f"Local structural-regime evidence is incomplete. DGS10 {dgs10.get('value')}% and "
            f"T10Y2Y {curve.get('value')}pp are weak proxies; oil, DXY, auctions, tariffs, and geopolitical shock ledger remain web-fillable."
        )
        seed["evidence"] = [
            evidence("Local pack has long-rate and curve proxies but not a direct fiscal/geopolitical shock ledger.", f"DGS10 {dgs10.get('value')}%, T10Y2Y {curve.get('value')}pp", dgs10.get("source_name", ""), dgs10.get("date", ""), "mixed"),
        ]
        seed["scoring_rationale"] = "Keep a small watch score because structural gaps matter, but do not double-count F1 rates evidence."
        seed["what_would_change_this_score"] = "Raise on auction stress, oil/DXY/tariff/geopolitical shocks, or Fed-independence pressure; lower if web evidence shows no active structural stress."

    return seed


def existing_card_summary(cards_dir: Path) -> list[dict[str, Any]]:
    rows = []
    for path in sorted(cards_dir.glob("*.json")) if cards_dir.exists() else []:
        if path.name == "manifest.json":
            continue
        card = read_json(path)
        if not isinstance(card, dict):
            continue
        rows.append({
            "module": card.get("module"),
            "factor_score": card.get("factor_score"),
            "confidence": card.get("confidence"),
            "trigger_status": card.get("trigger_status"),
            "evidence_count": len(card.get("evidence", [])) if isinstance(card.get("evidence"), list) else 0,
            "missing_data_count": len(card.get("missing_data", [])) if isinstance(card.get("missing_data"), list) else 0,
            "path": relative(path),
        })
    return rows


def base_context(spec: dict[str, Any], as_of: str, calibration: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "woshi_factor_context_v2",
        "case_id": "woshi_fed_chair",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "as_of": f"{as_of} Asia/Shanghai",
        "module": spec["module"],
        "factor": spec["factor"],
        "title": spec["title"],
        "weight": spec["weight"],
        "worker_role": "bounded factor evidence worker",
        "focus": spec["focus"],
        "output_contract": {
            "posterior_contract": FACTOR_POSTERIOR_CONTRACT,
            "required_keys": CONTRACT_KEYS,
            "factor_score_scale": "integer or half-step in [-2,+2], positive means higher SPX DD_6m risk",
            "weighted_contribution_formula": "weight * factor_score / 100",
            "must_include": ["raw data", "latest value", "historical percentile if available", "direction", "evidence", "confidence", "what would change this score"],
            "forbidden": ["final forecast quantiles", "threshold probabilities", "model weights", "investment advice"],
        },
        "model_framework": {
            "final_distribution": "25% Historical Prior + 55% Factor-Weighted Conditional Distribution + 20% Market-Implied Distribution",
            "this_card_role": "score one factor posterior and provide evidence; the local aggregate script builds the final distribution",
            "supervisor_guidance_role": "LLM aggregation guidance may flag missing evidence, double counting, or nonlinear gates; it must not hand-write final probabilities.",
        },
        "capital_flow_framework": CAPITAL_FLOW_FRAMEWORK,
        "capital_flow_role": CAPITAL_FLOW_ROLE_BY_FACTOR.get(spec["factor"], {}),
        "source_ledger_dependencies": [
            capital_flow_ledger_dependency(module, as_of)
            for module in SOURCE_LEDGER_DEPS_BY_FACTOR.get(spec["factor"], [])
        ],
        "resolution": calibration.get("resolution", {}),
        "event_policy": {
            "working_assumption": "The forecast remains conditional until the official-status ledger resolves Warsh T0. Confirmation/nomination can inform transition probability, but cannot resolve T0/P0 or by itself activate the Warsh regime.",
            "do_not_mix": ["Senate confirmation date", "official swearing-in date", "first chaired FOMC date"],
        },
        "double_counting_guardrail": spec["double_counting_guardrail"],
        "gap_policy": {
            "web_fillable_missing_data": spec.get("web_fillable", []),
            "future_event_gaps": spec.get("future_event_gaps", []),
            "structural_missing_data": [],
            "rule": "Browse only for web_fillable_missing_data; report future/structural gaps without browse-looping.",
        },
        "factor_card_seed": {},
        "source_files": {name: SOURCE_FILES[name] for name in spec["local_sources"] if name in SOURCE_FILES},
    }


def build_contexts(as_of: str) -> dict[str, dict[str, Any]]:
    calibration = read_json(ROOT / "data" / "generated" / "woshi_calibration_context.json")
    current_snapshot = read_json(ROOT / "data" / "context" / "current_market_snapshot.json")
    wind_snapshot = read_json(ROOT / "data" / "context" / "wind_market_snapshot.json")
    market_features = read_csv_rows(ROOT / "data" / "normalized" / "market" / "market_state_features.csv")
    wind_indicators = read_csv_rows(ROOT / "data" / "normalized" / "market" / "wind_derived_indicators.csv")
    transition_rows = read_csv_rows(ROOT / "data" / "normalized" / "events" / "fed_chair_transitions.csv")
    extended_transition_rows = read_csv_rows(ROOT / "data" / "normalized" / "events" / "fed_chair_transitions_extended_spx.csv")
    extended_rolling_rows = read_csv_rows(ROOT / "data" / "normalized" / "market" / "extended_spx_rolling_126_drawdowns.csv")
    warsh_status_rows = read_csv_rows(ROOT / "data" / "normalized" / "events" / "warsh_official_status_ledger.csv")
    sec_ai_rows = read_csv_rows(ROOT / "data" / "normalized" / "market" / "sec_ai_capex_ocf.csv")
    sec_ai_diagnostics = read_csv_rows(ROOT / "data" / "normalized" / "market" / "sec_ai_capex_ocf_diagnostics.csv")
    spy_holdings = read_csv_rows(ROOT / "data" / "normalized" / "market" / "spy_holdings.csv")
    spy_concentration = read_csv_rows(ROOT / "data" / "normalized" / "market" / "spy_concentration_metrics.csv")
    rolling_rows = read_csv_rows(ROOT / "data" / "normalized" / "market" / "sp500_rolling_126_drawdowns.csv")
    contexts: dict[str, dict[str, Any]] = {}
    for spec in FACTOR_SPECS:
        context = base_context(spec, as_of, calibration)
        context["current_market_snapshot"] = compact_snapshot(current_snapshot, [
            "SP500", "VIXCLS", "VXVCLS", "DFF", "DGS2", "DGS10", "DFII10", "T10YIE", "T5YIE",
            "BAMLH0A0HYM2", "BAMLC0A0CM", "NFCI", "WALCL", "WRESBAL", "RRPONTSYD", "WTREGEN",
            "forward_12m_pe", "forward_12m_pe_5y_avg", "forward_12m_pe_10y_avg", "cy2026_eps_growth_pct",
        ])
        context["wind_snapshot"] = compact_snapshot(wind_snapshot, [
            "SPX.GI", "NDX.GI", "SPY.P", "QQQ.O", "RSP.P", "IWM.P", "XLK.P", "HYG.P", "LQD.P", "TLT.O", "IEF.O",
            "AAPL.O", "MSFT.O", "NVDA.O", "AMZN.O", "GOOGL.O", "META.O", "TSLA.O", "VIX.GI",
        ])
        context["market_state_features"] = select_rows(market_features, "feature_id", [
            "VIXCLS_level", "VXVCLS_level", "VIXCLS_minus_VXVCLS", "DFF_level", "DGS2_level", "DGS10_level", "DFII10_level",
            "T10Y2Y_level", "T10YIE_level", "T5YIE_level", "DGS10_minus_DGS2", "DGS10_minus_DFF", "DGS10_minus_DFII10",
            "BAMLH0A0HYM2_level", "BAMLC0A0CM_level", "BAMLH0A0HYM2_minus_BAMLC0A0CM", "NFCI_level",
            "WALCL_level", "WRESBAL_level", "RRPONTSYD_level", "WTREGEN_level",
        ])
        context["wind_derived_indicators"] = wind_indicators
        context["historical_prior_summary"] = {
            "rolling_126_window_count": len(rolling_rows),
            "rolling_126_baseline": calibration.get("rolling_126_obs_baseline", {}),
            "fed_chair_transition_rows": transition_rows,
            "extended_spx_layer": calibration.get("extended_spx_layer", {}),
            "extended_rolling_126_window_count": len(extended_rolling_rows),
            "fed_chair_transition_rows_extended_spx": extended_transition_rows,
            "source_coverage": calibration.get("source_coverage", {}),
        }
        if extended_transition_rows:
            context["source_files"]["extended_spx_prices"] = SOURCE_FILES["extended_spx_prices"]
            context["source_files"]["extended_spx_rolling_drawdowns"] = SOURCE_FILES["extended_spx_rolling_drawdowns"]
            context["source_files"]["fed_chair_transitions_extended_spx"] = SOURCE_FILES["fed_chair_transitions_extended_spx"]
        if context["source_ledger_dependencies"]:
            context["source_files"]["capital_flow_source_ledgers"] = SOURCE_FILES["capital_flow_source_ledgers"]
            context["source_files"]["capital_flow_source_scout_prompts"] = SOURCE_FILES["capital_flow_source_scout_prompts"]
        if spec["factor"] in {"F3_equity_valuation_market_structure", "F4_ai_bubble_productivity"}:
            context["source_files"]["spy_holdings"] = SOURCE_FILES["spy_holdings"]
            context["source_files"]["spy_concentration_metrics"] = SOURCE_FILES["spy_concentration_metrics"]
            context["spy_concentration_metrics"] = spy_concentration
            context["spy_top_holdings"] = spy_holdings[:15]
            if spy_concentration:
                context["gap_policy"]["web_fillable_missing_data"] = [
                    gap for gap in context["gap_policy"]["web_fillable_missing_data"]
                    if "top-10/Mag7 index weights" not in gap
                ]
        if spec["factor"] == "F4_ai_bubble_productivity":
            context["source_files"]["sec_ai_capex_ocf"] = SOURCE_FILES["sec_ai_capex_ocf"]
            context["source_files"]["sec_ai_capex_ocf_diagnostics"] = SOURCE_FILES["sec_ai_capex_ocf_diagnostics"]
            context["sec_ai_capex_ocf"] = sec_ai_rows
            context["sec_ai_capex_ocf_diagnostics"] = sec_ai_diagnostics
            if sec_ai_rows:
                context["gap_policy"]["web_fillable_missing_data"] = [
                    "cloud revenue table",
                    "AI revenue/productivity evidence",
                    "semiconductor EPS revisions and AI basket valuation",
                ]
            if sec_ai_diagnostics:
                context["gap_policy"]["structural_missing_data"] = [
                    "SEC primary-tag gaps listed in sec_ai_capex_ocf_diagnostics."
                ]
        if spec["factor"] == "F5_warsh_policy_reaction":
            context["source_files"]["warsh_official_status_ledger"] = SOURCE_FILES["warsh_official_status_ledger"]
            context["warsh_official_status"] = calibration.get("warsh_official_status", {})
            context["warsh_official_status_ledger"] = warsh_status_rows
            if calibration.get("warsh_official_status", {}).get("status") != "resolved_official_t0":
                context["gap_policy"]["web_fillable_missing_data"].append(
                    "Official Warsh T0/status update from Federal Reserve, White House, Congress.gov, or Senate Banking pages."
                )
        context["missing_data"] = [
            *context["gap_policy"]["web_fillable_missing_data"],
            *context["gap_policy"]["future_event_gaps"],
            *context["gap_policy"].get("structural_missing_data", []),
        ]
        context["factor_card_seed"] = build_factor_card_seed(spec, context)
        contexts[spec["factor"]] = context
    return contexts


def write_contexts(contexts: dict[str, dict[str, Any]], output_dir: Path) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    for stale_path in output_dir.glob("*.json"):
        stale_path.unlink()
    paths: dict[str, Path] = {}
    for slug, context in contexts.items():
        path = output_dir / f"{slug}.json"
        path.write_text(json.dumps(context, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        paths[slug] = path
    return paths


def build_recommended_card(context: dict[str, Any]) -> dict[str, Any]:
    """Convert the local seed into a complete default factor-card output."""

    seed = context.get("factor_card_seed", {})
    candidate = seed.get("candidate", {}) if isinstance(seed, dict) else {}
    return {
        "schema_version": "woshi_factor_card_v2",
        "module": context.get("module"),
        "as_of": context.get("as_of"),
        "factor": context.get("factor"),
        "weight": context.get("weight"),
        "factor_score": candidate.get("factor_score"),
        "weighted_contribution": candidate.get("weighted_contribution"),
        "confidence": candidate.get("confidence"),
        "raw_indicators": seed.get("raw_indicators", []) if isinstance(seed, dict) else [],
        "latest_signal": seed.get("latest_signal", "") if isinstance(seed, dict) else "",
        "evidence": seed.get("evidence", []) if isinstance(seed, dict) else [],
        "trigger_status": candidate.get("trigger_status"),
        "what_would_change_this_score": seed.get("what_would_change_this_score", "") if isinstance(seed, dict) else "",
        "double_counting_guardrail": context.get("double_counting_guardrail"),
        "missing_data": seed.get("missing_data", context.get("missing_data", [])) if isinstance(seed, dict) else context.get("missing_data", []),
        "source_ledger_dependencies": context.get("source_ledger_dependencies", []),
        "source_ledger_refs": [],
        "capital_flow_axis_impacts": [],
        "aggregation_notes": (
            "This card supplies a bounded factor posterior for deterministic aggregation. "
            "It does not set final forecast quantiles or model weights."
        ),
    }


def build_quality_guardrails(context: dict[str, Any]) -> dict[str, Any]:
    """Rules that make runtime failure modes inadmissible as factor evidence."""

    guardrails: dict[str, Any] = {
        "default_action": (
            "Return recommended_card unless a named gap in gap_policy.web_fillable_missing_data "
            "is filled by concrete source-dated evidence that changes factor_score, confidence, or trigger_status."
        ),
        "tool_budget": {
            "read_artifact_max_calls_for_agent_card_input": 1,
            "do_not_reread_same_local_file": True,
            "if_read_artifact_output_is_compressed": "Use recommended_card and embedded seed summary as authoritative local evidence.",
        },
        "process_failures_forbidden": PROCESS_FAILURE_PHRASES,
        "missing_data_rule": (
            "missing_data must name market/source gaps only. Never use transcript visibility, tool budget, "
            "artifact compression, or parsing trouble as missing market data."
        ),
    }
    if context.get("factor") == "F5_warsh_policy_reaction":
        seed = context.get("factor_card_seed", {})
        guardrails["event_status_rule"] = seed.get("event_status_rule") if isinstance(seed, dict) else (
            "Senate confirmation/nomination does not resolve official T0/P0 or activate the regime."
        )
    return guardrails


def build_agent_card_input(context: dict[str, Any]) -> dict[str, Any]:
    """Build the small first-read bundle used by factor-card workers."""

    historical = context.get("historical_prior_summary", {})
    recommended_card = build_recommended_card(context)
    quality_guardrails = build_quality_guardrails(context)
    return {
        "schema_version": "woshi_agent_card_input_v1",
        "full_context_schema_version": context.get("schema_version"),
        "case_id": context.get("case_id"),
        "generated_at": context.get("generated_at"),
        "as_of": context.get("as_of"),
        "module": context.get("module"),
        "factor": context.get("factor"),
        "title": context.get("title"),
        "weight": context.get("weight"),
        "focus": context.get("focus"),
        "capital_flow_role": context.get("capital_flow_role"),
        "source_ledger_dependencies": context.get("source_ledger_dependencies", []),
        "output_contract": context.get("output_contract"),
        "resolution": context.get("resolution"),
        "double_counting_guardrail": context.get("double_counting_guardrail"),
        "gap_policy": context.get("gap_policy"),
        "factor_card_seed": context.get("factor_card_seed", {}),
        "recommended_card": recommended_card,
        "quality_guardrails": quality_guardrails,
        "historical_prior_summary": {
            "rolling_126_window_count": historical.get("rolling_126_window_count"),
            "rolling_126_baseline": historical.get("rolling_126_baseline"),
            "extended_rolling_126_window_count": historical.get("extended_rolling_126_window_count"),
            "source_coverage": historical.get("source_coverage"),
        },
        "missing_data": context.get("missing_data", []),
        "source_files": context.get("source_files", {}),
        "full_context_path": f"data/generated/factor_contexts/{context.get('factor')}.json",
        "read_policy": {
            "first_read": "Use this compact file as the first-read source for scoring. Read it at most once.",
            "factor_card_seed": "Inspect factor_card_seed before any broader extraction.",
            "recommended_card": "recommended_card is the default complete output object unless source-dated gap evidence changes it.",
            "source_ledgers": "If source_ledger_dependencies exist, inspect those ledgers before fresh browsing and cite used ledger_ids in source_ledger_refs.",
            "full_context": "Read full_context_path only if a named scoring field is absent here.",
            "web": "Browse only for gaps listed in gap_policy.web_fillable_missing_data.",
        },
    }


def write_agent_card_inputs(contexts: dict[str, dict[str, Any]], output_dir: Path) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    for stale_path in output_dir.glob("*.json"):
        stale_path.unlink()
    paths: dict[str, Path] = {}
    for slug, context in contexts.items():
        path = output_dir / f"{slug}.json"
        path.write_text(
            json.dumps(build_agent_card_input(context), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        paths[slug] = path
    return paths


def build_prompt_question(spec: dict[str, Any], agent_input_path: Path, context: dict[str, Any], as_of: str) -> str:
    inline_seed = json.dumps(context.get("factor_card_seed", {}), ensure_ascii=False, separators=(",", ":"))
    embedded_seed_summary = {
        "recommended_card": build_recommended_card(context),
        "seed_candidate": context.get("factor_card_seed", {}).get("candidate", {}),
        "quality_guardrails": build_quality_guardrails(context),
        "gap_policy": context.get("gap_policy", {}),
        "source_ledger_dependencies": context.get("source_ledger_dependencies", []),
    }
    inline_summary = json.dumps(embedded_seed_summary, ensure_ascii=False, separators=(",", ":"))
    f5_guardrail = ""
    if spec["factor"] == "F5_warsh_policy_reaction":
        f5_guardrail = (
            "F5 event-status rule: Senate confirmation, nomination, or committee action may support a transition-status note, "
            "but cannot resolve official T0/P0, cannot by itself set trigger_status=active, and cannot justify factor_score above +0.5. "
            "Scores above +0.5 require official first-day/swearing-in evidence or concrete source-dated market/policy evidence beyond confirmation. "
        )
    return (
        "You are a bounded Macro-Equity factor-posterior worker for the Warsh 6M SPX drawdown system. "
        f"Module: {spec['title']} ({spec['weight']}% weight). As-of date: {as_of} Asia/Shanghai. "
        f"Compact agent-card input path, for optional verification only: {agent_input_path}. "
        "The embedded seed summary below is sufficient to produce a valid card. "
        "Use read_artifact at most once only if you need a field not already present in EMBEDDED_SEED_SUMMARY_JSON; prefer json_paths=['recommended_card','quality_guardrails','gap_policy']. "
        "Inside it, inspect top-level recommended_card and factor_card_seed first; recommended_card is the default complete output object. "
        "The inline seed JSON below is also authoritative; if later tool-result memory compresses read_artifact output, rely on the inline seed rather than treating compression as missing market data. "
        "Use the capital-flow lens in the compact input: flow_quantity (流量), flow_direction (流向), and flow_velocity (流速). Your factor is a posterior evidence channel inside that causal system, not a standalone essay. "
        "If source_ledger_dependencies are present, inspect those ledgers before fresh browsing; cite used ledger_ids/source_url_or_path in source_ledger_refs. "
        "Outer JSONL rows are already decomposed subtasks, but this row is still your core task: subagents may help with independent source checks or access escalation, while you own the final merged card. "
        "Use recommended_card / factor_card_seed.candidate as the baseline score/confidence/trigger unless named web-fillable gaps produce concrete contradictory evidence. "
        "If you deviate from factor_card_seed.candidate, explain the concrete source value that changes the score or confidence. "
        "Do not read previous run artifacts, main_agent.jsonl files, or unrelated factor contexts. "
        "Do not read full_context_path unless a scoring field is absent from the compact input. "
        "Do not cite transcript/tool visibility, tool budget, or surviving transcript limitations as market evidence or missing_data. "
        "Never put 'factor_card_seed not exposed', 'candidate unavailable', or similar tool-visibility phrases in missing_data. "
        f"{f5_guardrail}"
        "Your job is to model this factor posterior, not to write a macro essay and not to forecast SPX directly. "
        "Return exactly one JSON object with keys: schema_version, module, as_of, factor, weight, factor_score, weighted_contribution, confidence, raw_indicators, latest_signal, evidence, trigger_status, what_would_change_this_score, double_counting_guardrail, missing_data, source_ledger_dependencies, source_ledger_refs, capital_flow_axis_impacts, aggregation_notes. "
        "Score factor_score on -2,-1,0,+1,+2 scale where + means higher 126-observation SPX drawdown risk. Half steps are allowed only if evidence is genuinely mixed. "
        "For each score, cite raw data, latest value, historical percentile if available, direction, source/date/caveat, and what would change the score. "
        "Browse only for named gaps in gap_policy.web_fillable_missing_data; do not browse-loop future_event_gaps. "
        f"Double-counting guardrail: {spec['double_counting_guardrail']} "
        "Do not produce final forecast quantiles, threshold probabilities, model weights, report prose, or investment advice. "
        f"EMBEDDED_SEED_SUMMARY_JSON={inline_summary} "
        f"INLINE_FACTOR_CARD_SEED_JSON={inline_seed}"
    )


def write_prompt_jsonl(
    contexts: dict[str, dict[str, Any]],
    agent_input_paths: dict[str, Path],
    full_context_paths: dict[str, Path],
    prompt_path: Path,
    as_of: str,
) -> None:
    spec_by_factor = {spec["factor"]: spec for spec in FACTOR_SPECS}
    prompt_path.parent.mkdir(parents=True, exist_ok=True)
    with prompt_path.open("w", encoding="utf-8") as handle:
        for factor, path in agent_input_paths.items():
            spec = spec_by_factor[factor]
            row = {
                "task_id": f"woshi-factor-{factor.replace('_', '-')}-{as_of}-v2",
                "task_question": build_prompt_question(spec, path, contexts[factor], as_of),
                "task_description": f"Bounded factor card for {spec['title']} in the Woshi MVP factor-weighted forecast.",
                "metadata": {
                    "case_id": "woshi_fed_chair",
                    "prompt_kind": "factor_card_v2",
                    "factor": factor,
                    "module": spec["module"],
                    "weight": spec["weight"],
                    "as_of_cutoff": f"{as_of} Asia/Shanghai",
                    "agent_card_input": str(path),
                    "context_bundle": str(full_context_paths[factor]),
                },
            }
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def infer_as_of(explicit: str | None) -> str:
    if explicit:
        return explicit
    calibration = read_json(ROOT / "data" / "generated" / "woshi_calibration_context.json")
    return str(calibration.get("as_of") or datetime.now().strftime("%Y-%m-%d"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", help="As-of date in YYYY-MM-DD. Defaults to calibration context as_of.")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_CONTEXT_DIR)
    parser.add_argument("--agent-input-dir", type=Path, default=DEFAULT_AGENT_INPUT_DIR)
    parser.add_argument("--prompt-output", type=Path, default=DEFAULT_PROMPT_PATH)
    args = parser.parse_args()

    as_of = infer_as_of(args.as_of)
    contexts = build_contexts(as_of)
    full_paths = write_contexts(contexts, args.output_dir)
    agent_input_paths = write_agent_card_inputs(contexts, args.agent_input_dir)
    write_prompt_jsonl(contexts, agent_input_paths, full_paths, args.prompt_output, as_of)

    print(f"wrote {len(full_paths)} factor contexts to {args.output_dir}")
    print(f"wrote {len(agent_input_paths)} compact agent-card inputs to {args.agent_input_dir}")
    print(f"wrote prompt JSONL to {args.prompt_output}")
    for slug, path in agent_input_paths.items():
        print(f"{slug}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
