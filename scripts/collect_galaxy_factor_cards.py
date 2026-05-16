#!/usr/bin/env python3
"""Collect completed galaxy factor-card JSON into local generated artifacts.

The collector is intentionally read-only with respect to ``runs/``. It first
reads ``task_summary.jsonl`` and then, for runs that have not yet flushed a
summary row, falls back to completed ``record_forecast`` calls in
``main_agent.jsonl``. Partial in-progress traces are reported but not collected.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_ROOT = ROOT / "data" / "generated" / "agent_cards"
DEFAULT_AGENT_INPUT_DIR = ROOT / "data" / "generated" / "agent_card_inputs"
DEFAULT_QUESTION_PATH = ROOT / "data" / "questions" / "woshi-factor-card-prompts-v2.jsonl"
REQUIRED_CARD_KEYS = [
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
]

OPTIONAL_CARD_KEYS = [
    "schema_version",
    "source_ledger_dependencies",
    "source_ledger_refs",
    "capital_flow_axis_impacts",
    "aggregation_notes",
]

PROCESS_FAILURE_PHRASES = [
    "factor_card_seed not exposed",
    "candidate unavailable",
    "not visible",
    "surviving transcript",
    "tool budget",
    "budget exhaustion",
    "not surfaced",
]

F5_CONFIRMATION_ONLY_PHRASES = [
    "senate",
    "confirmation",
    "confirmed",
    "nomination",
    "committee",
]

F5_ALLOWED_ESCALATION_PHRASES = [
    "official t0",
    "first official day",
    "swearing-in",
    "sworn in",
    "market-implied",
    "fed funds futures",
    "ois",
    "policy-path repricing",
    "warsh testimony",
    "warsh speech",
]

CANONICAL_MODULE_BY_PREFIX = {
    "F1": "F1_rates_liquidity",
    "F2": "F2_macro_growth_inflation",
    "F3": "F3_equity_valuation_market_structure",
    "F4": "F4_ai_bubble_productivity",
    "F5": "F5_warsh_policy_reaction",
    "F6": "F6_credit_financial_stability",
    "F7": "F7_positioning_options_technicals",
    "F8": "F8_fiscal_geo_structural_regime",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    records: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                value = json.loads(stripped)
            except json.JSONDecodeError as exc:
                records.append(
                    {
                        "_parse_error": f"{path}:{line_number}: {exc}",
                        "_path": str(path),
                        "_line_number": line_number,
                    }
                )
                continue
            if isinstance(value, dict):
                value["_path"] = str(path)
                value["_line_number"] = line_number
                records.append(value)
    return records


def extract_json_object(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        pass

    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def iter_summary_cards(summary_path: Path) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    for record in parse_jsonl(summary_path):
        if record.get("_parse_error"):
            cards.append(
                {
                    "source": "task_summary",
                    "summary_record": record,
                    "card": None,
                    "warnings": [record["_parse_error"]],
                }
            )
            continue
        if record.get("status") != "success":
            continue
        card = extract_json_object(record.get("prediction"))
        cards.append(
            {
                "source": "task_summary",
                "task_id": record.get("id", ""),
                "summary_record": record,
                "card": card,
                "warnings": [] if card else ["summary prediction is not parseable JSON"],
            }
        )
    return cards


def record_forecast_arguments(record: dict[str, Any]) -> list[dict[str, Any]]:
    extracted: list[dict[str, Any]] = []
    tool_calls = record.get("tool_calls")
    if isinstance(tool_calls, list):
        for call in tool_calls:
            if not isinstance(call, dict):
                continue
            function = call.get("function")
            if not isinstance(function, dict):
                continue
            if function.get("name") != "record_forecast":
                continue
            arguments = function.get("arguments")
            if isinstance(arguments, str):
                try:
                    parsed = json.loads(arguments)
                except json.JSONDecodeError:
                    parsed = {"_argument_parse_error": arguments[:500]}
            elif isinstance(arguments, dict):
                parsed = arguments
            else:
                parsed = {}
            extracted.append(parsed)
    return extracted


def iter_main_agent_cards(run_dir: Path) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    for main_agent_path in sorted(run_dir.glob("*/main_agent.jsonl")):
        task_id = main_agent_path.parent.name
        for record in parse_jsonl(main_agent_path):
            if record.get("type") == "finalize" and isinstance(record.get("payload"), dict):
                payload = record["payload"]
                card = extract_json_object(payload.get("prediction"))
                cards.append(
                    {
                        "source": "main_agent_finalize",
                        "task_id": task_id,
                        "main_agent_path": str(main_agent_path),
                        "card": card,
                        "warnings": [] if card else ["finalize payload prediction is not parseable JSON"],
                    }
                )
            for arguments in record_forecast_arguments(record):
                card = extract_json_object(arguments.get("prediction"))
                cards.append(
                    {
                        "source": "main_agent_record_forecast",
                        "task_id": task_id,
                        "main_agent_path": str(main_agent_path),
                        "card": card,
                        "warnings": [] if card else ["record_forecast prediction is not parseable JSON"],
                    }
                )
    return cards


def normalize_confidence(value: Any, warnings: list[str]) -> str:
    text = str(value or "").strip().lower()
    mapping = {"med": "medium", "mid": "medium", "hi": "high"}
    text = mapping.get(text, text)
    if text not in {"low", "medium", "high"}:
        warnings.append(f"confidence value is outside allowed set: {value!r}")
    return text


def normalize_trigger_status(value: Any, warnings: list[str]) -> Any:
    if isinstance(value, list):
        return value
    text = str(value or "").strip().lower()
    mapping = {"not_triggered": "inactive", "triggered": "active", "na": "inactive", "n/a": "inactive"}
    text = mapping.get(text, text)
    if text not in {"inactive", "watch", "active"}:
        warnings.append(f"trigger_status value is outside preferred set: {value!r}")
    return text


def normalize_score(value: Any, warnings: list[str]) -> float | Any:
    try:
        score = float(value)
    except (TypeError, ValueError):
        warnings.append(f"factor_score is not numeric: {value!r}")
        return value
    if score < -2 or score > 2:
        warnings.append(f"factor_score outside [-2,+2]: {score}")
    if (score * 2) % 1:
        warnings.append(f"factor_score is not an integer or half-step: {score}")
    return score


def normalize_evidence(evidence: Any, warnings: list[str]) -> list[dict[str, Any]]:
    if not isinstance(evidence, list):
        warnings.append("evidence is not a list")
        return []
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(evidence):
        if not isinstance(item, dict):
            warnings.append(f"evidence[{index}] is not an object")
            continue
        out = dict(item)
        source = out.get("source") or out.get("source_url_or_doc") or out.get("source_url") or out.get("source_name")
        obs_date = out.get("date") or out.get("data_date")
        direction = out.get("direction") or out.get("direction_for_drawdown")
        if "source" not in out and source:
            out["source"] = source
        if "date" not in out and obs_date:
            out["date"] = obs_date
        if "direction" not in out and direction:
            out["direction"] = direction
        if not out.get("claim"):
            warnings.append(f"evidence[{index}] missing claim")
        if not out.get("source"):
            warnings.append(f"evidence[{index}] missing source")
        if not out.get("date"):
            warnings.append(f"evidence[{index}] missing date")
        normalized.append(out)
    return normalized


def normalize_list(value: Any, field: str, warnings: list[str]) -> list[Any]:
    if isinstance(value, list):
        return value
    if value in (None, ""):
        return []
    warnings.append(f"{field} is not a list; wrapped as one item")
    return [value]


def normalize_hint(value: Any) -> Any:
    if isinstance(value, (dict, str, int, float)) or value is None:
        return value
    return str(value)


def normalize_structured_hint(value: Any, field: str, warnings: list[str]) -> Any:
    if isinstance(value, (list, dict)) or value is None:
        return value
    if not isinstance(value, str):
        warnings.append(f"{field} has unexpected type; converted to string")
        return str(value)
    text = value.strip()
    if not text:
        return []
    if not text.startswith(("[", "{")):
        return value
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        try:
            parsed = ast.literal_eval(text)
        except (SyntaxError, ValueError):
            warnings.append(f"{field} is a stringified structure but could not be parsed")
            return value
    if isinstance(parsed, (list, dict)):
        warnings.append(f"{field} was stringified; parsed into structured value")
        return parsed
    return value


def load_recommended_cards(agent_input_dir: Path) -> dict[str, dict[str, Any]]:
    recommended: dict[str, dict[str, Any]] = {}
    for path in sorted(agent_input_dir.glob("F*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        card = payload.get("recommended_card")
        if not isinstance(card, dict):
            continue
        module = str(payload.get("module") or card.get("module") or path.stem)
        recommended[module] = card
    return recommended


def add_process_quality_warnings(card: dict[str, Any], warnings: list[str]) -> None:
    fields = {
        key: card.get(key)
        for key in [
            "raw_indicators",
            "latest_signal",
            "evidence",
            "what_would_change_this_score",
            "missing_data",
        ]
    }
    text = json.dumps(fields, ensure_ascii=False).lower()
    for phrase in PROCESS_FAILURE_PHRASES:
        if phrase in text:
            warnings.append(f"process-failure phrase leaked into card evidence: {phrase!r}")


def add_f5_quality_warnings(card: dict[str, Any], warnings: list[str]) -> None:
    if card.get("module") != "F5_warsh_policy_reaction":
        return
    try:
        score = float(card.get("factor_score"))
    except (TypeError, ValueError):
        score = 0.0
    trigger_status = str(card.get("trigger_status") or "").lower()
    if score <= 0.5 and trigger_status != "active":
        return

    evidence_text = json.dumps(
        {
            "raw_indicators": card.get("raw_indicators"),
            "latest_signal": card.get("latest_signal"),
            "evidence": card.get("evidence"),
        },
        ensure_ascii=False,
    ).lower()
    cites_confirmation_pipeline = any(phrase in evidence_text for phrase in F5_CONFIRMATION_ONLY_PHRASES)
    has_allowed_escalation = any(phrase in evidence_text for phrase in F5_ALLOWED_ESCALATION_PHRASES)
    if cites_confirmation_pipeline and not has_allowed_escalation:
        warnings.append(
            "F5 event-status guardrail violation: confirmation/nomination/committee evidence cannot by itself set active or score > +0.5"
        )


def add_seed_drift_warnings(card: dict[str, Any], recommended_cards: dict[str, dict[str, Any]], warnings: list[str]) -> None:
    recommended = recommended_cards.get(str(card.get("module") or ""))
    if not recommended:
        return

    recommended_confidence = str(recommended.get("confidence") or "").lower()
    if recommended_confidence not in {"medium", "high"}:
        return

    try:
        recommended_score = float(recommended.get("factor_score"))
        card_score = float(card.get("factor_score"))
    except (TypeError, ValueError):
        return

    if abs(card_score - recommended_score) < 1e-9:
        return
    if str(card.get("confidence") or "").lower() not in {"low", ""} and abs(card_score - recommended_score) <= 0.5:
        return

    text = json.dumps(
        {
            "raw_indicators": card.get("raw_indicators"),
            "latest_signal": card.get("latest_signal"),
            "evidence": card.get("evidence"),
            "missing_data": card.get("missing_data"),
        },
        ensure_ascii=False,
    ).lower()
    has_named_new_evidence = any(
        token in text
        for token in [
            "http://",
            "https://",
            "fred",
            "wind paid database",
            "current_market_snapshot",
            "sec companyfacts",
            "state street",
            "federal reserve",
            "cboe",
            "ice data",
        ]
    )
    has_empty_or_placeholder_evidence = (
        card.get("raw_indicators") in ([], "[]", "", None)
        or card.get("evidence") in ([], "[]", "", None)
        or "neutral placeholder" in text
        or "not exposed" in text
        or "no validated" in text
    )
    if has_empty_or_placeholder_evidence and not has_named_new_evidence:
        warnings.append(
            f"seed-drift guardrail violation: card score/confidence moved away from recommended_card {recommended_score}/{recommended_confidence} without concrete new evidence"
        )


def has_fatal_quality_warning(warnings: list[str]) -> bool:
    return any(
        warning.startswith("process-failure phrase leaked")
        or warning.startswith("F5 event-status guardrail violation")
        or warning.startswith("seed-drift guardrail violation")
        for warning in warnings
    )


def normalize_card(
    raw_card: dict[str, Any],
    source_meta: dict[str, Any],
    recommended_cards: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any] | None, list[str]]:
    warnings = list(source_meta.get("warnings", []))
    if not raw_card:
        return None, warnings or ["empty card"]

    missing = [key for key in REQUIRED_CARD_KEYS if key not in raw_card]
    if missing:
        warnings.append(f"missing required keys: {', '.join(missing)}")

    card = {key: raw_card.get(key) for key in REQUIRED_CARD_KEYS if key in raw_card}
    for key in OPTIONAL_CARD_KEYS:
        if key in raw_card:
            card[key] = raw_card.get(key)
    original_module = str(card.get("module") or infer_module_from_task(str(source_meta.get("task_id", ""))))
    card["module"] = canonical_module_name(original_module, str(source_meta.get("task_id", "")), warnings)
    card["as_of"] = str(card.get("as_of") or "")
    card["factor"] = str(card.get("factor") or card["module"])
    try:
        raw_weight = card.get("weight")
        if isinstance(raw_weight, str) and raw_weight.strip().endswith("%"):
            raw_weight = raw_weight.strip().removesuffix("%")
        numeric_weight = float(raw_weight)
        if 0 < numeric_weight <= 1:
            numeric_weight *= 100
        card["weight"] = int(round(numeric_weight))
    except (TypeError, ValueError):
        warnings.append(f"weight is not an integer: {card.get('weight')!r}")
        card["weight"] = 0
    card["factor_score"] = normalize_score(card.get("factor_score"), warnings)
    try:
        card["weighted_contribution"] = float(card.get("weighted_contribution"))
    except (TypeError, ValueError):
        card["weighted_contribution"] = round(card["weight"] * card["factor_score"] / 100, 6)
        warnings.append("weighted_contribution missing or invalid; recomputed from weight * factor_score / 100")
    card["confidence"] = normalize_confidence(card.get("confidence"), warnings)
    card["raw_indicators"] = normalize_structured_hint(card.get("raw_indicators"), "raw_indicators", warnings)
    card["latest_signal"] = normalize_hint(card.get("latest_signal"))
    card["evidence"] = normalize_evidence(card.get("evidence"), warnings)
    card["trigger_status"] = normalize_trigger_status(card.get("trigger_status"), warnings)
    card["what_would_change_this_score"] = normalize_hint(card.get("what_would_change_this_score"))
    card["double_counting_guardrail"] = normalize_hint(card.get("double_counting_guardrail"))
    card["contrary_evidence"] = normalize_list(card.get("contrary_evidence"), "contrary_evidence", warnings)
    card["missing_data"] = normalize_list(card.get("missing_data"), "missing_data", warnings)
    if "source_ledger_dependencies" in card:
        card["source_ledger_dependencies"] = normalize_list(
            card.get("source_ledger_dependencies"),
            "source_ledger_dependencies",
            warnings,
        )
    if "source_ledger_refs" in card:
        card["source_ledger_refs"] = normalize_list(card.get("source_ledger_refs"), "source_ledger_refs", warnings)
    if "capital_flow_axis_impacts" in card:
        card["capital_flow_axis_impacts"] = normalize_structured_hint(
            card.get("capital_flow_axis_impacts"),
            "capital_flow_axis_impacts",
            warnings,
        )
    add_process_quality_warnings(card, warnings)
    add_f5_quality_warnings(card, warnings)
    add_seed_drift_warnings(card, recommended_cards, warnings)
    card["_collector"] = {
        "collected_at": utc_now_iso(),
        "source": source_meta.get("source", ""),
        "task_id": source_meta.get("task_id", ""),
        "main_agent_path": source_meta.get("main_agent_path", ""),
        "original_module": original_module,
    }

    if not card["module"]:
        warnings.append("module is empty")
        return None, warnings
    if has_fatal_quality_warning(warnings):
        return None, warnings
    return card, warnings


def infer_module_from_task(task_id: str) -> str:
    match = re.search(r"woshi-factor-(F[0-9])[-_]", task_id)
    if not match:
        return ""
    return match.group(1)


def canonical_module_name(module: str, task_id: str, warnings: list[str]) -> str:
    candidate = module.strip()
    prefix_match = re.match(r"^(F[1-8])(?:[_-]|$)", candidate) or re.search(r"woshi-factor-(F[1-8])[-_]", task_id)
    if not prefix_match:
        return candidate
    prefix = prefix_match.group(1)
    canonical = CANONICAL_MODULE_BY_PREFIX[prefix]
    if candidate and candidate != canonical:
        warnings.append(f"canonicalized module {candidate!r} -> {canonical!r}")
    return canonical


def as_of_dir_name(cards: list[dict[str, Any]], explicit: str | None) -> str:
    if explicit:
        return explicit
    for card in cards:
        as_of = str(card.get("as_of") or "")
        match = re.search(r"\d{4}-\d{2}-\d{2}", as_of)
        if match:
            return match.group(0)
    return datetime.now().strftime("%Y-%m-%d")


def safe_filename(module: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", module.strip())
    return name.strip("_") or "unknown_module"


def has_completed_cards(run_dir: Path) -> bool:
    if not run_dir.exists():
        return False
    summary_path = run_dir / "task_summary.jsonl"
    if any(entry.get("card") for entry in iter_summary_cards(summary_path)):
        return True
    return any(entry.get("card") for entry in iter_main_agent_cards(run_dir))


def expected_task_ids(question_path: Path) -> list[str]:
    return [
        str(row.get("task_id") or row.get("id"))
        for row in parse_jsonl(question_path)
        if isinstance(row.get("task_id") or row.get("id"), str)
    ]


def completed_task_ids(run_dir: Path) -> set[str]:
    completed: set[str] = set()
    for entry in iter_summary_cards(run_dir / "task_summary.jsonl"):
        if entry.get("card") and entry.get("task_id"):
            completed.add(str(entry["task_id"]))
    for entry in iter_main_agent_cards(run_dir):
        if entry.get("card") and entry.get("task_id"):
            completed.add(str(entry["task_id"]))
    return completed


def is_complete_run(run_dir: Path, expected_ids: list[str]) -> bool:
    if not expected_ids:
        return has_completed_cards(run_dir)
    return set(expected_ids) <= completed_task_ids(run_dir)


def run_mtime(run_dir: Path) -> float:
    paths = [run_dir]
    paths.extend(path for path in [run_dir / "task_summary.jsonl", run_dir / "run.log"] if path.exists())
    paths.extend(run_dir.glob("*/main_agent.jsonl"))
    return max(path.stat().st_mtime for path in paths if path.exists())


def find_default_run_dir(question_path: Path = DEFAULT_QUESTION_PATH) -> Path:
    candidates = sorted((ROOT / "runs" / "galaxy").glob("*/woshi_factor_cards*"), key=run_mtime)
    if not candidates:
        raise FileNotFoundError("no runs/galaxy/*/woshi_factor_cards* directory found; pass --run-dir")
    expected_ids = expected_task_ids(question_path) if question_path.exists() else []
    completed = [candidate for candidate in candidates if is_complete_run(candidate, expected_ids)]
    if completed:
        return completed[-1]
    completed = [candidate for candidate in candidates if has_completed_cards(candidate)]
    if completed:
        return completed[-1]
    return candidates[-1]


def collect(run_dir: Path, agent_input_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    raw_entries = iter_summary_cards(run_dir / "task_summary.jsonl")
    raw_entries.extend(iter_main_agent_cards(run_dir))
    recommended_cards = load_recommended_cards(agent_input_dir)

    by_module: dict[str, dict[str, Any]] = {}
    diagnostics: list[dict[str, Any]] = []

    for entry in raw_entries:
        card, warnings = normalize_card(entry.get("card"), entry, recommended_cards)
        diagnostic = {
            "source": entry.get("source", ""),
            "task_id": entry.get("task_id", ""),
            "main_agent_path": entry.get("main_agent_path", ""),
            "module": card.get("module") if card else "",
            "status": "accepted" if card else "rejected",
            "warnings": warnings,
        }
        diagnostics.append(diagnostic)
        if card is None:
            continue
        module = card["module"]
        previous = by_module.get(module)
        if previous is None or source_rank(card) >= source_rank(previous):
            by_module[module] = card

    return list(by_module.values()), diagnostics


def source_rank(card: dict[str, Any]) -> int:
    source = card.get("_collector", {}).get("source", "")
    if source == "task_summary":
        return 3
    if source == "main_agent_finalize":
        return 2
    if source == "main_agent_record_forecast":
        return 1
    return 0


def write_outputs(cards: list[dict[str, Any]], diagnostics: list[dict[str, Any]], output_root: Path, as_of: str | None) -> Path:
    output_dir = output_root / as_of_dir_name(cards, as_of)
    output_dir.mkdir(parents=True, exist_ok=True)
    remove_existing_card_files(output_dir)
    for card in cards:
        module = safe_filename(str(card["module"]))
        path = output_dir / f"{module}.json"
        path.write_text(json.dumps(card, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    source_runs = sorted(
        {
            str(Path(item["main_agent_path"]).parents[1])
            for item in diagnostics
            if item.get("main_agent_path")
        }
    )
    manifest = {
        "generated_at": utc_now_iso(),
        "card_count": len(cards),
        "mix_policy": "Factor cards collected from the latest complete galaxy run; deterministic aggregation consumes only accepted card JSON files.",
        "source_runs": {f"run_{index + 1}": run for index, run in enumerate(source_runs)},
        "cards": [
            {
                "module": card["module"],
                "factor_score": card.get("factor_score"),
                "confidence": card.get("confidence"),
                "trigger_status": card.get("trigger_status"),
                "path": f"{safe_filename(str(card['module']))}.json",
                "source": card.get("_collector", {}).get("source", ""),
                "task_id": card.get("_collector", {}).get("task_id", ""),
            }
            for card in cards
        ],
        "diagnostics": diagnostics,
    }
    (output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return output_dir


def remove_existing_card_files(output_dir: Path) -> None:
    for card_path in output_dir.glob("*.json"):
        if card_path.name == "manifest.json":
            continue
        try:
            if card_path.resolve().parent == output_dir.resolve() and card_path.name != "manifest.json":
                card_path.unlink(missing_ok=True)
        except OSError:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, help="Galaxy factor-card run directory.")
    parser.add_argument("--question-path", type=Path, default=DEFAULT_QUESTION_PATH)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--agent-input-dir", type=Path, default=DEFAULT_AGENT_INPUT_DIR)
    parser.add_argument("--as-of", help="Output date directory in YYYY-MM-DD. Defaults to card as_of.")
    parser.add_argument("--fail-on-empty", action="store_true", help="Exit non-zero if no cards are collected.")
    parser.add_argument("--fail-on-quality", action="store_true", help="Exit non-zero if any collected run entry has fatal quality warnings.")
    args = parser.parse_args()

    run_dir = args.run_dir or find_default_run_dir(args.question_path)
    cards, diagnostics = collect(run_dir, args.agent_input_dir)
    output_dir = write_outputs(cards, diagnostics, args.output_root, args.as_of)

    print(f"run_dir={run_dir}")
    print(f"collected={len(cards)}")
    print(f"output_dir={output_dir}")
    for card in cards:
        print(f"{card['module']}: score={card.get('factor_score')} confidence={card.get('confidence')}")
    rejected = [item for item in diagnostics if item["status"] != "accepted"]
    warned = [item for item in diagnostics if item["warnings"]]
    if rejected:
        print(f"rejected={len(rejected)}")
    if warned:
        print(f"warnings={len(warned)}")
    if args.fail_on_empty and not cards:
        return 1
    if args.fail_on_quality and any(has_fatal_quality_warning(item["warnings"]) for item in diagnostics):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
