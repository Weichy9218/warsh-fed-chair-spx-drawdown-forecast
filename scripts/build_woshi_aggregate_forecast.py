#!/usr/bin/env python3
"""Build the Woshi factor-agent drawdown forecast artifact.

Core responsibility: combine bounded factor-agent cards, local market data,
historical drawdown priors, and model-supervisor aggregation rules into one
reproducible 6-month SPX drawdown distribution. LLM/galaxy outputs guide the
factor posterior and aggregation diagnostics; final probabilities remain
deterministic and auditable.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

MODEL_WEIGHTS = {
    "historical_prior": 0.25,
    "factor_weighted_conditional": 0.55,
    "market_implied": 0.20,
}

FACTOR_SPECS = [
    {
        "id": "F1_rates_liquidity",
        "label": "Rates & Liquidity",
        "weight": 18,
        "source_modules": ["F1_rates_liquidity"],
        "raw_indicators": "DFF, DGS2, DGS10, DFII10, breakevens, WALCL, WRESBAL, RRPONTSYD, WTREGEN, TLT/IEF",
    },
    {
        "id": "F2_macro_growth_inflation",
        "label": "Macro Growth & Inflation",
        "weight": 15,
        "source_modules": ["F2_macro_growth_inflation"],
        "raw_indicators": "EPS growth/revisions, inflation compensation, oil/tariff gaps, labor/macro gaps",
    },
    {
        "id": "F3_equity_valuation_market_structure",
        "label": "Equity Valuation & Market Structure",
        "weight": 15,
        "source_modules": ["F3_equity_valuation_market_structure"],
        "raw_indicators": "forward P/E, CAPE gap, ERP proxy gap, RSP/SPY, QQQ/SPY, top-10/Mag7 gaps",
    },
    {
        "id": "F4_ai_bubble_productivity",
        "label": "AI Bubble / Productivity",
        "weight": 12,
        "source_modules": ["F4_ai_bubble_productivity"],
        "raw_indicators": "AI concentration, hyperscaler capex/OCF, cloud revenue, semis/EPS revisions",
    },
    {
        "id": "F5_warsh_policy_reaction",
        "label": "Warsh Policy Reaction Function",
        "weight": 12,
        "source_modules": ["F5_warsh_policy_reaction"],
        "raw_indicators": "Warsh policy corpus, Fed put, QT/balance-sheet stance, independence and communication risk",
    },
    {
        "id": "F6_credit_financial_stability",
        "label": "Credit & Financial Stability",
        "weight": 10,
        "source_modules": ["F6_credit_financial_stability"],
        "raw_indicators": "HY OAS, IG OAS, NFCI, HYG/LQD, funding stress gaps",
    },
    {
        "id": "F7_positioning_options_technicals",
        "label": "Positioning / Options / Technicals",
        "weight": 8,
        "source_modules": ["F7_positioning_options_technicals"],
        "raw_indicators": "VIX, VIX-VXV, VIX futures/skew gaps, RSP/SPY breadth, dealer-gamma gap",
    },
    {
        "id": "F8_fiscal_geo_structural_regime",
        "label": "Fiscal / Geopolitical / U.S. Structural Regime",
        "weight": 10,
        "source_modules": ["F8_fiscal_geo_structural_regime"],
        "raw_indicators": "Treasury supply/auction gaps, oil, DXY, tariffs, geopolitics, Fed independence risk",
    },
]

CANONICAL_CARD_BY_PREFIX = {
    "F1": "F1_rates_liquidity",
    "F2": "F2_macro_growth_inflation",
    "F3": "F3_equity_valuation_market_structure",
    "F4": "F4_ai_bubble_productivity",
    "F5": "F5_warsh_policy_reaction",
    "F6": "F6_credit_financial_stability",
    "F7": "F7_positioning_options_technicals",
    "F8": "F8_fiscal_geo_structural_regime",
}

CONFIDENCE_MULTIPLIER = {"low": 0.65, "medium": 1.0, "high": 1.2}
TRIGGER_MULTIPLIER = {"inactive": 0.85, "watch": 1.0, "active": 1.2}
QUANTILES = {"q05": 0.05, "q10": 0.10, "q25": 0.25, "q50": 0.50, "q75": 0.75, "q90": 0.90, "q95": 0.95}
THRESHOLDS = {"P_le_neg5": -5.0, "P_le_neg10": -10.0, "P_le_neg15": -15.0, "P_le_neg20": -20.0, "P_le_neg30": -30.0}

CAPITAL_FLOW_LAYER_WEIGHTS = {
    "flow_quantity": {
        "label": "流量",
        "factor_weights": {
            "F1_rates_liquidity": 0.35,
            "F2_macro_growth_inflation": 0.20,
            "F6_credit_financial_stability": 0.30,
            "F8_fiscal_geo_structural_regime": 0.15,
        },
        "interpretation": "marginal risk-bearing liquidity and cash-flow capacity",
    },
    "flow_direction": {
        "label": "流向",
        "factor_weights": {
            "F3_equity_valuation_market_structure": 0.35,
            "F4_ai_bubble_productivity": 0.30,
            "F8_fiscal_geo_structural_regime": 0.20,
            "F2_macro_growth_inflation": 0.15,
        },
        "interpretation": "where marginal capital is clustering or exiting",
    },
    "flow_velocity": {
        "label": "流速",
        "factor_weights": {
            "F5_warsh_policy_reaction": 0.30,
            "F7_positioning_options_technicals": 0.25,
            "F1_rates_liquidity": 0.20,
            "F6_credit_financial_stability": 0.15,
            "F8_fiscal_geo_structural_regime": 0.10,
        },
        "interpretation": "how fast repricing can propagate into forced drawdown",
    },
}

SCENARIO_TEMPLATES = [
    {
        "scenario": "Soft landing + AI productivity",
        "base_probability": 0.27,
        "expected_DD_entry_6m": -4.0,
        "expected_MDD_path_6m": -8.0,
        "NDX_DD_6m": -6.0,
        "key_assumptions": "inflation cools, earnings broaden, AI revenue validates capex",
        "rates_move": "2Y/10Y stable to lower",
        "credit_move": "HY OAS stable/tighter",
        "trigger": "core inflation and labor cool without EPS downgrades",
        "early_warning_indicator": "RSP/SPY stabilizes; HY OAS remains below 350bp",
        "sensitivity": -0.08,
    },
    {
        "scenario": "Sticky inflation / higher for longer",
        "base_probability": 0.19,
        "expected_DD_entry_6m": -11.0,
        "expected_MDD_path_6m": -15.0,
        "NDX_DD_6m": -14.0,
        "key_assumptions": "front-end reprices fewer cuts while long real yields stay high",
        "rates_move": "2Y and real yields rise",
        "credit_move": "credit still orderly",
        "trigger": "CPI/PCE surprise higher or Fed path reprices hawkish",
        "early_warning_indicator": "DFII10 > 2.25% or DGS2 +50bp in one month",
        "sensitivity": 0.03,
    },
    {
        "scenario": "Bond-market tightening / fiscal dominance",
        "base_probability": 0.15,
        "expected_DD_entry_6m": -15.0,
        "expected_MDD_path_6m": -20.0,
        "NDX_DD_6m": -18.0,
        "key_assumptions": "Treasury supply/term premium pushes 10Y/30Y higher despite policy easing hopes",
        "rates_move": "bear steepening; 10Y/30Y up",
        "credit_move": "IG/HY widen modestly",
        "trigger": "poor auctions, term-premium shock, TGA/reserve drain",
        "early_warning_indicator": "DGS10 +50bp with SPX multiple compression",
        "sensitivity": 0.05,
    },
    {
        "scenario": "AI bubble deflation",
        "base_probability": 0.17,
        "expected_DD_entry_6m": -18.0,
        "expected_MDD_path_6m": -24.0,
        "NDX_DD_6m": -28.0,
        "key_assumptions": "AI capex payback questioned; breadth remains weak; mega-cap leadership rolls over",
        "rates_move": "rates may fall after equity stress",
        "credit_move": "credit initially contained, then widens if capex financing stress appears",
        "trigger": "hyperscaler capex/OCF deterioration or semis EPS revision break",
        "early_warning_indicator": "QQQ/SPY turns down while RSP/SPY stays weak",
        "sensitivity": 0.06,
    },
    {
        "scenario": "Fed credibility / independence shock",
        "base_probability": 0.10,
        "expected_DD_entry_6m": -14.0,
        "expected_MDD_path_6m": -19.0,
        "NDX_DD_6m": -16.0,
        "key_assumptions": "Warsh communication or political coordination raises term-premium / independence concerns",
        "rates_move": "long-end up; breakevens/gold/USD signals mixed",
        "credit_move": "risk premia widen",
        "trigger": "market questions Fed reaction function or Fed put",
        "early_warning_indicator": "long yields rise on dovish policy headlines",
        "sensitivity": 0.03,
    },
    {
        "scenario": "Growth shock / credit event",
        "base_probability": 0.12,
        "expected_DD_entry_6m": -24.0,
        "expected_MDD_path_6m": -30.0,
        "NDX_DD_6m": -30.0,
        "key_assumptions": "earnings and credit reprice together; Fed easing arrives after risk assets fall",
        "rates_move": "2Y lower; curve bull steepens",
        "credit_move": "HY OAS > 500bp; bank/CRE stress",
        "trigger": "payroll/claims deterioration plus HY OAS widening",
        "early_warning_indicator": "HY OAS +75bp in 30d or NFCI above zero",
        "sensitivity": 0.06,
    },
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: object) -> None:
    ensure_dir(path.parent)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_json_if_exists(path: Path) -> Any:
    if not path.exists():
        return {}
    return read_json(path)


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def parse_float(value: Any) -> float | None:
    if value in (None, "", "NA", ".", "nan"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def percentile(values: list[float], probability: float) -> float:
    if not values:
        raise ValueError("empty percentile input")
    ordered = sorted(values)
    position = (len(ordered) - 1) * probability
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def round_float(value: float, digits: int = 3) -> float:
    return round(value, digits)


def as_repo_path(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path.resolve())


def latest_value(snapshot: dict[str, Any], key: str) -> float | None:
    item = snapshot.get(key)
    if isinstance(item, dict):
        return parse_float(item.get("value"))
    return None


def latest_date(snapshot: dict[str, Any], key: str) -> str:
    item = snapshot.get(key)
    return str(item.get("date", "")) if isinstance(item, dict) else ""


def feature_map(rows: list[dict[str, str]]) -> dict[str, dict[str, Any]]:
    mapped: dict[str, dict[str, Any]] = {}
    for row in rows:
        row = dict(row)
        row["value_num"] = parse_float(row.get("value"))
        row["change_1m_num"] = parse_float(row.get("change_1m"))
        row["change_3m_num"] = parse_float(row.get("change_3m"))
        mapped[str(row.get("feature_id", ""))] = row
    return mapped


def indicator_map(rows: list[dict[str, str]]) -> dict[str, dict[str, Any]]:
    mapped: dict[str, dict[str, Any]] = {}
    for row in rows:
        row = dict(row)
        row["value_num"] = parse_float(row.get("value"))
        row["change_20_obs_pct_num"] = parse_float(row.get("change_20_obs_pct"))
        mapped[str(row.get("item_id", ""))] = row
    return mapped


def feature_value(features: dict[str, dict[str, Any]], feature_id: str, field: str = "value_num") -> float | None:
    value = features.get(feature_id, {}).get(field)
    return value if isinstance(value, float) else None


def load_cards(cards_dir: Path) -> tuple[dict[str, dict[str, Any]], list[str]]:
    cards: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    for path in sorted(cards_dir.glob("*.json")):
        if path.name == "manifest.json":
            continue
        try:
            card = read_json(path)
        except json.JSONDecodeError as exc:
            warnings.append(f"unparseable card {path}: {exc}")
            continue
        if not isinstance(card, dict):
            warnings.append(f"card is not object: {path}")
            continue
        module = str(card.get("module") or path.stem)
        if module not in CANONICAL_CARD_BY_PREFIX.values():
            for prefix, canonical in CANONICAL_CARD_BY_PREFIX.items():
                if module.startswith(prefix):
                    module = canonical
                    break
        if module not in CANONICAL_CARD_BY_PREFIX.values():
            warnings.append(f"ignored non-canonical factor card {module} from {path}")
            continue
        cards[module] = card
    return cards, warnings


def normalize_card_score(card: dict[str, Any] | None) -> tuple[float, str, str]:
    if not card:
        return 0.0, "low", "inactive"
    try:
        score = float(card.get("factor_score", 0))
    except (TypeError, ValueError):
        score = 0.0
    score = max(-2.0, min(2.0, score))
    confidence = str(card.get("confidence") or "low").lower()
    if confidence == "med":
        confidence = "medium"
    if confidence not in CONFIDENCE_MULTIPLIER:
        confidence = "low"
    trigger = card.get("trigger_status", "inactive")
    if isinstance(trigger, list):
        trigger = trigger[0] if trigger else "inactive"
    trigger = str(trigger or "inactive").lower()
    if trigger in {"not_triggered", "na", "n/a"}:
        trigger = "inactive"
    if trigger == "triggered":
        trigger = "active"
    if trigger not in TRIGGER_MULTIPLIER:
        trigger = "inactive"
    return score, confidence, trigger


def score_from_cards(cards: dict[str, dict[str, Any]], modules: list[str], scale: float = 1.0) -> tuple[float, str, str]:
    scores: list[float] = []
    confidences: list[str] = []
    triggers: list[str] = []
    for module in modules:
        score, confidence, trigger = normalize_card_score(cards.get(module))
        if module in cards:
            scores.append(score)
            confidences.append(confidence)
            triggers.append(trigger)
    if not scores:
        return 0.0, "low", "inactive"
    score = sum(scores) / len(scores)
    if scale != 1.0:
        score *= scale
    confidence_rank = {"low": 0, "medium": 1, "high": 2}
    confidence = sorted(confidences, key=lambda x: confidence_rank.get(x, 0))[len(confidences) // 2]
    trigger = "active" if "active" in triggers else "watch" if "watch" in triggers else "inactive"
    return max(-2.0, min(2.0, score)), confidence, trigger


def compute_factor_scorecard(
    cards: dict[str, dict[str, Any]],
    calibration: dict[str, Any],
    features: dict[str, dict[str, Any]],
    wind_indicators: dict[str, dict[str, Any]],
    spy_concentration: dict[str, float],
    sec_ai_rows: list[dict[str, str]],
) -> list[dict[str, Any]]:
    snapshot = calibration.get("current_market_snapshot", {})
    rows: list[dict[str, Any]] = []

    def as_text(value: Any) -> str:
        if value in (None, ""):
            return ""
        if isinstance(value, str):
            return value
        return json.dumps(value, ensure_ascii=False)

    def summarize_card_evidence(card: dict[str, Any]) -> str:
        evidence = card.get("evidence")
        if not isinstance(evidence, list):
            return as_text(evidence)
        claims: list[str] = []
        for item in evidence[:4]:
            if not isinstance(item, dict):
                continue
            claim = as_text(item.get("claim")).strip()
            value = as_text(item.get("value")).strip()
            source = as_text(item.get("source")).strip()
            if value:
                claim = f"{claim} ({value})" if claim else value
            if source:
                claim = f"{claim} [{source}]" if claim else source
            if claim:
                claims.append(claim)
        return "; ".join(claims)

    def add(spec: dict[str, Any], score: float, confidence: str, trigger: str, latest_signal: str, evidence: str, change: str) -> None:
        raw_indicators = spec["raw_indicators"]
        card = cards.get(spec["id"])
        if card:
            card_score, card_confidence, card_trigger = normalize_card_score(card)
            card_evidence = summarize_card_evidence(card)
            score = card_score
            confidence = card_confidence
            trigger = card_trigger
            raw_indicators = as_text(card.get("raw_indicators")) or raw_indicators
            latest_signal = as_text(card.get("latest_signal")) or latest_signal
            if card_evidence and evidence:
                evidence = f"{evidence} Prior collected-card evidence: {card_evidence}"
            else:
                evidence = card_evidence or evidence
            change = as_text(card.get("what_would_change_this_score")) or change
        weighted = float(spec["weight"]) * score / 100.0
        rows.append(
            {
                "factor_id": spec["id"],
                "factor": spec["label"],
                "weight": spec["weight"],
                "raw_indicators": raw_indicators,
                "latest_signal": latest_signal,
                "score": round_float(score, 2),
                "weighted_contribution": round_float(weighted, 4),
                "confidence": confidence,
                "trigger_status": trigger,
                "evidence": evidence,
                "what_would_change_this_score": change,
            }
        )

    dgs10 = feature_value(features, "DGS10_level")
    dgs10_3m = feature_value(features, "DGS10_level", "change_3m_num")
    real_yield = feature_value(features, "DFII10_level")
    real_3m = feature_value(features, "DFII10_level", "change_3m_num")
    reserves_1m = feature_value(features, "WRESBAL_level", "change_1m_num")
    tga_1m = feature_value(features, "WTREGEN_level", "change_1m_num")
    rates_score = 1.0
    if real_yield and real_yield >= 2.1:
        rates_score += 0.4
    if dgs10_3m and dgs10_3m >= 0.5:
        rates_score += 0.4
    if real_3m and real_3m < 0:
        rates_score -= 0.3
    if reserves_1m and tga_1m and reserves_1m < -50000 and tga_1m > 100000:
        rates_score += 0.4
    add(
        FACTOR_SPECS[0],
        max(-2.0, min(2.0, rates_score)),
        "medium",
        "watch" if rates_score >= 0.8 else "inactive",
        f"10Y {dgs10:.2f}% (+{dgs10_3m:.2f}pp/3m), 10Y real {real_yield:.2f}% (+{real_3m:.2f}pp/3m), reserves 1m {reserves_1m:.0f}mm, TGA 1m {tga_1m:.0f}mm.",
        "FRED rates/liquidity show restrictive real yields and rising long rates; liquidity is not in acute drain mode.",
        "Score falls if real yields/10Y decline and reserve balances rise; rises if 10Y/30Y bear-steepen or MOVE/funding stress jumps.",
    )

    eps_growth = latest_value(snapshot, "cy2026_eps_growth_pct")
    breakeven = feature_value(features, "T10YIE_level")
    macro_score = 0.5
    if eps_growth and eps_growth >= 15:
        macro_score -= 0.4
    if breakeven and breakeven >= 2.45:
        macro_score += 0.4
    card_macro, macro_conf, macro_trigger = score_from_cards(cards, ["F2_valuation_earnings", "F8_exogenous_shock"], scale=0.35)
    macro_score += card_macro
    add(
        FACTOR_SPECS[1],
        max(-2.0, min(2.0, macro_score)),
        macro_conf,
        "watch" if macro_score >= 0.6 else macro_trigger,
        f"CY2026 EPS growth {eps_growth:.1f}%, 10Y breakeven {breakeven:.2f}%; CPI/PCE/labor surprises not locally complete.",
        "Strong earnings expectations offset some macro risk; inflation compensation and tariff/oil gaps keep the regime from low-risk.",
        "Score falls with clean disinflation and stable payrolls; rises on stagflation data or broad EPS revision downgrades.",
    )

    forward_pe = latest_value(snapshot, "forward_12m_pe")
    pe5 = latest_value(snapshot, "forward_12m_pe_5y_avg")
    rsp = wind_indicators.get("equal_weight_vs_cap_weight_proxy", {}).get("change_20_obs_pct_num")
    qqq = wind_indicators.get("growth_vs_sp500_proxy", {}).get("change_20_obs_pct_num")
    top10_weight = spy_concentration.get("top_10_weight_pct")
    mag7_weight = spy_concentration.get("mag7_weight_pct")
    valuation_score = 1.0
    if forward_pe and pe5 and forward_pe > pe5:
        valuation_score += 0.5
    if isinstance(rsp, float) and rsp < -4:
        valuation_score += 0.5
    if isinstance(qqq, float) and qqq > 5:
        valuation_score += 0.2
    if top10_weight is not None and top10_weight > 35:
        valuation_score += 0.2
    add(
        FACTOR_SPECS[2],
        max(-2.0, min(2.0, valuation_score)),
        "medium",
        "watch",
        f"forward P/E {forward_pe:.1f}x vs 5y avg {pe5:.1f}x; RSP/SPY 20 obs {rsp:.1f}%, QQQ/SPY {qqq:.1f}%, SPY top-10 {top10_weight or 0:.1f}%.",
        "Valuation is above recent norms, breadth is weak, and public SPY holdings show high top-10 concentration.",
        "Score falls if breadth broadens and earnings revisions rise; rises if real yields stay high while mega-cap breadth narrows further.",
    )

    capex_ratios = [
        parse_float(row.get("value_usd"))
        for row in sec_ai_rows
        if row.get("metric") == "capex_to_operating_cash_flow"
    ]
    capex_ratios = [value for value in capex_ratios if value is not None]
    median_capex_ratio = sorted(capex_ratios)[len(capex_ratios) // 2] if capex_ratios else None
    capex_summary = ", ".join(
        f"{row['ticker']} {parse_float(row.get('value_usd')):.2f}x"
        for row in sec_ai_rows
        if row.get("metric") == "capex_to_operating_cash_flow" and parse_float(row.get("value_usd")) is not None
    )
    ai_score = 1.0
    if isinstance(qqq, float) and qqq > 5:
        ai_score += 0.3
    if isinstance(rsp, float) and rsp < -4:
        ai_score += 0.3
    if mag7_weight is not None and mag7_weight > 30:
        ai_score += 0.3
    if median_capex_ratio is not None and median_capex_ratio > 0.5:
        ai_score += 0.2
    card_ai, ai_conf, ai_trigger = score_from_cards(cards, ["F6_market_structure_ai"], scale=0.3)
    ai_score += max(0, card_ai)
    add(
        FACTOR_SPECS[3],
        max(-2.0, min(2.0, ai_score)),
        "medium" if sec_ai_rows else ai_conf,
        "watch" if ai_score >= 1 else ai_trigger,
        f"QQQ/SPY +{qqq:.1f}% and XLK/SPY +{wind_indicators.get('technology_sector_vs_sp500_proxy', {}).get('change_20_obs_pct_num'):.1f}% over 20 obs; RSP/SPY {rsp:.1f}%; SPY Mag7 {mag7_weight or 0:.1f}%; capex/OCF {capex_summary or 'NA'}.",
        "AI leadership is powerful and narrow; SEC companyfacts now gives a reproducible capex/OCF table for companies whose primary tags are available.",
        "Score falls if AI revenue/free-cash-flow evidence broadens; rises if capex/OCF deteriorates or semis EPS revisions roll over.",
    )

    warsh_card, warsh_conf, warsh_trigger = score_from_cards(cards, ["F7_warsh_reaction_function"], scale=0.8)
    warsh_score = max(0.5, warsh_card)
    warsh_status = calibration.get("warsh_official_status", {})
    warsh_status_text = warsh_status.get("status", "unresolved_no_official_t0") if isinstance(warsh_status, dict) else "unresolved_no_official_t0"
    current_chair = warsh_status.get("official_current_chair", "") if isinstance(warsh_status, dict) else ""
    add(
        FACTOR_SPECS[4],
        max(-2.0, min(2.0, warsh_score)),
        warsh_conf,
        "watch" if warsh_score >= 0.7 else warsh_trigger,
        f"Official-status ledger: {warsh_status_text}; current official chair page shows {current_chair or 'NA'}; T0 remains dynamic.",
        "Use official-status ledger plus reaction-function/market-expectation gap, not biography or news conflict. T0 is unresolved unless official evidence flips.",
        "Score falls if first communications stabilize path expectations and long yields; rises if dovish headlines steepen long rates or independence risk appears.",
    )

    hy = feature_value(features, "BAMLH0A0HYM2_level")
    hy_1m = feature_value(features, "BAMLH0A0HYM2_level", "change_1m_num")
    ig = feature_value(features, "BAMLC0A0CM_level")
    nfci = feature_value(features, "NFCI_level")
    credit_score = -1.0
    if hy and hy > 4.0:
        credit_score += 1.0
    if hy_1m and hy_1m > 0.75:
        credit_score += 1.0
    if nfci and nfci > 0:
        credit_score += 0.8
    add(
        FACTOR_SPECS[5],
        max(-2.0, min(2.0, credit_score)),
        "high",
        "inactive",
        f"HY OAS {hy:.2f}%, IG OAS {ig:.2f}%, NFCI {nfci:.3f}, HY 1m change {hy_1m:.2f}pp.",
        "Credit spreads and broad financial conditions are benign; this argues against immediate deleveraging tail.",
        "Score rises fast if HY OAS widens >75bp in 30d, NFCI turns positive, or bank/CRE/private-credit stress appears.",
    )

    vix = feature_value(features, "VIXCLS_level")
    vxv = feature_value(features, "VXVCLS_level")
    vix_curve = feature_value(features, "VIXCLS_minus_VXVCLS")
    options_score = 0.5
    if vix and vix < 18 and isinstance(rsp, float) and rsp < -4:
        options_score += 0.5
    if vix_curve and vix_curve > 0:
        options_score += 0.8
    add(
        FACTOR_SPECS[6],
        max(-2.0, min(2.0, options_score)),
        "low",
        "watch" if options_score >= 1 else "inactive",
        f"VIX {vix:.2f}, VXV {vxv:.2f}, VIX-VXV {vix_curve:.2f}; true SPX 6M skew/dealer-gamma missing.",
        "Spot vol is not stressed, but low-ish VIX with weak breadth and missing 6M option surface limits comfort.",
        "Score falls if VIX rises with deleveraging already done or protection is ample; rises with negative gamma/skew spike/technical break.",
    )

    exo_card, exo_conf, exo_trigger = score_from_cards(cards, ["F8_exogenous_shock"], scale=0.7)
    fiscal_score = max(0.5, exo_card)
    add(
        FACTOR_SPECS[7],
        max(-2.0, min(2.0, fiscal_score)),
        exo_conf,
        "watch" if fiscal_score >= 0.6 else exo_trigger,
        "Fiscal/auction/oil/DXY/geopolitical ledgers are incomplete; local evidence flags them as tail modifiers rather than active full shock.",
        "Structural regime risk matters because it can weaken the normal Fed rescue channel, but current local data do not prove a live dollar/funding shock.",
        "Score falls with oil/geopolitical de-escalation and stable long-end auctions; rises with oil/tariff/funding or dollar-reserve stress.",
    )
    return rows


def risk_score(scorecard: list[dict[str, Any]]) -> float:
    return sum(float(row["weighted_contribution"]) for row in scorecard)


def risk_regime(score: float) -> str:
    if score < -0.5:
        return "Low-risk regime"
    if score <= 0.5:
        return "Normal regime"
    if score <= 1.1:
        return "Elevated-risk regime"
    return "Tail-risk regime"


def capital_flow_regime(score: float) -> str:
    if score <= -0.5:
        return "supportive"
    if score < 0.25:
        return "balanced"
    if score < 0.75:
        return "strained"
    return "fragile"


def factor_by_id(scorecard: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(row.get("factor_id", "")): row for row in scorecard}


def weighted_axis_score(scorecard_map: dict[str, dict[str, Any]], weights: dict[str, float]) -> float:
    total_weight = sum(weights.values())
    if total_weight <= 0:
        return 0.0
    score = 0.0
    for factor_id, weight in weights.items():
        row = scorecard_map.get(factor_id, {})
        try:
            factor_score = float(row.get("score", 0.0))
        except (TypeError, ValueError):
            factor_score = 0.0
        score += weight * factor_score
    return round_float(score / total_weight, 3)


def capital_flow_framework(scorecard: list[dict[str, Any]]) -> dict[str, Any]:
    scorecard_map = factor_by_id(scorecard)
    axes: list[dict[str, Any]] = []
    for axis_id, spec in CAPITAL_FLOW_LAYER_WEIGHTS.items():
        axis_score = weighted_axis_score(scorecard_map, spec["factor_weights"])
        contributors = []
        for factor_id, weight in spec["factor_weights"].items():
            row = scorecard_map.get(factor_id, {})
            if not row:
                continue
            contributors.append(
                {
                    "factor_id": factor_id,
                    "factor": row.get("factor"),
                    "axis_weight": weight,
                    "factor_score": row.get("score"),
                    "trigger_status": row.get("trigger_status"),
                    "latest_signal": row.get("latest_signal"),
                }
            )
        axes.append(
            {
                "axis": axis_id,
                "label": spec["label"],
                "interpretation": spec["interpretation"],
                "score": axis_score,
                "regime": capital_flow_regime(axis_score),
                "contributors": contributors,
            }
        )

    scores = {row["axis"]: float(row["score"]) for row in axes}
    quantity = scores.get("flow_quantity", 0.0)
    direction = scores.get("flow_direction", 0.0)
    velocity = scores.get("flow_velocity", 0.0)
    if direction >= 1.0 and velocity >= 0.4 and quantity >= 0.2:
        thesis = "Capital is narrow and repricing can accelerate; base case should emphasize a valuation/AI-led drawdown rather than a broad soft-landing melt-up."
    elif direction >= 0.8 and quantity < 0.0:
        thesis = "Capital is narrow, but credit/liquidity capacity still caps the immediate crash tail."
    elif quantity >= 0.6 and velocity >= 0.6:
        thesis = "Liquidity and repricing speed are both stressed; tail-risk scenarios deserve heavier monitoring."
    else:
        thesis = "The dominant risk is directional concentration, while credit/liquidity conditions still limit crash probability."

    return {
        "schema_version": "woshi_capital_flow_framework_v1",
        "thesis": thesis,
        "axes": axes,
        "mapping": {
            "flow_quantity": "流量: amount of risk-bearing liquidity, credit capacity, and cash-flow support",
            "flow_direction": "流向: whether capital is broadening, clustering in AI/mega-cap, or rotating to cash/Treasuries/USD",
            "flow_velocity": "流速: speed and convexity of repricing through policy, options, positioning, and funding channels",
        },
        "nonlinear_rule": "Credit/funding is a gatekeeper: benign credit caps crash probability; widening credit turns flow_quantity and flow_velocity into a left-tail amplifier.",
    }


def distribution(values: list[float]) -> dict[str, float]:
    return {label: round_float(percentile(values, probability)) for label, probability in QUANTILES.items()}


def threshold_probabilities(values: list[float]) -> dict[str, float]:
    return {
        label: round_float(sum(1 for value in values if value <= threshold) / len(values), 4)
        for label, threshold in THRESHOLDS.items()
    }


def csv_value_map(rows: list[dict[str, str]], id_key: str, value_key: str = "value") -> dict[str, float]:
    mapped: dict[str, float] = {}
    for row in rows:
        key = row.get(id_key, "")
        value = parse_float(row.get(value_key))
        if key and value is not None:
            mapped[key] = value
    return mapped


def conditional_distribution_values(baseline: list[float], score: float) -> list[float]:
    shift = 3.0 * score
    tail_shift = 2.0 * max(score, 0)
    adjusted = []
    for value in baseline:
        tail_depth = max(0.0, (-value - 10.0) / 20.0)
        adjusted.append(min(0.0, value - shift - tail_shift * tail_depth))
    return adjusted


def market_implied_values(baseline: list[float], features: dict[str, dict[str, Any]], score: float) -> list[float]:
    vix = feature_value(features, "VIXCLS_level") or 18.0
    vix_curve = feature_value(features, "VIXCLS_minus_VXVCLS") or -2.0
    vol_scale = max(0.90, min(1.25, vix / 18.0))
    curve_shift = 1.2 if vix_curve > 0 else 0.7
    risk_shift = 0.4 * max(score, 0)
    adjusted = []
    for value in baseline:
        tail_depth = max(0.0, (-value - 15.0) / 20.0)
        adjusted.append(min(0.0, value * vol_scale - curve_shift - risk_shift * tail_depth))
    return adjusted


def weighted_mixture(samples: dict[str, list[float]]) -> list[float]:
    mixed: list[float] = []
    for key, weight in MODEL_WEIGHTS.items():
        repeat = int(round(weight * 100))
        mixed.extend(samples[key] * repeat)
    return mixed


def compute_scenarios(score: float) -> list[dict[str, Any]]:
    raw = []
    for template in SCENARIO_TEMPLATES:
        probability = max(0.02, float(template["base_probability"]) + float(template["sensitivity"]) * score)
        row = {key: value for key, value in template.items() if key not in {"base_probability", "sensitivity"}}
        row["probability_raw"] = probability
        raw.append(row)
    total = sum(float(row["probability_raw"]) for row in raw)
    for row in raw:
        row["probability"] = round_float(float(row.pop("probability_raw")) / total, 4)
    return raw


def monitoring_dashboard(
    features: dict[str, dict[str, Any]],
    calibration: dict[str, Any],
    wind_indicators: dict[str, dict[str, Any]],
    spy_concentration: dict[str, float],
    sec_ai_rows: list[dict[str, str]],
) -> list[dict[str, Any]]:
    snapshot = calibration.get("current_market_snapshot", {})

    def item(indicator: str, current: str, bullish: str, bearish: str, frequency: str, source: str, implication: str) -> dict[str, str]:
        return {
            "indicator": indicator,
            "current_value": current,
            "bullish_threshold": bullish,
            "bearish_threshold": bearish,
            "update_frequency": frequency,
            "source": source,
            "forecast_implication": implication,
        }

    return [
        item("Fed funds target / effective rate", f"DFF {feature_value(features, 'DFF_level'):.2f}%", "benign cuts with 10Y stable", "cuts priced while 10Y rises", "daily/FOMC", "FRED/Fed", "separates easing from term-premium stress"),
        item("10Y real yield", f"DFII10 {feature_value(features, 'DFII10_level'):.2f}%", "<1.75% and falling", ">2.25% or +40bp/3m", "daily", "FRED", "duration-equity valuation pressure"),
        item("HY OAS", f"{feature_value(features, 'BAMLH0A0HYM2_level'):.2f}%", "<3.5%", ">5% or +75bp/30d", "daily", "FRED ICE BofA", "distinguishes valuation pullback from credit event"),
        item("VIX / VIX curve", f"VIX {feature_value(features, 'VIXCLS_level'):.2f}; VIX-VXV {feature_value(features, 'VIXCLS_minus_VXVCLS'):.2f}", "moderate VIX after deleveraging", "backwardation or VIX >25", "daily", "FRED CBOE", "market-implied tail calibration"),
        item("RSP/SPY breadth", f"20 obs {wind_indicators.get('equal_weight_vs_cap_weight_proxy', {}).get('change_20_obs_pct_num'):.1f}%", ">0%", "<-8%", "daily", "Wind paid", "breadth and concentration fragility"),
        item("AI capex/OCF", f"{len([r for r in sec_ai_rows if r.get('metric') == 'capex_to_operating_cash_flow'])} SEC ratios; SPY Mag7 {spy_concentration.get('mag7_weight_pct', 0):.1f}%", "capex covered by FCF and revenue acceleration", "capex/OCF rises while cloud revenue slows", "quarterly", "SEC companyfacts / SSGA", "AI tail amplifier"),
        item("Oil / tariffs / geopolitics", "NA local oil/DXY ledger", "oil lower, tariff risk contained", "oil shock or tariff escalation", "daily/news", "FRED/EIA/Reuters", "stagflation and fiscal/geo tail overlay"),
        item("Warsh communications", "T0 dynamic; corpus incomplete", "stable independence and reaction-function signals", "long-end rises on dovish or political headlines", "event-driven", "Fed/White House/primary corpus", "Fed credibility / independence scenario"),
    ]


def directional_call(mean_dd: float, p_le_neg10: float, p_le_neg20: float, score: float) -> str:
    if p_le_neg20 >= 0.20 or score > 1.1:
        return "tail_risk_drawdown"
    if mean_dd <= -7.0 or p_le_neg10 >= 0.35 or score > 0.5:
        return "elevated_drawdown_risk"
    if mean_dd <= -4.0:
        return "ordinary_correction_risk"
    return "shallow_drawdown_risk"


def primary_mechanism(scorecard: list[dict[str, Any]], capital_flow: dict[str, Any]) -> str:
    positive = [row for row in scorecard if float(row.get("weighted_contribution", 0.0)) > 0]
    top = sorted(positive, key=lambda row: float(row.get("weighted_contribution", 0.0)), reverse=True)[:3]
    names = [str(row.get("factor")) for row in top]
    thesis = str(capital_flow.get("thesis") or "")
    if names:
        return f"{'; '.join(names)}. Capital-flow synthesis: {thesis}"
    return thesis or "No positive factor-agent pressure dominates the current run."


def factor_agent_model(
    scorecard: list[dict[str, Any]],
    cards: dict[str, dict[str, Any]],
    missing_cards: list[str],
) -> dict[str, Any]:
    factor_posteriors: list[dict[str, Any]] = []
    for row in scorecard:
        factor_id = str(row.get("factor_id"))
        card = cards.get(factor_id, {})
        factor_posteriors.append(
            {
                "factor_id": factor_id,
                "factor": row.get("factor"),
                "weight": row.get("weight"),
                "score": row.get("score"),
                "weighted_contribution": row.get("weighted_contribution"),
                "confidence": row.get("confidence"),
                "trigger_status": row.get("trigger_status"),
                "latest_signal": row.get("latest_signal"),
                "evidence_count": len(card.get("evidence", [])) if isinstance(card.get("evidence"), list) else 0,
                "missing_data_count": len(card.get("missing_data", [])) if isinstance(card.get("missing_data"), list) else 0,
                "source_ledger_ref_count": len(card.get("source_ledger_refs", [])) if isinstance(card.get("source_ledger_refs"), list) else 0,
                "role": "bounded posterior input; not a final forecast",
            }
        )

    confidence_rank = {"low": 0, "medium": 1, "high": 2}
    confidence_values = [str(row.get("confidence", "low")) for row in scorecard]
    min_confidence = min(confidence_values, key=lambda value: confidence_rank.get(value, 0)) if confidence_values else "low"
    active = [str(row.get("factor_id")) for row in scorecard if row.get("trigger_status") == "active"]
    watch = [str(row.get("factor_id")) for row in scorecard if row.get("trigger_status") == "watch"]

    return {
        "schema_version": "woshi_factor_agent_model_v3",
        "role": "Factor agents estimate bounded factor posteriors on a -2..+2 drawdown-risk scale. The aggregate model consumes those posteriors deterministically.",
        "factor_posteriors": factor_posteriors,
        "coverage": {
            "expected_factor_count": len(FACTOR_SPECS),
            "collected_factor_count": len(cards),
            "missing_cards": missing_cards,
            "minimum_factor_confidence": min_confidence,
            "active_triggers": active,
            "watch_triggers": watch,
        },
    }


def aggregation_guidance(
    scorecard: list[dict[str, Any]],
    capital_flow: dict[str, Any],
    capital_flow_manifest: dict[str, Any],
    missing_cards: list[str],
) -> dict[str, Any]:
    scorecard_map = factor_by_id(scorecard)
    f6_score = float(scorecard_map.get("F6_credit_financial_stability", {}).get("score", 0.0))
    f5_score = float(scorecard_map.get("F5_warsh_policy_reaction", {}).get("score", 0.0))
    f7_score = float(scorecard_map.get("F7_positioning_options_technicals", {}).get("score", 0.0))
    top_positive = sorted(scorecard, key=lambda row: float(row.get("weighted_contribution", 0.0)), reverse=True)[:3]
    top_negative = sorted(scorecard, key=lambda row: float(row.get("weighted_contribution", 0.0)))[:3]

    gatekeeper = "credit_brake"
    if f6_score >= 1.0:
        gatekeeper = "credit_accelerator"
    elif f6_score >= 0.0:
        gatekeeper = "credit_neutral"

    supervisor_notes = [
        "Keep final quantiles and threshold probabilities in deterministic code; use LLM outputs to guide factor evidence, diagnostics, and narrative only.",
        "Use capital-flow axes to explain why the same risk score maps to different mechanisms: quantity, direction, and velocity.",
        "Credit/funding is nonlinear: it caps crash language while benign and becomes an accelerator only if spreads/funding stress activate.",
    ]
    if f5_score <= 0.5:
        supervisor_notes.append("Warsh policy reaction remains conditional until official T0 or source-dated market repricing evidence arrives.")
    if f7_score < 1.0:
        supervisor_notes.append("Options/positioning is not strong enough to force a crash interpretation without credit/funding confirmation.")
    if missing_cards:
        supervisor_notes.append("Missing factor cards require diagnostic mode or --allow-missing-cards; do not present the run as complete research evidence.")

    return {
        "schema_version": "woshi_aggregation_guidance_v3",
        "llm_role": "model_supervisor_not_probability_writer",
        "allowed_llm_influence": [
            "propose factor score revisions with source-dated evidence",
            "flag double counting and stale evidence",
            "identify nonlinear gates and missing data severity",
            "write report narrative from fixed model outputs",
        ],
        "forbidden_llm_influence": [
            "overwrite final distribution quantiles",
            "change model weights without an explicit code/config edit",
            "resolve T0/P0 without official Federal Reserve or White House source",
            "invent prices, odds, citations, or metrics",
        ],
        "numeric_policy": {
            "model_weights": MODEL_WEIGHTS,
            "final_distribution_formula": "weighted mixture of historical prior, factor-conditioned distribution, and market-implied proxy",
            "risk_score_formula": "sum(factor_weight * factor_score / 100)",
            "scenario_probabilities": "deterministically shifted from scenario templates by aggregate risk score",
        },
        "capital_flow_synthesis": capital_flow,
        "gatekeeper_rules": {
            "credit_funding_state": gatekeeper,
            "crash_language_allowed": gatekeeper == "credit_accelerator",
            "warsh_event_state": "conditional_until_official_t0",
            "market_implied_state": "proxy_only_until_spx_6m_surface_available",
        },
        "top_positive_contributors": [
            {
                "factor_id": row.get("factor_id"),
                "factor": row.get("factor"),
                "weighted_contribution": row.get("weighted_contribution"),
                "latest_signal": row.get("latest_signal"),
            }
            for row in top_positive
            if float(row.get("weighted_contribution", 0.0)) > 0
        ],
        "top_offsets": [
            {
                "factor_id": row.get("factor_id"),
                "factor": row.get("factor"),
                "weighted_contribution": row.get("weighted_contribution"),
                "latest_signal": row.get("latest_signal"),
            }
            for row in top_negative
            if float(row.get("weighted_contribution", 0.0)) < 0
        ],
        "source_ledgers": {
            "manifest_present": bool(capital_flow_manifest),
            "ledger_count": capital_flow_manifest.get("ledger_count") if isinstance(capital_flow_manifest, dict) else None,
            "used_for_numeric_weights": False,
            "used_for_supervisor_guidance": True,
        },
        "supervisor_notes": supervisor_notes,
    }


def model_decision(
    forecast_distribution: dict[str, Any],
    model: dict[str, Any],
    scorecard: list[dict[str, Any]],
    capital_flow: dict[str, Any],
    guidance: dict[str, Any],
) -> dict[str, Any]:
    mean_dd = float(forecast_distribution["mean_DD_entry_6m"])
    quantiles = forecast_distribution["DD_entry_6m_quantiles"]
    typical_dd = float(quantiles["q50"])
    stress_dd = float(quantiles["q25"])
    tail_dd = float(quantiles["q10"])
    probabilities = forecast_distribution["threshold_probabilities_DD_entry"]
    p_le_neg10 = float(probabilities["P_le_neg10"])
    p_le_neg20 = float(probabilities["P_le_neg20"])
    score = float(model["risk_score"])
    call = directional_call(mean_dd, p_le_neg10, p_le_neg20, score)
    crash_allowed = bool(guidance.get("gatekeeper_rules", {}).get("crash_language_allowed"))

    return {
        "schema_version": "woshi_model_decision_v3",
        "directional_call": call,
        "headline_metric": "typical_drawdown_q50",
        "headline_drawdown_DD_entry_6m": typical_dd,
        "headline_drawdown_label": f"{typical_dd:.1f}%",
        "expected_drawdown_metric": "mean_DD_entry_6m",
        "expected_drawdown_DD_entry_6m": mean_dd,
        "expected_drawdown_label": f"{mean_dd:.1f}%",
        "stress_drawdown_q25": stress_dd,
        "stress_drawdown_q25_label": f"{stress_dd:.1f}%",
        "tail_drawdown_q10": tail_dd,
        "tail_drawdown_q10_label": f"{tail_dd:.1f}%",
        "display_rule": "Use q50 as the plain-language typical case; show mean separately as tail-sensitive expected drawdown.",
        "risk_regime": model["risk_regime"],
        "primary_mechanism": primary_mechanism(scorecard, capital_flow),
        "crash_call": crash_allowed,
        "crash_call_rule": "Only allowed when credit/funding gatekeeper is an accelerator.",
        "warsh_t0_condition": "Conditional until official Federal Reserve or White House source resolves Warsh T0.",
        "rerun_triggers": [
            "official Warsh T0/P0 resolves",
            "factor-card reviewer rejects or materially revises any factor posterior",
            "credit/funding gatekeeper changes state",
            "SPX 6M option surface or OIS/futures path becomes available",
            "AI payback evidence changes F4 score by at least 0.5",
        ],
    }


def model_assumption_audit() -> list[dict[str, Any]]:
    return [
        {
            "item": "Model weights",
            "current_choice": "25% historical prior, 55% factor-conditioned distribution, 20% market-implied proxy",
            "judgment_level": "high",
            "why_it_is_judgmental": "Weights are design choices, not learned from rolling backtests yet.",
            "upgrade_path": "Estimate or grid-search weights with rolling out-of-sample CRPS/Brier/calibration metrics.",
        },
        {
            "item": "Risk-score to distribution shift",
            "current_choice": "conditional shift = 3.0 * risk_score; additional tail shift = 2.0 * risk_score for already-deep historical windows",
            "judgment_level": "high",
            "why_it_is_judgmental": "The shift size is a heuristic mapping from factor score to drawdown distribution.",
            "upgrade_path": "Calibrate with historical factor vectors, nearest-neighbor windows, or a supervised distributional model.",
        },
        {
            "item": "Market-implied proxy",
            "current_choice": "VIX/VXV and VIX level scale/shift historical drawdowns",
            "judgment_level": "medium_high",
            "why_it_is_judgmental": "It is not a true SPX 6M option surface and does not use skew or put-cost directly.",
            "upgrade_path": "Replace with SPX 6M implied distribution, downside skew, put-cost, dealer gamma, and rates-vol inputs.",
        },
        {
            "item": "Factor scores",
            "current_choice": "-2..+2 factor-agent posterior scores",
            "judgment_level": "medium",
            "why_it_is_judgmental": "Agent scores synthesize evidence but are not yet statistically estimated coefficients.",
            "upgrade_path": "Add reviewer pass/fail, score-change logs, and historical calibration of factor-score vectors.",
        },
        {
            "item": "Scenario probabilities",
            "current_choice": "hand-specified base probabilities shifted by aggregate risk score",
            "judgment_level": "high",
            "why_it_is_judgmental": "Scenario base rates and sensitivities are manually specified.",
            "upgrade_path": "Treat scenarios as narrative stress tests until backtested base rates exist.",
        },
        {
            "item": "Warsh policy reaction factor",
            "current_choice": "F5 stays at watch because official T0 and event-study evidence are unresolved",
            "judgment_level": "medium",
            "why_it_is_judgmental": "Reaction-function interpretation depends on primary corpus and market response that are incomplete.",
            "upgrade_path": "Use official speeches, first communications, OIS/fed-funds path, and event windows after T0 resolves.",
        },
    ]


def build_forecast(args: argparse.Namespace) -> dict[str, Any]:
    calibration = read_json(args.calibration_context)
    market_rows = read_csv_rows(args.market_state_features)
    wind_rows = read_csv_rows(args.wind_derived_indicators) if args.wind_derived_indicators.exists() else []
    rolling_rows = read_csv_rows(args.rolling_drawdowns)
    extended_rolling_rows = read_csv_rows(args.extended_rolling_drawdowns)
    spy_concentration_rows = read_csv_rows(args.spy_concentration_metrics)
    sec_ai_rows = read_csv_rows(args.sec_ai_capex_ocf)
    cards, card_warnings = load_cards(args.cards_dir)
    capital_flow_manifest = read_json_if_exists(args.capital_flow_ledger_dir / "manifest.json")

    missing_cards = [module for module in CANONICAL_CARD_BY_PREFIX.values() if module not in cards]
    if missing_cards and not args.allow_missing_cards:
        raise SystemExit("Missing required factor cards: " + ", ".join(missing_cards) + ". Use --allow-missing-cards for diagnostics.")

    features = feature_map(market_rows)
    wind_indicators = indicator_map(wind_rows)
    spy_concentration = csv_value_map(spy_concentration_rows, "metric_id")
    scorecard = compute_factor_scorecard(cards, calibration, features, wind_indicators, spy_concentration, sec_ai_rows)
    total_score = round_float(risk_score(scorecard), 4)

    baseline_dd = [value for value in (parse_float(row.get("DD_entry_6m")) for row in rolling_rows) if value is not None]
    baseline_mdd = [value for value in (parse_float(row.get("MDD_path_6m")) for row in rolling_rows) if value is not None]
    extended_baseline_dd = [value for value in (parse_float(row.get("DD_entry_6m")) for row in extended_rolling_rows) if value is not None]
    conditional_dd = conditional_distribution_values(baseline_dd, total_score)
    market_dd = market_implied_values(baseline_dd, features, total_score)
    mixture_dd = weighted_mixture({"historical_prior": baseline_dd, "factor_weighted_conditional": conditional_dd, "market_implied": market_dd})

    conditional_mdd = conditional_distribution_values(baseline_mdd, total_score)
    market_mdd = market_implied_values(baseline_mdd, features, total_score)
    mixture_mdd = weighted_mixture({"historical_prior": baseline_mdd, "factor_weighted_conditional": conditional_mdd, "market_implied": market_mdd})

    forecast_distribution = {
        "primary_metric": "DD_entry_6m",
        "DD_entry_6m_quantiles": distribution(mixture_dd),
        "MDD_path_6m_quantiles": distribution(mixture_mdd),
        "threshold_probabilities_DD_entry": threshold_probabilities(mixture_dd),
        "mean_DD_entry_6m": round_float(sum(mixture_dd) / len(mixture_dd)),
    }

    component_distributions = {
        "historical_prior": {
            "weight": MODEL_WEIGHTS["historical_prior"],
            "DD_entry_6m_quantiles": distribution(baseline_dd),
            "threshold_probabilities_DD_entry": threshold_probabilities(baseline_dd),
        },
        "factor_weighted_conditional": {
            "weight": MODEL_WEIGHTS["factor_weighted_conditional"],
            "DD_entry_6m_quantiles": distribution(conditional_dd),
            "threshold_probabilities_DD_entry": threshold_probabilities(conditional_dd),
        },
        "market_implied": {
            "weight": MODEL_WEIGHTS["market_implied"],
            "DD_entry_6m_quantiles": distribution(market_dd),
            "threshold_probabilities_DD_entry": threshold_probabilities(market_dd),
        },
    }

    caveats = [
        "This is an MVP forecast: auditable and reproducible, but not rolling-backtest calibrated.",
        "FRED SP500 is the price-index resolution source; extended SPX is an alternate calibration layer only.",
        "Official Warsh T0 remains unresolved; the forecast stays conditional until an official Federal Reserve or White House source establishes T0.",
        "SPX 6M option surface, skew, put-cost, dealer gamma, OIS/fed-funds futures strip, AI revenue/cloud revenue, and semis EPS revisions remain incomplete.",
    ]
    if card_warnings:
        caveats.extend(card_warnings)
    if missing_cards:
        caveats.append("Missing collected factor cards: " + ", ".join(missing_cards))

    generated_at = utc_now_iso()
    as_of = args.as_of
    source_coverage = calibration.get("source_coverage", {})
    if isinstance(source_coverage, dict):
        try:
            extended_transition_count = int(source_coverage.get("transition_rows_computed_from_extended_spx", 0) or 0)
        except (TypeError, ValueError):
            extended_transition_count = 0
    else:
        extended_transition_count = 0
    warsh_status = calibration.get("warsh_official_status", {})
    warsh_t0_resolved = isinstance(warsh_status, dict) and warsh_status.get("status") == "resolved_official_t0"
    public_supplements = calibration.get("public_supplements", {})
    top_bearish = sorted(scorecard, key=lambda row: row["weighted_contribution"], reverse=True)[:3]
    top_bullish = sorted(scorecard, key=lambda row: row["weighted_contribution"])[:3]
    capital_flow = capital_flow_framework(scorecard)
    model = {
        "formula": "Final Distribution = 25% Historical Prior + 55% Factor-Weighted Conditional Distribution + 20% Market-Implied Proxy",
        "model_weights": MODEL_WEIGHTS,
        "factor_score_scale": "-2 to +2; positive means higher 126-observation SPX drawdown risk",
        "risk_score": total_score,
        "risk_regime": risk_regime(total_score),
        "conditional_mapping": "Current risk score shifts historical DD_entry_6m samples deeper and adds extra tail shift for already-deep historical windows.",
        "market_implied_mapping": "VIX/VXV and VIX level scale the historical distribution as a provisional market-implied calibration; true SPX 6M option surface is not yet available.",
    }
    guidance = aggregation_guidance(scorecard, capital_flow, capital_flow_manifest, missing_cards)
    decision = model_decision(forecast_distribution, model, scorecard, capital_flow, guidance)

    return {
        "schema_version": "woshi_factor_agent_forecast_v3",
        "case_id": "woshi_fed_chair",
        "generated_at": generated_at,
        "as_of": f"{as_of} Asia/Shanghai",
        "status": "factor_agent_model_forecast",
        "not_investment_advice": True,
        "resolution": calibration.get("resolution", {}),
        "event_status": {
            "working_assumption": "Conditional Warsh forecast. Official-status ledger currently leaves Warsh T0 unresolved.",
            "primary_T0": "official swearing-in / first official day as Fed Chair",
            "event_T0_source_priority": ["Federal Reserve official source", "White House official source"],
            "do_not_mix": ["Senate confirmation date", "official swearing-in date", "first chaired FOMC date"],
        },
        "input_artifacts": {
            "calibration_context": as_repo_path(args.calibration_context),
            "rolling_drawdowns": as_repo_path(args.rolling_drawdowns),
            "market_state_features": as_repo_path(args.market_state_features),
            "wind_derived_indicators": as_repo_path(args.wind_derived_indicators),
            "extended_rolling_drawdowns": as_repo_path(args.extended_rolling_drawdowns),
            "spy_concentration_metrics": as_repo_path(args.spy_concentration_metrics),
            "sec_ai_capex_ocf": as_repo_path(args.sec_ai_capex_ocf),
            "factor_cards_dir": as_repo_path(args.cards_dir),
            "capital_flow_source_ledgers_dir": as_repo_path(args.capital_flow_ledger_dir),
        },
        "model": model,
        "factor_agent_model": factor_agent_model(scorecard, cards, missing_cards),
        "aggregation_guidance": guidance,
        "model_assumption_audit": model_assumption_audit(),
        "model_decision": decision,
        "capital_flow_framework": capital_flow,
        "historical_prior": {
            "source": "local FRED SP500 rolling 126-observation drawdowns",
            "window_count": len(baseline_dd),
            "first_P0_date": rolling_rows[0].get("P0_date", "") if rolling_rows else "",
            "last_P0_date": rolling_rows[-1].get("P0_date", "") if rolling_rows else "",
            "coverage_caveat": calibration.get("source_coverage", {}).get("coverage_note", ""),
            "DD_entry_6m_quantiles": distribution(baseline_dd),
            "threshold_probabilities_DD_entry": threshold_probabilities(baseline_dd),
            "extended_spx_alternate_calibration": {
                "available": bool(extended_baseline_dd),
                "window_count": len(extended_baseline_dd),
                "computed_transition_rows": extended_transition_count,
                "DD_entry_6m_quantiles": distribution(extended_baseline_dd) if extended_baseline_dd else {},
                "caveat": "Alternate calibration only; FRED SP500 remains the resolution source.",
            },
        },
        "research_grade_status": {
            "backtest_calibrated": False,
            "options_implied_model_available": False,
            "extended_spx_history_available": extended_transition_count > 0,
            "warsh_t0_resolved": warsh_t0_resolved,
            "sec_ai_capex_ocf_available": bool(sec_ai_rows),
            "spy_concentration_available": bool(spy_concentration_rows),
            "capital_flow_source_ledgers_available": bool(capital_flow_manifest),
            "confidence": "low",
        },
        "public_supplements": public_supplements,
        "factor_scorecard": scorecard,
        "component_distributions": component_distributions,
        "forecast_distribution": forecast_distribution,
        "scenario_table": compute_scenarios(total_score),
        "monitoring_dashboard": monitoring_dashboard(features, calibration, wind_indicators, spy_concentration, sec_ai_rows),
        "top_bearish_drivers": [f"{row['factor']}: {row['latest_signal']}" for row in top_bearish if row["weighted_contribution"] > 0],
        "top_bullish_drivers": [f"{row['factor']}: {row['latest_signal']}" for row in top_bullish if row["weighted_contribution"] < 0],
        "missing_data": [
            "SPX 6M option surface, downside skew, put-cost and dealer-gamma table.",
            "OIS / fed-funds futures path through the 126-observation horizon.",
            "AI revenue, cloud revenue, semis EPS revision, and company-specific capex tags where SEC primary tags are unavailable.",
            "Official Warsh T0, if any; current official ledger leaves T0 unresolved.",
            "True SPX 6M option surface, dealer-gamma, CTA/HF positioning, and exact put-cost ledger.",
        ],
        "caveats": caveats,
    }


def write_factor_summary_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fieldnames = [
        "factor_id", "factor", "weight", "raw_indicators", "latest_signal", "score",
        "weighted_contribution", "confidence", "trigger_status", "evidence", "what_would_change_this_score",
    ]
    ensure_dir(path.parent)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fieldnames})


def build_markdown_summary(forecast: dict[str, Any]) -> str:
    dist = forecast["forecast_distribution"]
    q = dist["DD_entry_6m_quantiles"]
    p = dist["threshold_probabilities_DD_entry"]
    lines = [
        "# Woshi Factor-Agent Forecast",
        "",
        f"Generated: {forecast['generated_at']}",
        f"As of: {forecast['as_of']}",
        f"Status: {forecast['status']}",
        "",
        "## Executive Summary",
        "",
        f"- Model decision: {forecast['model_decision']['directional_call']} (typical {forecast['model_decision']['headline_drawdown_label']}; expected {forecast['model_decision']['expected_drawdown_label']}).",
        "- Distribution role: deterministic forecast output from factor-agent posteriors and local calibration data.",
        f"- Risk regime: {forecast['model']['risk_regime']} (Risk Score {forecast['model']['risk_score']:.3f}).",
        f"- Median DD_entry_6m: {q['q50']:.1f}%.",
        f"- P(DD <= -10%): {p['P_le_neg10']:.1%}; P(DD <= -15%): {p['P_le_neg15']:.1%}; P(DD <= -20%): {p['P_le_neg20']:.1%}.",
        "- Biggest bearish drivers: " + "; ".join(forecast["top_bearish_drivers"][:2]),
        "- Biggest offset: " + ("; ".join(forecast["top_bullish_drivers"][:2]) or "credit/financial stability is still benign"),
        "",
        "## Factor Scorecard",
        "",
        "| Factor | Weight | Score | Weighted | Confidence | Signal |",
        "|---|---:|---:|---:|---|---|",
    ]
    for row in forecast["factor_scorecard"]:
        lines.append(
            f"| {row['factor']} | {row['weight']} | {row['score']:.2f} | {row['weighted_contribution']:.3f} | {row['confidence']} | {row['latest_signal']} |"
        )
    lines.extend([
        "",
        "## Forecast Distribution",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| mean DD_entry_6m | {dist['mean_DD_entry_6m']:.1f}% |",
        f"| q10 | {q['q10']:.1f}% |",
        f"| q25 | {q['q25']:.1f}% |",
        f"| q50 | {q['q50']:.1f}% |",
        f"| q75 | {q['q75']:.1f}% |",
        f"| q90 | {q['q90']:.1f}% |",
        f"| P(DD <= -10%) | {p['P_le_neg10']:.1%} |",
        f"| P(DD <= -15%) | {p['P_le_neg15']:.1%} |",
        f"| P(DD <= -20%) | {p['P_le_neg20']:.1%} |",
        f"| P(DD <= -30%) | {p['P_le_neg30']:.1%} |",
        "",
        "## Caveat",
        "",
        "This is a factor-agent model artifact, not a research-grade backtest-calibrated ensemble. It is source-bounded and reproducible, but the largest missing inputs are true SPX 6M options data, OIS/futures path, AI revenue/cloud revenue/semis revisions, and full rolling backtests.",
        "",
    ])
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", default="2026-05-15")
    parser.add_argument("--cards-dir", type=Path, default=ROOT / "data" / "generated" / "agent_cards" / "2026-05-15")
    parser.add_argument("--calibration-context", type=Path, default=ROOT / "data" / "generated" / "woshi_calibration_context.json")
    parser.add_argument("--rolling-drawdowns", type=Path, default=ROOT / "data" / "normalized" / "market" / "sp500_rolling_126_drawdowns.csv")
    parser.add_argument("--market-state-features", type=Path, default=ROOT / "data" / "normalized" / "market" / "market_state_features.csv")
    parser.add_argument("--wind-derived-indicators", type=Path, default=ROOT / "data" / "normalized" / "market" / "wind_derived_indicators.csv")
    parser.add_argument("--extended-rolling-drawdowns", type=Path, default=ROOT / "data" / "normalized" / "market" / "extended_spx_rolling_126_drawdowns.csv")
    parser.add_argument("--spy-concentration-metrics", type=Path, default=ROOT / "data" / "normalized" / "market" / "spy_concentration_metrics.csv")
    parser.add_argument("--sec-ai-capex-ocf", type=Path, default=ROOT / "data" / "normalized" / "market" / "sec_ai_capex_ocf.csv")
    parser.add_argument("--capital-flow-ledger-dir", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--allow-missing-cards", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.capital_flow_ledger_dir is None:
        args.capital_flow_ledger_dir = ROOT / "data" / "generated" / "capital_flow_source_ledgers" / args.as_of
    output_dir = args.output_dir or ROOT / "data" / "forecasts" / args.as_of
    forecast = build_forecast(args)

    forecast_path = output_dir / "woshi_aggregate_forecast.json"
    factor_summary_path = output_dir / "factor_scorecard.csv"
    summary_path = output_dir / "README.md"
    latest_path = ROOT / "data" / "generated" / "woshi_aggregate_forecast_latest.json"

    write_json(forecast_path, forecast)
    write_factor_summary_csv(factor_summary_path, forecast["factor_scorecard"])
    ensure_dir(summary_path.parent)
    summary_path.write_text(build_markdown_summary(forecast), encoding="utf-8")
    ensure_dir(latest_path.parent)
    shutil.copyfile(forecast_path, latest_path)

    q = forecast["forecast_distribution"]["DD_entry_6m_quantiles"]
    p = forecast["forecast_distribution"]["threshold_probabilities_DD_entry"]
    print(json.dumps({
        "forecast_path": as_repo_path(forecast_path),
        "factor_summary_path": as_repo_path(factor_summary_path),
        "summary_path": as_repo_path(summary_path),
        "latest_path": as_repo_path(latest_path),
        "status": forecast["status"],
        "risk_score": forecast["model"]["risk_score"],
        "risk_regime": forecast["model"]["risk_regime"],
        "model_decision": forecast["model_decision"]["directional_call"],
        "typical_drawdown": forecast["model_decision"]["headline_drawdown_label"],
        "expected_drawdown": forecast["model_decision"]["expected_drawdown_label"],
        "DD_entry_6m_q50": q["q50"],
        "P_le_neg10": p["P_le_neg10"],
        "P_le_neg15": p["P_le_neg15"],
        "P_le_neg20": p["P_le_neg20"],
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
