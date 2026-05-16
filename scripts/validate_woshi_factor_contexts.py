#!/usr/bin/env python3
"""Validate Woshi factor contexts before launching galaxy workers.

Core responsibility: catch prompt/context regressions that make factor workers
confuse transcript visibility with evidence quality.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONTEXT_DIR = ROOT / "data" / "generated" / "factor_contexts"
DEFAULT_AGENT_INPUT_DIR = ROOT / "data" / "generated" / "agent_card_inputs"
DEFAULT_PROMPT_PATH = ROOT / "data" / "questions" / "woshi-factor-card-prompts-v2.jsonl"

EXPECTED_FACTORS = {
    "F1_rates_liquidity",
    "F2_macro_growth_inflation",
    "F3_equity_valuation_market_structure",
    "F4_ai_bubble_productivity",
    "F5_warsh_policy_reaction",
    "F6_credit_financial_stability",
    "F7_positioning_options_technicals",
    "F8_fiscal_geo_structural_regime",
}

REQUIRED_SEED_KEYS = {
    "candidate",
    "raw_indicators",
    "latest_signal",
    "evidence",
    "scoring_rationale",
    "what_would_change_this_score",
    "missing_data",
    "process_guardrail",
}

REQUIRED_CANDIDATE_KEYS = {
    "factor_score",
    "confidence",
    "trigger_status",
    "weighted_contribution",
}

REQUIRED_CARD_KEYS = {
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
}

REQUIRED_GUARDRAIL_KEYS = {
    "default_action",
    "tool_budget",
    "process_failures_forbidden",
    "missing_data_rule",
}

PROCESS_FAILURE_PHRASES = [
    "factor_card_seed not exposed",
    "candidate unavailable",
    "not visible",
    "surviving transcript",
    "tool budget",
    "budget exhaustion",
    "not surfaced",
]


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def parse_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                value = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_number}: {exc}") from exc
            if not isinstance(value, dict):
                raise ValueError(f"{path}:{line_number}: JSONL row is not an object")
            rows.append(value)
    return rows


def as_float(value: Any, errors: list[str], label: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        errors.append(f"{label} is not numeric: {value!r}")
        return 0.0


def validate_candidate(context: dict[str, Any], errors: list[str]) -> str:
    seed = context.get("factor_card_seed")
    if not isinstance(seed, dict):
        errors.append(f"{context.get('factor')}: missing factor_card_seed")
        return "low"
    missing_seed = sorted(REQUIRED_SEED_KEYS - set(seed))
    if missing_seed:
        errors.append(f"{context.get('factor')}: seed missing keys {missing_seed}")

    candidate = seed.get("candidate")
    if not isinstance(candidate, dict):
        errors.append(f"{context.get('factor')}: seed.candidate is not an object")
        return "low"
    missing_candidate = sorted(REQUIRED_CANDIDATE_KEYS - set(candidate))
    if missing_candidate:
        errors.append(f"{context.get('factor')}: seed.candidate missing keys {missing_candidate}")

    score = as_float(candidate.get("factor_score"), errors, f"{context.get('factor')}.factor_score")
    if score < -2 or score > 2:
        errors.append(f"{context.get('factor')}: seed candidate score outside [-2,+2]")
    if (score * 2) % 1:
        errors.append(f"{context.get('factor')}: seed candidate score is not an integer or half-step")

    weight = as_float(context.get("weight"), errors, f"{context.get('factor')}.weight")
    weighted = as_float(candidate.get("weighted_contribution"), errors, f"{context.get('factor')}.weighted_contribution")
    expected = round(weight * score / 100, 6)
    if abs(weighted - expected) > 1e-6:
        errors.append(f"{context.get('factor')}: weighted contribution {weighted} != {expected}")

    confidence = str(candidate.get("confidence") or "").lower()
    if confidence not in {"low", "medium", "high"}:
        errors.append(f"{context.get('factor')}: invalid confidence {confidence!r}")

    trigger_status = str(candidate.get("trigger_status") or "").lower()
    if trigger_status not in {"inactive", "watch", "active"}:
        errors.append(f"{context.get('factor')}: invalid trigger_status {trigger_status!r}")

    return confidence


def validate_seed_content(context: dict[str, Any], errors: list[str]) -> None:
    factor = context.get("factor")
    seed = context.get("factor_card_seed")
    if not isinstance(seed, dict):
        return

    if not isinstance(seed.get("raw_indicators"), list) or not seed["raw_indicators"]:
        errors.append(f"{factor}: seed.raw_indicators is empty")
    if not isinstance(seed.get("evidence"), list) or not seed["evidence"]:
        errors.append(f"{factor}: seed.evidence is empty")
    for index, item in enumerate(seed.get("evidence", [])):
        if not isinstance(item, dict):
            errors.append(f"{factor}: seed.evidence[{index}] is not an object")
            continue
        for key in ["claim", "source", "date", "direction"]:
            if not item.get(key):
                errors.append(f"{factor}: seed.evidence[{index}] missing {key}")

    seed_text = json.dumps(seed, ensure_ascii=False).lower()
    for phrase in PROCESS_FAILURE_PHRASES:
        if phrase in seed_text and phrase not in str(seed.get("process_guardrail", "")).lower():
            errors.append(f"{factor}: seed contains process-failure phrase {phrase!r}")

    seed_size = len(json.dumps(seed, ensure_ascii=False))
    if seed_size > 24000:
        errors.append(f"{factor}: seed is too large ({seed_size} chars)")


def validate_recommended_card(context: dict[str, Any], errors: list[str]) -> None:
    factor = str(context.get("factor") or "unknown")
    card = context.get("recommended_card")
    if not isinstance(card, dict):
        errors.append(f"{factor}: missing recommended_card")
        return

    missing = sorted(REQUIRED_CARD_KEYS - set(card))
    if missing:
        errors.append(f"{factor}: recommended_card missing keys {missing}")

    seed = context.get("factor_card_seed")
    candidate = seed.get("candidate", {}) if isinstance(seed, dict) else {}
    for key in ["factor_score", "weighted_contribution", "confidence", "trigger_status"]:
        if card.get(key) != candidate.get(key):
            errors.append(f"{factor}: recommended_card.{key} != seed.candidate.{key}")
    if card.get("module") != context.get("module"):
        errors.append(f"{factor}: recommended_card.module does not match context.module")
    if card.get("double_counting_guardrail") != context.get("double_counting_guardrail"):
        errors.append(f"{factor}: recommended_card double_counting_guardrail mismatch")


def validate_quality_guardrails(context: dict[str, Any], errors: list[str]) -> None:
    factor = str(context.get("factor") or "unknown")
    guardrails = context.get("quality_guardrails")
    if not isinstance(guardrails, dict):
        errors.append(f"{factor}: missing quality_guardrails")
        return

    missing = sorted(REQUIRED_GUARDRAIL_KEYS - set(guardrails))
    if missing:
        errors.append(f"{factor}: quality_guardrails missing keys {missing}")

    forbidden = guardrails.get("process_failures_forbidden")
    if not isinstance(forbidden, list):
        errors.append(f"{factor}: quality_guardrails.process_failures_forbidden is not a list")
    else:
        forbidden_text = " ".join(str(item).lower() for item in forbidden)
        for phrase in PROCESS_FAILURE_PHRASES:
            if phrase not in forbidden_text:
                errors.append(f"{factor}: quality guardrail does not forbid {phrase!r}")

    tool_budget = guardrails.get("tool_budget")
    if not isinstance(tool_budget, dict):
        errors.append(f"{factor}: quality_guardrails.tool_budget is not an object")
    elif tool_budget.get("read_artifact_max_calls_for_agent_card_input") != 1:
        errors.append(f"{factor}: agent-card input read_artifact max call must be 1")

    if factor == "F5_warsh_policy_reaction":
        event_status_rule = str(guardrails.get("event_status_rule") or "").lower()
        for required in ["senate confirmation", "cannot resolve official t0/p0", "cannot by itself set trigger_status=active", "above +0.5"]:
            if required not in event_status_rule:
                errors.append(f"{factor}: F5 event_status_rule missing {required!r}")


def validate_source_ledger_dependencies(context: dict[str, Any], errors: list[str]) -> None:
    factor = str(context.get("factor") or "unknown")
    dependencies = context.get("source_ledger_dependencies")
    if not isinstance(dependencies, list) or not dependencies:
        errors.append(f"{factor}: missing source_ledger_dependencies")
        return
    for index, dependency in enumerate(dependencies):
        if not isinstance(dependency, dict):
            errors.append(f"{factor}: source_ledger_dependencies[{index}] is not an object")
            continue
        for key in ["module", "preferred_path", "fallback_glob", "source_prompt_path", "use_policy"]:
            if not dependency.get(key):
                errors.append(f"{factor}: source_ledger_dependencies[{index}] missing {key}")


def validate_contexts(context_dir: Path, max_low_confidence: int) -> tuple[list[str], dict[str, str]]:
    errors: list[str] = []
    confidences: dict[str, str] = {}
    paths = sorted(context_dir.glob("F*.json"))
    factors = {path.stem for path in paths}
    missing = sorted(EXPECTED_FACTORS - factors)
    extra = sorted(factors - EXPECTED_FACTORS)
    if missing:
        errors.append(f"missing factor contexts: {missing}")
    if extra:
        errors.append(f"unexpected factor contexts: {extra}")

    for path in paths:
        context = read_json(path)
        factor = str(context.get("factor") or path.stem)
        if "previous_factor_card_summary" in context:
            errors.append(f"{factor}: previous_factor_card_summary must not be present")
        confidence = validate_candidate(context, errors)
        validate_seed_content(context, errors)
        validate_source_ledger_dependencies(context, errors)
        confidences[factor] = confidence

    low_count = sum(1 for confidence in confidences.values() if confidence == "low")
    if low_count > max_low_confidence:
        errors.append(f"too many low-confidence seed candidates: {low_count} > {max_low_confidence}")
    return errors, confidences


def validate_agent_inputs(agent_input_dir: Path, max_low_confidence: int) -> tuple[list[str], dict[str, str]]:
    errors: list[str] = []
    confidences: dict[str, str] = {}
    paths = sorted(agent_input_dir.glob("F*.json"))
    factors = {path.stem for path in paths}
    missing = sorted(EXPECTED_FACTORS - factors)
    extra = sorted(factors - EXPECTED_FACTORS)
    if missing:
        errors.append(f"missing compact agent-card inputs: {missing}")
    if extra:
        errors.append(f"unexpected compact agent-card inputs: {extra}")

    for path in paths:
        context = read_json(path)
        factor = str(context.get("factor") or path.stem)
        if "previous_factor_card_summary" in context:
            errors.append(f"{factor}: compact input must not contain previous_factor_card_summary")
        confidence = validate_candidate(context, errors)
        validate_seed_content(context, errors)
        validate_recommended_card(context, errors)
        validate_quality_guardrails(context, errors)
        validate_source_ledger_dependencies(context, errors)
        input_size = path.stat().st_size
        if input_size > 36000:
            errors.append(f"{factor}: compact agent-card input is too large ({input_size} bytes)")
        confidences[factor] = confidence

    low_count = sum(1 for confidence in confidences.values() if confidence == "low")
    if low_count > max_low_confidence:
        errors.append(f"too many low-confidence compact input candidates: {low_count} > {max_low_confidence}")
    return errors, confidences


def validate_prompt(prompt_path: Path) -> list[str]:
    errors: list[str] = []
    rows = parse_jsonl(prompt_path)
    if len(rows) != len(EXPECTED_FACTORS):
        errors.append(f"prompt row count {len(rows)} != {len(EXPECTED_FACTORS)}")
    for row in rows:
        question = str(row.get("task_question") or "")
        metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        factor = metadata.get("factor", row.get("task_id", "unknown"))
        if "EMBEDDED_SEED_SUMMARY_JSON=" not in question:
            errors.append(f"{factor}: prompt does not inline embedded seed summary")
        if "recommended_card" not in question:
            errors.append(f"{factor}: prompt does not mention recommended_card")
        if "Use read_artifact at most once only if you need a field not already present" not in question:
            errors.append(f"{factor}: prompt does not cap optional compact input reads")
        if "INLINE_FACTOR_CARD_SEED_JSON=" not in question:
            errors.append(f"{factor}: prompt does not inline factor_card_seed")
        if "factor_card_seed" not in question:
            errors.append(f"{factor}: prompt does not mention factor_card_seed")
        if "source_ledger_dependencies" not in question:
            errors.append(f"{factor}: prompt does not mention source_ledger_dependencies")
        if "source_ledger_refs" not in question:
            errors.append(f"{factor}: prompt does not request source_ledger_refs")
        if "subagents may help" not in question:
            errors.append(f"{factor}: prompt does not state bounded subagent policy")
        if "data/generated/agent_card_inputs/" not in question:
            errors.append(f"{factor}: prompt does not point to compact agent_card_inputs")
        first_read_prefix = question.split("It should fit in one read", 1)[0]
        if "data/generated/factor_contexts/" in first_read_prefix:
            errors.append(f"{factor}: prompt first-read path points at full factor_contexts")
        if "Do not read previous run artifacts" not in question:
            errors.append(f"{factor}: prompt does not block previous run artifacts")
        if "Do not cite transcript/tool visibility" not in question:
            errors.append(f"{factor}: prompt does not block transcript/tool visibility failure mode")
        if "candidate unavailable" not in question:
            errors.append(f"{factor}: prompt does not block candidate-unavailable failure mode")
        if factor == "F5_warsh_policy_reaction":
            for required in ["Senate confirmation", "cannot resolve official T0/P0", "cannot by itself set trigger_status=active", "factor_score above +0.5"]:
                if required not in question:
                    errors.append(f"{factor}: prompt missing F5 guardrail phrase {required!r}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context-dir", type=Path, default=DEFAULT_CONTEXT_DIR)
    parser.add_argument("--agent-input-dir", type=Path, default=DEFAULT_AGENT_INPUT_DIR)
    parser.add_argument("--prompt-path", type=Path, default=DEFAULT_PROMPT_PATH)
    parser.add_argument("--max-low-confidence", type=int, default=2)
    args = parser.parse_args()

    context_errors, confidences = validate_contexts(args.context_dir, args.max_low_confidence)
    input_errors, input_confidences = validate_agent_inputs(args.agent_input_dir, args.max_low_confidence)
    prompt_errors = validate_prompt(args.prompt_path)
    errors = [*context_errors, *input_errors, *prompt_errors]

    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1

    print(f"validated {len(confidences)} factor contexts")
    for factor in sorted(confidences):
        print(f"{factor}: seed_confidence={confidences[factor]} compact_confidence={input_confidences.get(factor)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
