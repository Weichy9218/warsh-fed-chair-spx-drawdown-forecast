#!/usr/bin/env python3
"""Build bounded capital-flow source-scout prompts for Woshi galaxy runs.

Core responsibility: generate source-ledger tasks that feed factor-card workers
without producing factor scores, model weights, or final drawdown forecasts.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "data" / "questions" / "woshi-capital-flow-source-scout-prompts.jsonl"

COMMON_OUTPUT_KEYS = [
    "schema_version",
    "module",
    "as_of",
    "scout_type",
    "handoff_to_factor_cards",
    "source_ledger",
    "extraction_plan",
    "credibility_rules",
    "implication_for_capital_flows",
    "missing_data",
    "do_not_use",
]

SOURCE_ENTRY_KEYS = [
    "ledger_id",
    "source_name",
    "source_url_or_path",
    "url_or_doc",
    "publisher",
    "publication_date",
    "observation_date",
    "source_type",
    "source_priority",
    "metric_family",
    "metric_name",
    "numeric_value",
    "unit",
    "value_or_claim",
    "capital_flow_axis",
    "linked_factor_ids",
    "direction_for_drawdown_risk",
    "why_relevant",
    "access_status",
    "confidence",
    "caveat",
]

SCOUT_SPECS = [
    {
        "module": "capital_flow_treasury_demand",
        "scout_type": "treasury_demand",
        "title": "Treasury/refunding/foreign-demand capital-flow ledger",
        "description": "Capital-flow source scout for Treasury supply, auction demand, TIC/foreign demand, and term-premium pressure.",
        "linked_factor_ids": ["F1_rates_liquidity", "F6_credit_financial_stability", "F8_fiscal_geo_structural_regime"],
        "metric_families": [
            "Treasury refunding/coupon sizes",
            "auction tails, bid-to-cover, direct/indirect/dealer demand",
            "foreign official/private Treasury demand and TIC flows",
            "term-premium narratives and duration absorption",
        ],
        "preferred_sources": [
            "U.S. Treasury quarterly refunding and auction result PDFs",
            "TreasuryDirect",
            "Treasury TIC releases",
            "Federal Reserve or primary dealer survey sources",
            "major wire/source documents only when primary data are not enough",
        ],
        "focus": (
            "whether U.S. debt supply is absorbing risk capital, whether foreign/private demand is still "
            "supporting duration, and whether auction quality can transmit into equity multiple pressure"
        ),
    },
    {
        "module": "capital_flow_policy_path",
        "scout_type": "policy_path",
        "title": "Policy-path and rate-repricing capital-flow ledger",
        "description": "Capital-flow source scout for OIS/fed-funds path, rates volatility, and policy repricing velocity.",
        "linked_factor_ids": ["F1_rates_liquidity", "F5_warsh_policy_reaction", "F7_positioning_options_technicals"],
        "metric_families": [
            "CME/FedWatch or exchange-implied cuts/no-cuts path",
            "OIS/SOFR/fed-funds futures path where accessible",
            "2Y/10Y/30Y repricing and real-rate expectations",
            "MOVE/rates-vol and policy-surprise transmission",
        ],
        "preferred_sources": [
            "CME FedWatch or CME rates materials",
            "FRED/Federal Reserve H.15 rates",
            "CBOE/ICE rates-vol sources when accessible",
            "primary dealer survey or official Fed materials",
        ],
        "focus": (
            "how much policy repricing is already priced and how fast Warsh-related communication "
            "or Fed-put repricing could move marginal capital across cash, duration, and equities"
        ),
    },
    {
        "module": "capital_flow_ai_payback",
        "scout_type": "ai_payback",
        "title": "AI payback and semiconductor revisions capital-flow ledger",
        "description": "Capital-flow source scout for AI capex payback, cloud revenue, semis revisions, and concentration.",
        "linked_factor_ids": ["F3_equity_valuation_market_structure", "F4_ai_bubble_productivity", "F2_macro_growth_inflation"],
        "metric_families": [
            "hyperscaler AI capex and free-cash-flow coverage",
            "cloud revenue growth, backlog, and AI revenue disclosure",
            "semiconductor realized earnings and EPS revisions",
            "AI basket valuation, index concentration, and power/data-center constraints",
        ],
        "preferred_sources": [
            "company 10-Q/10-K/earnings releases and official IR pages",
            "SEC companyfacts/local SEC extraction",
            "SSGA/SPY holdings and S&P/index concentration sources",
            "FactSet/earnings sources already present in local pack",
        ],
        "focus": (
            "whether capital is flowing into productive AI earnings or crowded long-duration exposure, "
            "and what evidence would flip AI from support to drawdown amplifier"
        ),
    },
    {
        "module": "capital_flow_global_shock",
        "scout_type": "global_shock",
        "title": "Global shock, dollar, oil, tariffs, and funding capital-flow ledger",
        "description": "Capital-flow source scout for global shock, oil, dollar, tariffs, geopolitics, and funding risk.",
        "linked_factor_ids": ["F8_fiscal_geo_structural_regime", "F2_macro_growth_inflation", "F6_credit_financial_stability"],
        "metric_families": [
            "broad dollar/DXY proxy and cross-border risk appetite",
            "oil and geopolitical shock channels",
            "tariff and trade-policy shock channels",
            "dollar funding, FX basis, swap lines, and money-market/funding stress",
        ],
        "preferred_sources": [
            "FRED/Federal Reserve official dollar and funding series",
            "EIA oil and official energy outlooks",
            "Treasury/TIC releases",
            "Federal Register/USTR tariff notices",
            "Fed Financial Stability Report or H.4.1/NY Fed sources",
        ],
        "focus": (
            "whether global capital would rotate away from U.S. equities or toward dollar/Treasury collateral "
            "under a Warsh transition and external shock environment"
        ),
    },
    {
        "module": "capital_flow_options_positioning",
        "scout_type": "options_positioning",
        "title": "Options, positioning, ETF-flow, and technical capital-flow ledger",
        "description": "Capital-flow source scout for SPX options surface, dealer/CTA/HF positioning, ETF flows, margin, and technical breadth.",
        "linked_factor_ids": ["F7_positioning_options_technicals", "F3_equity_valuation_market_structure", "F4_ai_bubble_productivity"],
        "metric_families": [
            "SPX 6M implied volatility, skew, put-cost, and VIX term structure",
            "dealer gamma, CTA/HF exposure, margin debt, and forced-selling risk",
            "ETF flows into SPY/QQQ/RSP/sector ETFs and money-market funds",
            "breadth/momentum and leadership unwind channels",
        ],
        "preferred_sources": [
            "CBOE/VIX official pages or exchange materials",
            "FINRA margin data",
            "ICI ETF/money-market flow data",
            "public fund sponsor flow/holdings pages",
            "major wire/source documents for positioning only when primary data are unavailable",
        ],
        "focus": (
            "whether calm volatility hides crowded positioning or convex hedging needs that could turn "
            "a valuation digestion into fast deleveraging"
        ),
    },
]


def build_question(spec: dict[str, Any], as_of: str) -> str:
    output_keys = ", ".join(COMMON_OUTPUT_KEYS)
    source_keys = ", ".join(SOURCE_ENTRY_KEYS)
    linked = ", ".join(spec["linked_factor_ids"])
    metric_families = "; ".join(spec["metric_families"])
    preferred_sources = "; ".join(spec["preferred_sources"])
    return (
        "You are a bounded source-scout worker for the Warsh 6M SPX drawdown forecast system. "
        f"Scout type: {spec['title']}. As-of date: {as_of} Asia/Shanghai. "
        "The input JSONL rows are already decomposed subtasks, but this row is still your core task. "
        "You may use subagents for independent source-family checks or access escalation; merge their findings yourself into one source ledger. "
        "Use parallel tool calls for independent source families when available. "
        "Your job is not to score factors and not to forecast SPX. "
        f"Build an auditable source ledger for {spec['focus']}. "
        f"Metric families to cover: {metric_families}. "
        f"Preferred sources: {preferred_sources}. "
        f"Handoff factor cards: {linked}. "
        "Return exactly one JSON object. "
        f"Top-level keys must be: {output_keys}. "
        f"source_ledger must be an array of objects with fields: {source_keys}. "
        "schema_version must be woshi_capital_flow_source_ledger_v1. "
        "module must be the canonical module id, not a dated suffix. "
        "capital_flow_axis must be one of flow_quantity, flow_direction, flow_velocity. "
        "linked_factor_ids must use the exact handoff factor ids. "
        "source_url_or_path should be the direct URL/path used for audit; keep url_or_doc as a compatibility alias if useful. "
        "Separate publication_date from observation_date whenever possible. "
        "Use access_status values such as accessed_primary, accessed_secondary, search_summary_only, blocked, or not_found. "
        "Do not output factor_score, weighted_contribution, model weights, final drawdown quantiles, scenario probabilities, or investment advice. "
        "Social-media screenshots may only be hypothesis seeds and must not be source of truth."
    )


def build_rows(as_of: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for spec in SCOUT_SPECS:
        task_id = f"woshi-capital-flow-{spec['module'].removeprefix('capital_flow_').replace('_', '-')}-{as_of}-v2"
        rows.append(
            {
                "task_id": task_id,
                "task_question": build_question(spec, as_of),
                "task_description": spec["description"],
                "metadata": {
                    "case_id": "woshi_fed_chair",
                    "schema_version": "woshi_capital_flow_source_ledger_v1",
                    "prompt_kind": "capital_flow_source_scout_v2",
                    "module": spec["module"],
                    "scout_type": spec["scout_type"],
                    "linked_factor_ids": spec["linked_factor_ids"],
                    "as_of_cutoff": f"{as_of} Asia/Shanghai",
                },
            }
        )
    return rows


def infer_as_of(explicit: str | None) -> str:
    if explicit:
        return explicit
    calibration_path = ROOT / "data" / "generated" / "woshi_calibration_context.json"
    if calibration_path.exists():
        try:
            calibration = json.loads(calibration_path.read_text(encoding="utf-8"))
            if calibration.get("as_of"):
                return str(calibration["as_of"])
        except json.JSONDecodeError:
            pass
    return datetime.now().strftime("%Y-%m-%d")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", help="As-of date in YYYY-MM-DD. Defaults to calibration context as_of.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    as_of = infer_as_of(args.as_of)
    rows = build_rows(as_of)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps({"output": str(args.output), "rows": len(rows), "as_of": as_of}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
