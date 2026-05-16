#!/usr/bin/env python3
"""Refresh the agent-facing local data catalog.

This script does not fetch new market data. It inspects the existing raw,
normalized, context, and generated artifacts and writes a compact manifest plus
an agent starter pack so downstream agents can use the database without scanning
large CSVs first.
"""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


TABLES = [
    {
        "id": "fred_series",
        "path": "data/normalized/market/fred_series.csv",
        "layer": "normalized",
        "source_layer": "FRED public data",
        "role": "Long-form public FRED observations for SP500, VIX, rates, credit spreads, liquidity, NFCI.",
        "agent_use": "Use for public, reproducible market state and the FRED SP500 resolution series.",
        "do_not_use_for": "Do not treat FRED SP500 history as pre-2016 chair-transition calibration.",
        "date_column": "date",
        "entity_column": "series_id",
        "value_column": "value",
    },
    {
        "id": "sp500_rolling_126_drawdowns",
        "path": "data/normalized/market/sp500_rolling_126_drawdowns.csv",
        "layer": "normalized",
        "source_layer": "derived from FRED SP500",
        "role": "Rolling 126-observation DD_entry_6m and MDD_path_6m baseline ledger.",
        "agent_use": "Use for recent-history drawdown quantiles and threshold priors.",
        "do_not_use_for": "Do not cite as all-history S&P 500 baseline.",
        "date_column": "P0_date",
        "entity_column": "",
        "value_column": "DD_entry_6m",
    },
    {
        "id": "extended_spx_prices",
        "path": "data/normalized/market/extended_spx_prices.csv",
        "layer": "normalized",
        "source_layer": "user-provided alternate SPX daily close history",
        "role": "Optional alternate SPX close history for calibration and F1 transition measurement.",
        "agent_use": "Use only when present and explicitly cited as an alternate calibration layer.",
        "do_not_use_for": "Do not use as the FRED SP500 resolution source.",
        "date_column": "date",
        "entity_column": "series_id",
        "value_column": "value",
        "optional": "true",
    },
    {
        "id": "extended_spx_rolling_126_drawdowns",
        "path": "data/normalized/market/extended_spx_rolling_126_drawdowns.csv",
        "layer": "normalized",
        "source_layer": "derived from alternate SPX daily close history",
        "role": "Optional rolling 126-observation drawdown ledger for alternate SPX history.",
        "agent_use": "Use for historical calibration only when the alternate source is present and accepted.",
        "do_not_use_for": "Do not mix with FRED rolling windows without labeling source layer.",
        "date_column": "P0_date",
        "entity_column": "",
        "value_column": "DD_entry_6m",
        "optional": "true",
    },
    {
        "id": "fed_chair_transitions",
        "path": "data/normalized/events/fed_chair_transitions.csv",
        "layer": "normalized",
        "source_layer": "official Fed chair dates plus FRED SP500 where coverage permits",
        "role": "Chair transition table with T0, P0, DD_entry_6m, MDD_path_6m, and coverage_status.",
        "agent_use": "Use to reason about what chair-transition evidence is known versus missing.",
        "do_not_use_for": "Do not fill NA transition rows with unlabeled substitute prices.",
        "date_column": "T0",
        "entity_column": "chair",
        "value_column": "DD_entry_6m",
    },
    {
        "id": "fed_chair_transitions_extended_spx",
        "path": "data/normalized/events/fed_chair_transitions_extended_spx.csv",
        "layer": "normalized",
        "source_layer": "official Fed chair dates plus alternate SPX daily close history",
        "role": "Optional chair transition table computed on the alternate SPX layer.",
        "agent_use": "Use to reduce F1 sample fragility only when source metadata is accepted.",
        "do_not_use_for": "Do not present as FRED-resolved transition evidence.",
        "date_column": "T0",
        "entity_column": "chair",
        "value_column": "DD_entry_6m",
        "optional": "true",
    },
    {
        "id": "warsh_official_status_ledger",
        "path": "data/normalized/events/warsh_official_status_ledger.csv",
        "layer": "normalized",
        "source_layer": "official Federal Reserve / White House / Congress / Senate pages",
        "role": "Official-source ledger for Warsh T0 and office-status resolution.",
        "agent_use": "Use for F5/F7 Warsh status before reading news reports.",
        "do_not_use_for": "Do not treat search-page mentions as official T0 evidence.",
        "date_column": "retrieved_at",
        "entity_column": "source_id",
        "value_column": "official_t0_evidence",
        "optional": "true",
    },
    {
        "id": "current_market_snapshot",
        "path": "data/normalized/market/current_market_snapshot.csv",
        "layer": "normalized",
        "source_layer": "FRED plus FactSet",
        "role": "Latest public snapshot for SP500/VIX/rates/credit/liquidity/NFCI/valuation.",
        "agent_use": "Use as compact current public source context.",
        "do_not_use_for": "Do not assume valuation fields are FRED series; they are extracted from FactSet PDF.",
        "date_column": "date",
        "entity_column": "item_id",
        "value_column": "value",
    },
    {
        "id": "market_state_features",
        "path": "data/normalized/market/market_state_features.csv",
        "layer": "normalized",
        "source_layer": "derived from FRED public data",
        "role": "Compact F3/F4/F5 market-state features: rates, curve, breakevens, credit, liquidity, and VIX curve proxy.",
        "agent_use": "Use as the first structured table for F3/F4/F5 factor cards before opening long FRED history.",
        "do_not_use_for": "Do not treat derived spreads as a replacement for component source metadata.",
        "date_column": "date",
        "entity_column": "feature_id",
        "value_column": "value",
    },
    {
        "id": "wind_series",
        "path": "data/normalized/market/wind_series.csv",
        "layer": "normalized",
        "source_layer": "Wind paid database",
        "role": "Long-form Wind close observations for equity indices, ETFs, sectors, duration/credit proxies, and Mag7.",
        "agent_use": "Use for breadth, concentration, sector, credit ETF, duration ETF, and cross-source checks.",
        "do_not_use_for": "Do not use as the FRED SP500 resolution source unless the question is rewritten.",
        "date_column": "date",
        "entity_column": "code",
        "value_column": "value",
    },
    {
        "id": "wind_market_snapshot",
        "path": "data/normalized/market/wind_market_snapshot.csv",
        "layer": "normalized",
        "source_layer": "Wind paid database",
        "role": "Latest Wind close per configured code.",
        "agent_use": "Use as compact paid-data current market snapshot.",
        "do_not_use_for": "Do not cite as public evidence.",
        "date_column": "date",
        "entity_column": "code",
        "value_column": "value",
    },
    {
        "id": "wind_derived_indicators",
        "path": "data/normalized/market/wind_derived_indicators.csv",
        "layer": "normalized",
        "source_layer": "derived from Wind paid database",
        "role": "Local relative ratios such as QQQ/SPY, RSP/SPY, HYG/LQD, TLT/IEF.",
        "agent_use": "Use as market structure and risk appetite proxy inputs.",
        "do_not_use_for": "Do not treat these ratios as standalone forecast probabilities.",
        "date_column": "date",
        "entity_column": "item_id",
        "value_column": "value",
    },
    {
        "id": "sec_ai_capex_ocf",
        "path": "data/normalized/market/sec_ai_capex_ocf.csv",
        "layer": "normalized",
        "source_layer": "SEC companyfacts API",
        "role": "Quarterly AI-company capex, operating cash flow, and derived capex/OCF ratios where primary tags are available.",
        "agent_use": "Use for F4 AI capex/OCF evidence before web search.",
        "do_not_use_for": "Do not infer missing company capex tags without checking diagnostics.",
        "date_column": "period_end",
        "entity_column": "ticker",
        "value_column": "value_usd",
        "optional": "true",
    },
    {
        "id": "sec_ai_capex_ocf_diagnostics",
        "path": "data/normalized/market/sec_ai_capex_ocf_diagnostics.csv",
        "layer": "normalized",
        "source_layer": "SEC companyfacts API",
        "role": "Explicit missing-tag ledger for AI capex/OCF extraction.",
        "agent_use": "Use to distinguish real missing tags from agent search failure.",
        "do_not_use_for": "Do not score as evidence by itself.",
        "date_column": "",
        "entity_column": "ticker",
        "value_column": "status",
        "optional": "true",
    },
    {
        "id": "spy_holdings",
        "path": "data/normalized/market/spy_holdings.csv",
        "layer": "normalized",
        "source_layer": "State Street public SPY holdings",
        "role": "Public SPY holdings weights for concentration analysis.",
        "agent_use": "Use as a public S&P 500 concentration proxy.",
        "do_not_use_for": "Do not treat SPY holdings as exact official S&P index constituent weights.",
        "date_column": "as_of",
        "entity_column": "ticker",
        "value_column": "weight_pct",
        "optional": "true",
    },
    {
        "id": "spy_concentration_metrics",
        "path": "data/normalized/market/spy_concentration_metrics.csv",
        "layer": "normalized",
        "source_layer": "derived from State Street public SPY holdings",
        "role": "Top-5, top-10, and Mag7 SPY concentration metrics.",
        "agent_use": "Use for F3/F4 concentration evidence.",
        "do_not_use_for": "Do not treat as a final forecast feature without model calibration.",
        "date_column": "as_of",
        "entity_column": "metric_id",
        "value_column": "value",
        "optional": "true",
    },
    {
        "id": "series_coverage",
        "path": "data/normalized/market/series_coverage.csv",
        "layer": "normalized",
        "source_layer": "derived catalog from FRED and Wind",
        "role": "Per-series/code coverage table with first_date, last_date, latest_value, raw path, and caveat.",
        "agent_use": "Use before interpreting broad table date ranges; this avoids mistaking mixed-table coverage for SP500 coverage.",
        "do_not_use_for": "Do not use as a price history; use the referenced normalized series tables for row-level values.",
        "date_column": "last_date",
        "entity_column": "entity_id",
        "value_column": "latest_value",
    },
]


JSON_ARTIFACTS = [
    {
        "id": "calibration_context",
        "path": "data/generated/woshi_calibration_context.json",
        "role": "Primary agent/report context bundle. Start here.",
    },
    {
        "id": "agent_data_pack",
        "path": "data/context/agent_data_pack.json",
        "role": "Small agent starter pack generated by this script.",
    },
    {
        "id": "current_market_snapshot_json",
        "path": "data/context/current_market_snapshot.json",
        "role": "Compact FRED/FactSet current snapshot.",
    },
    {
        "id": "wind_market_snapshot_json",
        "path": "data/context/wind_market_snapshot.json",
        "role": "Compact Wind current snapshot.",
    },
    {
        "id": "wind_context",
        "path": "data/generated/woshi_wind_context.json",
        "role": "Wind-only context, coverage, failures, and derived indicators.",
    },
    {
        "id": "fed_chair_appointments",
        "path": "data/events/fed_chair_appointments.json",
        "role": "Official Fed chair start rows used by the transition table.",
    },
    {
        "id": "aggregate_forecast_latest",
        "path": "data/generated/woshi_aggregate_forecast_latest.json",
        "role": "Latest local deterministic aggregate forecast. Provisional until backtest and options calibration are complete.",
    },
    {
        "id": "public_supplements_context",
        "path": "data/generated/woshi_public_supplements_context.json",
        "role": "Public supplemental source metadata for extended SPX, Warsh official status, SEC AI capex/OCF, and SPY concentration.",
    },
    {
        "id": "capital_flow_source_ledgers_manifest",
        "path": "data/generated/capital_flow_source_ledgers/2026-05-15/manifest.json",
        "role": "Collected capital-flow source-scout ledgers used as upstream evidence for factor-card runs.",
    },
]


SERIES_COVERAGE_PATH = DATA / "normalized" / "market" / "series_coverage.csv"


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path.resolve())


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def write_text(path: Path, text: str) -> None:
    ensure_dir(path.parent)
    path.write_text(text, encoding="utf-8")


def write_json(path: Path, value: object) -> None:
    write_text(path, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def count_csv_rows(path: Path) -> tuple[int, list[str], list[dict[str, str]]]:
    with path.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        sample: list[dict[str, str]] = []
        count = 0
        for row in reader:
            if len(sample) < 3:
                sample.append(row)
            count += 1
        return count, list(reader.fieldnames or []), sample


def write_csv(path: Path, rows: list[dict[str, object]], fieldnames: list[str]) -> None:
    ensure_dir(path.parent)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fieldnames})


def build_series_coverage_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []

    fred_path = ROOT / "data/normalized/market/fred_series.csv"
    fred_groups: dict[str, dict[str, object]] = {}
    with fred_path.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            key = str(row["series_id"])
            group = fred_groups.setdefault(
                key,
                {
                    "source_id": "fred",
                    "entity_id": key,
                    "label": row["label"],
                    "category": "public_market_series",
                    "unit": row["unit"],
                    "source_name": row["source_name"],
                    "source_url": row["source_url"],
                    "first_date": "",
                    "last_date": "",
                    "observations": 0,
                    "latest_value": "",
                    "latest_date": "",
                    "retrieved_at": row["retrieved_at"],
                    "source_hash": row["source_hash"],
                    "raw_path": row["raw_path"],
                    "caveat": row["caveat"],
                },
            )
            value = str(row.get("value", "")).strip()
            if value in {"", ".", "NA", "nan"}:
                continue
            date = str(row["date"])
            group["observations"] = int(group["observations"]) + 1
            group["first_date"] = date if not group["first_date"] else min(str(group["first_date"]), date)
            group["last_date"] = max(str(group["last_date"]), date)
            if date >= str(group["latest_date"]):
                group["latest_date"] = date
                group["latest_value"] = value

    rows.extend(fred_groups[key] for key in sorted(fred_groups))

    wind_path = ROOT / "data/normalized/market/wind_series.csv"
    wind_groups: dict[str, dict[str, object]] = {}
    with wind_path.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            key = str(row["code"])
            group = wind_groups.setdefault(
                key,
                {
                    "source_id": "wind_wsd",
                    "entity_id": key,
                    "label": row["label"],
                    "category": row["category"],
                    "unit": row["unit"],
                    "source_name": row["source_name"],
                    "source_url": row["source_url"],
                    "first_date": "",
                    "last_date": "",
                    "observations": 0,
                    "latest_value": "",
                    "latest_date": "",
                    "retrieved_at": row["retrieved_at"],
                    "source_hash": row["source_hash"],
                    "raw_path": row["raw_path"],
                    "caveat": row["caveat"],
                },
            )
            value = str(row.get("value", "")).strip()
            if value in {"", ".", "NA", "nan"}:
                continue
            date = str(row["date"])
            group["observations"] = int(group["observations"]) + 1
            group["first_date"] = date if not group["first_date"] else min(str(group["first_date"]), date)
            group["last_date"] = max(str(group["last_date"]), date)
            if date >= str(group["latest_date"]):
                group["latest_date"] = date
                group["latest_value"] = value

    rows.extend(wind_groups[key] for key in sorted(wind_groups))
    return rows


def csv_summary(spec: dict[str, str]) -> dict[str, object]:
    path = ROOT / spec["path"]
    if not path.exists() and spec.get("optional") == "true":
        return {
            **spec,
            "exists": False,
            "rows": 0,
            "columns": [],
            "bytes": 0,
            "date_range": [],
        }
    rows, columns, sample = count_csv_rows(path)
    summary: dict[str, object] = {
        **spec,
        "exists": True,
        "rows": rows,
        "columns": columns,
        "bytes": path.stat().st_size,
        "mtime_utc": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
        "sha256": sha256_file(path),
        "sample_rows": sample,
    }

    date_column = spec.get("date_column") or ""
    entity_column = spec.get("entity_column") or ""
    value_column = spec.get("value_column") or ""
    date_values: list[str] = []
    entities: set[str] = set()
    non_missing_values = 0
    with path.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            if date_column and row.get(date_column):
                date_values.append(str(row[date_column]))
            if entity_column and row.get(entity_column):
                entities.add(str(row[entity_column]))
            if value_column and str(row.get(value_column, "")).strip() not in {"", ".", "NA", "nan"}:
                non_missing_values += 1

    if date_values:
        summary["date_range"] = [min(date_values), max(date_values)]
    if spec.get("id") == "series_coverage":
        first_dates: list[str] = []
        last_dates: list[str] = []
        with path.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                if row.get("first_date"):
                    first_dates.append(str(row["first_date"]))
                if row.get("last_date"):
                    last_dates.append(str(row["last_date"]))
        if first_dates and last_dates:
            summary["date_range"] = [min(first_dates), max(last_dates)]
    if entity_column:
        summary["entity_count"] = len(entities)
        summary["entities"] = sorted(entities)[:80]
    if value_column:
        summary["non_missing_values"] = non_missing_values
    return summary


def json_summary(spec: dict[str, str]) -> dict[str, object]:
    path = ROOT / spec["path"]
    value = load_json(path)
    keys = list(value.keys()) if isinstance(value, dict) else []
    return {
        **spec,
        "exists": True,
        "keys": keys,
        "bytes": path.stat().st_size,
        "mtime_utc": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
        "sha256": sha256_file(path),
    }


def build_agent_pack(manifest: dict[str, object]) -> dict[str, object]:
    calibration = load_json(ROOT / "data/generated/woshi_calibration_context.json")
    wind_context = load_json(ROOT / "data/generated/woshi_wind_context.json")
    latest_forecast_path = ROOT / "data/generated/woshi_aggregate_forecast_latest.json"
    latest_forecast = load_json(latest_forecast_path) if latest_forecast_path.exists() else {}

    return {
        "case_id": "woshi_fed_chair",
        "generated_at": manifest["generated_at"],
        "as_of": calibration.get("as_of"),
        "agent_start_here": [
            "data/context/agent_data_pack.json",
            "data/MANIFEST.json",
            "data/generated/woshi_calibration_context.json",
        ],
        "hard_rules": [
            "FRED SP500 is the resolution price source for DD_entry_6m and MDD_path_6m.",
            "Wind is a paid supplementary market-state layer, not a public resolution source.",
            "Warsh remains conditional unless the official-status ledger resolves T0 from Federal Reserve or White House sources.",
            "Do not use social-media charts as source of truth.",
            "Do not fill NA Fed-chair transition rows without an explicitly labeled alternate price source.",
        ],
        "resolution": calibration.get("resolution", {}),
        "source_coverage": calibration.get("source_coverage", {}),
        "rolling_126_obs_baseline": calibration.get("rolling_126_obs_baseline", {}),
        "latest_aggregate_forecast": {
            "path": "data/generated/woshi_aggregate_forecast_latest.json",
            "status": latest_forecast.get("status", "missing"),
            "research_grade_status": latest_forecast.get("research_grade_status", {}),
            "primary_metric": latest_forecast.get("forecast_distribution", {}).get("primary_metric", ""),
            "DD_entry_6m_quantiles": latest_forecast.get("forecast_distribution", {}).get(
                "DD_entry_6m_quantiles", {}
            ),
            "threshold_probabilities_DD_entry": latest_forecast.get("forecast_distribution", {}).get(
                "threshold_probabilities_DD_entry", {}
            ),
        },
        "current_market_snapshot": calibration.get("current_market_snapshot", {}),
        "wind_market_snapshot": calibration.get("wind_market_snapshot", {}),
        "wind_derived_indicators": calibration.get("wind_derived_indicators", {}),
        "wind_failures": wind_context.get("failures", []),
        "fed_chair_transition_table": calibration.get("fed_chair_transition_table", []),
        "extended_spx_layer": calibration.get("extended_spx_layer", {}),
        "warsh_official_status": calibration.get("warsh_official_status", {}),
        "public_supplements": calibration.get("public_supplements", {}),
        "series_coverage_csv": "data/normalized/market/series_coverage.csv",
        "dataset_index": {
            item["id"]: {
                "path": item["path"],
                "rows": item.get("rows"),
                "date_range": item.get("date_range"),
                "source_layer": item.get("source_layer"),
                "agent_use": item.get("agent_use"),
                "do_not_use_for": item.get("do_not_use_for"),
            }
            for item in manifest["csv_tables"]
        },
        "question_inputs": {
            "current_factor_cards": "data/questions/woshi-factor-card-prompts-v2.jsonl",
            "capital_flow_source_scout": "data/questions/woshi-capital-flow-source-scout-prompts.jsonl",
            "legacy_source_scout": "data/questions/woshi-source-scout-prompts.jsonl",
        },
        "refresh_commands": {
            "public_database": "./scripts/build_woshi_local_database.py --as-of YYYY-MM-DD",
            "public_database_offline": "./scripts/build_woshi_local_database.py --as-of YYYY-MM-DD --offline",
            "wind_supplement": "MCP_WIND_REMOTE_URL=<url> MCP_WIND_AUTH_TOKEN=<token> ./scripts/fetch_woshi_wind.py --as-of YYYY-MM-DD --lookback-days 365",
            "catalog": "./scripts/refresh_data_catalog.py",
            "aggregate_forecast": "./scripts/build_woshi_aggregate_forecast.py --as-of YYYY-MM-DD",
            "capital_flow_source_scout_prompts": "./scripts/build_woshi_source_scout_prompts.py --as-of YYYY-MM-DD",
            "factor_card_prompts": "./scripts/build_woshi_factor_contexts.py --as-of YYYY-MM-DD",
        },
    }


def build_manifest() -> dict[str, object]:
    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    csv_tables = [csv_summary(spec) for spec in TABLES]
    json_artifacts = [
        json_summary(spec)
        for spec in JSON_ARTIFACTS
        if (ROOT / spec["path"]).exists() and spec["id"] != "agent_data_pack"
    ]

    raw_roots = []
    for path in sorted((DATA / "raw").glob("*")):
        if not path.is_dir():
            continue
        files = [p for p in path.rglob("*") if p.is_file()]
        raw_roots.append(
            {
                "path": rel(path),
                "file_count": len(files),
                "bytes": sum(p.stat().st_size for p in files),
            }
        )

    return {
        "case_id": "woshi_fed_chair",
        "generated_at": generated_at,
        "root": str(ROOT),
        "database_contract": {
            "raw": "append-only source snapshots",
            "normalized": "source-native ledgers derived from raw",
            "context": "compact human/agent-readable snapshots",
            "generated": "agent/report bundles derived from normalized data",
        },
        "priority_read_order": [
            "data/context/agent_data_pack.json",
            "data/MANIFEST.json",
            "data/generated/woshi_calibration_context.json",
            "data/normalized/market/current_market_snapshot.csv",
            "data/normalized/market/wind_market_snapshot.csv",
        ],
        "csv_tables": csv_tables,
        "json_artifacts": json_artifacts,
        "raw_roots": raw_roots,
        "caveats": [
            "Public FRED SP500 graph CSV currently begins around 2016-05-16 in this local build.",
            "Wind data is paid-project data and should not be represented as public source evidence.",
            "FRED and Wind can be compared, but do not silently mix them inside a single resolution formula.",
        ],
    }


def build_readme(manifest: dict[str, object]) -> str:
    lines = [
        "# finance_woshi Data Catalog",
        "",
        f"Generated: `{manifest['generated_at']}`",
        "",
        "This directory is the local evidence database for the Warsh/Fed-chair drawdown forecast. Agents should treat it as the source-bounded starting point, not as a loose cache.",
        "",
        "## Agent Start Here",
        "",
        "1. Read `data/context/agent_data_pack.json` first.",
        "2. Read `data/MANIFEST.json` for row counts, hashes, and table roles.",
        "3. Read `data/generated/woshi_calibration_context.json` for the full current bundle.",
        "4. Only then open large ledgers under `data/normalized/**` if a task needs row-level evidence.",
        "",
        "Hard rule: FRED `SP500` is the resolution source. Wind is a paid supplementary market-state layer.",
        "",
        "For mixed long-form tables, use `data/normalized/market/series_coverage.csv` to check per-series coverage before making claims. For example, broad FRED rows include older rates history, while the local FRED `SP500` layer starts in 2016.",
        "",
        "## Table Index",
        "",
        "| Table | Rows | Date range | Source layer | Agent use |",
        "|---|---:|---|---|---|",
    ]
    for item in manifest["csv_tables"]:
        date_range = item.get("date_range", ["", ""])
        if isinstance(date_range, list) and len(date_range) == 2:
            date_text = f"{date_range[0]} to {date_range[1]}"
        else:
            date_text = ""
        lines.append(
            f"| `{item['path']}` | {item['rows']} | {date_text} | {item['source_layer']} | {item['agent_use']} |"
        )

    lines.extend(
        [
            "",
            "## Refresh Commands",
            "",
            "Public/FRED + FactSet layer:",
            "",
            "```bash",
            "./scripts/build_woshi_local_database.py --as-of YYYY-MM-DD",
            "./scripts/build_woshi_local_database.py --as-of YYYY-MM-DD --offline",
            "```",
            "",
            "Wind paid-data supplement:",
            "",
            "```bash",
            "MCP_WIND_REMOTE_URL=<wind-mcp-url> MCP_WIND_AUTH_TOKEN=<token> \\",
            "./scripts/fetch_woshi_wind.py --as-of YYYY-MM-DD --lookback-days 365",
            "```",
            "",
            "Refresh this catalog after either data script:",
            "",
            "```bash",
            "./scripts/refresh_data_catalog.py",
            "```",
            "",
            "## Source Discipline",
            "",
            "- Do not cite Wind as public evidence.",
            "- Do not fill `NA` Fed-chair transition rows without a labeled alternate price layer.",
            "- Do not use social-media charts as source of truth.",
            "- Do not make Warsh `T0` factual until official Federal Reserve or White House evidence exists.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    series_coverage_rows = build_series_coverage_rows()
    write_csv(
        SERIES_COVERAGE_PATH,
        series_coverage_rows,
        [
            "source_id",
            "entity_id",
            "label",
            "category",
            "unit",
            "source_name",
            "source_url",
            "first_date",
            "last_date",
            "observations",
            "latest_value",
            "latest_date",
            "retrieved_at",
            "source_hash",
            "raw_path",
            "caveat",
        ],
    )

    manifest = build_manifest()
    agent_pack = build_agent_pack(manifest)

    agent_pack_path = DATA / "context" / "agent_data_pack.json"
    write_json(agent_pack_path, agent_pack)

    # Recompute JSON artifact summaries now that agent_data_pack exists.
    manifest["json_artifacts"] = [
        json_summary(spec)
        for spec in JSON_ARTIFACTS
        if (ROOT / spec["path"]).exists()
    ]

    manifest_path = DATA / "MANIFEST.json"
    readme_path = DATA / "README.md"
    write_json(manifest_path, manifest)
    write_text(readme_path, build_readme(manifest))

    print(
        json.dumps(
            {
                "ok": True,
                "generated_at": manifest["generated_at"],
                "csv_tables": len(manifest["csv_tables"]),
                "json_artifacts": len(manifest["json_artifacts"]),
                "outputs": {
                    "manifest": rel(manifest_path),
                    "readme": rel(readme_path),
                    "agent_pack": rel(agent_pack_path),
                },
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
