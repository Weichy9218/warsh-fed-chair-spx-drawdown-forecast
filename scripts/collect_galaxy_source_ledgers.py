#!/usr/bin/env python3
"""Collect completed galaxy source-scout ledgers into generated artifacts.

Core responsibility: move source-ledger style JSON outputs from a galaxy run
into stable, auditable generated files. This is intentionally separate from
factor-card collection because source scouts must not provide factor scores or
final forecasts.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_ROOT = ROOT / "data" / "generated" / "capital_flow_source_ledgers"
REQUIRED_KEYS = {
    "module",
    "as_of",
    "scout_type",
    "source_ledger",
    "extraction_plan",
    "credibility_rules",
    "implication_for_capital_flows",
    "missing_data",
    "do_not_use",
}
FORBIDDEN_KEYS = {"factor_score", "weighted_contribution", "model_weights", "forecast_distribution"}

LINKED_FACTORS_BY_MODULE = {
    "capital_flow_treasury_demand": ["F1_rates_liquidity", "F6_credit_financial_stability", "F8_fiscal_geo_structural_regime"],
    "capital_flow_policy_path": ["F1_rates_liquidity", "F5_warsh_policy_reaction", "F7_positioning_options_technicals"],
    "capital_flow_ai_payback": ["F3_equity_valuation_market_structure", "F4_ai_bubble_productivity", "F2_macro_growth_inflation"],
    "capital_flow_global_shock": ["F8_fiscal_geo_structural_regime", "F2_macro_growth_inflation", "F6_credit_financial_stability"],
    "capital_flow_options_positioning": ["F7_positioning_options_technicals", "F3_equity_valuation_market_structure", "F4_ai_bubble_productivity"],
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line_number, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                row = json.loads(stripped)
            except json.JSONDecodeError as exc:
                rows.append({"_parse_error": f"{path}:{line_number}: {exc}"})
                continue
            if isinstance(row, dict):
                row["_line_number"] = line_number
                rows.append(row)
    return rows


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


def iter_summary_ledgers(run_dir: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for record in parse_jsonl(run_dir / "task_summary.jsonl"):
        if record.get("_parse_error"):
            rows.append({"source": "task_summary", "task_id": "", "ledger": None, "warnings": [record["_parse_error"]]})
            continue
        if record.get("status") != "success":
            continue
        ledger = extract_json_object(record.get("prediction"))
        rows.append(
            {
                "source": "task_summary",
                "task_id": record.get("id") or record.get("task_id") or "",
                "ledger": ledger,
                "warnings": [] if ledger else ["summary prediction is not parseable JSON"],
            }
        )
    return rows


def record_forecast_arguments(record: dict[str, Any]) -> list[dict[str, Any]]:
    extracted: list[dict[str, Any]] = []
    tool_calls = record.get("tool_calls")
    if not isinstance(tool_calls, list):
        return extracted
    for call in tool_calls:
        if not isinstance(call, dict):
            continue
        function = call.get("function")
        if not isinstance(function, dict) or function.get("name") != "record_forecast":
            continue
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                parsed = json.loads(arguments)
            except json.JSONDecodeError:
                parsed = {}
        elif isinstance(arguments, dict):
            parsed = arguments
        else:
            parsed = {}
        extracted.append(parsed)
    return extracted


def iter_main_agent_ledgers(run_dir: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for main_agent_path in sorted(run_dir.glob("*/main_agent.jsonl")):
        task_id = main_agent_path.parent.name
        for record in parse_jsonl(main_agent_path):
            if record.get("type") == "finalize" and isinstance(record.get("payload"), dict):
                ledger = extract_json_object(record["payload"].get("prediction"))
                rows.append(
                    {
                        "source": "main_agent_finalize",
                        "task_id": task_id,
                        "main_agent_path": str(main_agent_path),
                        "ledger": ledger,
                        "warnings": [] if ledger else ["finalize payload prediction is not parseable JSON"],
                    }
                )
            for arguments in record_forecast_arguments(record):
                ledger = extract_json_object(arguments.get("prediction"))
                rows.append(
                    {
                        "source": "main_agent_record_forecast",
                        "task_id": task_id,
                        "main_agent_path": str(main_agent_path),
                        "ledger": ledger,
                        "warnings": [] if ledger else ["record_forecast prediction is not parseable JSON"],
                    }
                )
    return rows


def normalize_list(value: Any, field: str, warnings: list[str]) -> list[Any]:
    if isinstance(value, list):
        return value
    if value in (None, ""):
        return []
    warnings.append(f"{field} is not a list; wrapped as one item")
    return [value]


def normalize_ledger(raw: dict[str, Any] | None, meta: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    warnings = list(meta.get("warnings", []))
    if not isinstance(raw, dict):
        return None, warnings or ["empty ledger"]

    missing = sorted(REQUIRED_KEYS - set(raw))
    if missing:
        warnings.append(f"missing required keys: {', '.join(missing)}")

    forbidden_present = sorted(FORBIDDEN_KEYS & set(raw))
    if forbidden_present:
        warnings.append(f"forbidden forecast/factor keys present: {', '.join(forbidden_present)}")

    ledger = dict(raw)
    inferred_module = infer_module(str(meta.get("task_id", "")))
    source_module = str(ledger.get("module") or "")
    ledger["module"] = canonical_module_root(inferred_module or source_module)
    if source_module and source_module != ledger["module"]:
        ledger["source_module"] = source_module
    ledger["as_of"] = str(ledger.get("as_of") or "")
    ledger["schema_version"] = str(ledger.get("schema_version") or "woshi_capital_flow_source_ledger_v1")
    ledger["scout_type"] = str(ledger.get("scout_type") or "")
    ledger["source_ledger"] = normalize_list(ledger.get("source_ledger"), "source_ledger", warnings)
    linked_factor_ids = linked_factors_for(ledger["module"])
    if linked_factor_ids and not ledger.get("handoff_to_factor_cards"):
        ledger["handoff_to_factor_cards"] = linked_factor_ids
    for index, source in enumerate(ledger["source_ledger"]):
        if not isinstance(source, dict):
            continue
        source.setdefault("ledger_id", f"{ledger['module']}:{index + 1:02d}")
        if "source_url_or_path" not in source and source.get("url_or_doc"):
            source["source_url_or_path"] = source.get("url_or_doc")
        if "observation_date" not in source and source.get("date"):
            source["observation_date"] = source.get("date")
        if linked_factor_ids and "linked_factor_ids" not in source:
            source["linked_factor_ids"] = linked_factor_ids
    ledger["missing_data"] = normalize_list(ledger.get("missing_data"), "missing_data", warnings)
    ledger["do_not_use"] = normalize_list(ledger.get("do_not_use"), "do_not_use", warnings)
    ledger["_collector"] = {
        "collected_at": utc_now_iso(),
        "source": meta.get("source", ""),
        "task_id": meta.get("task_id", ""),
        "main_agent_path": meta.get("main_agent_path", ""),
        "warnings": warnings,
    }
    if forbidden_present:
        return None, warnings
    if not ledger["module"]:
        warnings.append("module is empty")
        return None, warnings
    return ledger, warnings


def infer_module(task_id: str) -> str:
    match = re.search(r"woshi-capital-flow-([a-z0-9-]+)-\d{4}-\d{2}-\d{2}-v\d+", task_id)
    if match:
        return "capital_flow_" + match.group(1).replace("-", "_")
    return ""


def canonical_module_root(module: str) -> str:
    match = re.match(r"(capital_flow_[a-z0-9_]+?)(?:_\d{4}_\d{2}_\d{2})?(?:_v\d+)?$", module)
    if match:
        return match.group(1)
    return module


def linked_factors_for(module: str) -> list[str]:
    return list(LINKED_FACTORS_BY_MODULE.get(canonical_module_root(module), []))


def safe_filename(module: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", module).strip("_") or "unknown_module"


def as_of_dir_name(ledgers: list[dict[str, Any]], explicit: str | None) -> str:
    if explicit:
        return explicit
    for ledger in ledgers:
        match = re.search(r"\d{4}-\d{2}-\d{2}", str(ledger.get("as_of") or ""))
        if match:
            return match.group(0)
    return datetime.now().strftime("%Y-%m-%d")


def collect(run_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    entries = iter_summary_ledgers(run_dir)
    entries.extend(iter_main_agent_ledgers(run_dir))
    by_module: dict[str, dict[str, Any]] = {}
    diagnostics: list[dict[str, Any]] = []
    for entry in entries:
        ledger, warnings = normalize_ledger(entry.get("ledger"), entry)
        diagnostics.append(
            {
                "source": entry.get("source", ""),
                "task_id": entry.get("task_id", ""),
                "main_agent_path": entry.get("main_agent_path", ""),
                "module": ledger.get("module") if ledger else "",
                "status": "accepted" if ledger else "rejected",
                "warnings": warnings,
            }
        )
        if ledger is None:
            continue
        by_module[ledger["module"]] = ledger
    return list(by_module.values()), diagnostics


def write_outputs(ledgers: list[dict[str, Any]], diagnostics: list[dict[str, Any]], output_root: Path, as_of: str | None) -> Path:
    output_dir = output_root / as_of_dir_name(ledgers, as_of)
    output_dir.mkdir(parents=True, exist_ok=True)
    for stale_path in output_dir.glob("*.json"):
        stale_path.unlink()
    for ledger in ledgers:
        path = output_dir / f"{safe_filename(ledger['module'])}.json"
        path.write_text(json.dumps(ledger, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    manifest = {
        "generated_at": utc_now_iso(),
        "output_dir": str(output_dir),
        "ledger_count": len(ledgers),
        "modules": [ledger["module"] for ledger in ledgers],
        "diagnostics": diagnostics,
    }
    (output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return output_dir


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--as-of")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    ledgers, diagnostics = collect(args.run_dir)
    output_dir = write_outputs(ledgers, diagnostics, args.output_root, args.as_of)
    print(json.dumps({"output_dir": str(output_dir), "ledger_count": len(ledgers)}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
