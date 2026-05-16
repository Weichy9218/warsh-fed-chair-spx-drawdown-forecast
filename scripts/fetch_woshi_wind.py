#!/usr/bin/env python3
"""Fetch Wind supplementary market data for the Warsh forecast database.

Wind is treated as a paid, auditable supplement to the public FRED layer.
It broadens market-state coverage, but it does not replace the FRED SP500
series used by the forecast resolution formula.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import csv
import hashlib
import io
import json
import math
import os
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GALAXY_REPO = Path(
    "/Users/weichy/Desktop/Doing-Right-Things/FutureX/papers/galaxy-selfevolve"
)
TRANSFORM_VERSION = "wind_supplement_v1"


def maybe_reexec_with_galaxy_python() -> None:
    if os.getenv("WOSHI_WIND_NO_REEXEC", "").strip() == "1":
        return

    galaxy_repo = Path(os.getenv("GALAXY_REPO", str(DEFAULT_GALAXY_REPO))).expanduser()
    wind_python = Path(
        os.getenv("WOSHI_WIND_PYTHON", str(galaxy_repo / ".venv" / "bin" / "python"))
    ).expanduser()
    if not wind_python.exists():
        return

    current = Path(os.path.abspath(sys.executable))
    target = Path(os.path.abspath(str(wind_python)))
    if current == target:
        return

    os.environ["WOSHI_WIND_NO_REEXEC"] = "1"
    os.execv(str(target), [str(target), str(Path(__file__).resolve()), *sys.argv[1:]])


maybe_reexec_with_galaxy_python()

GALAXY_REPO = Path(os.getenv("GALAXY_REPO", str(DEFAULT_GALAXY_REPO))).expanduser()
if str(GALAXY_REPO) not in sys.path:
    sys.path.insert(0, str(GALAXY_REPO))

try:
    from core.tools.mcp.wind_remote_proxy_client import WindRemoteProxyClient
except ModuleNotFoundError as exc:
    raise SystemExit(
        "Cannot import galaxy-selfevolve WindRemoteProxyClient. "
        "Set GALAXY_REPO to the galaxy-selfevolve checkout or run with its .venv Python."
    ) from exc


@dataclass(frozen=True)
class WindSeries:
    code: str
    label: str
    category: str
    unit: str
    caveat: str
    field: str = "close"
    options: str = "Period=D"


WIND_SERIES: list[WindSeries] = [
    WindSeries(
        "SPX.GI",
        "S&P 500 Index",
        "equity_index",
        "index",
        "Wind cross-check for the FRED SP500 resolution layer; not the resolution source.",
    ),
    WindSeries("NDX.GI", "NASDAQ 100 Index", "equity_index", "index", "Growth/mega-cap benchmark."),
    WindSeries("IXIC.GI", "NASDAQ Composite Index", "equity_index", "index", "Broad Nasdaq benchmark."),
    WindSeries("DJI.GI", "Dow Jones Industrial Average", "equity_index", "index", "Large-cap cyclical benchmark."),
    WindSeries("VIX.GI", "CBOE VIX Index", "volatility", "index", "Equity implied-volatility proxy."),
    WindSeries("SPY.P", "SPDR S&P 500 ETF", "etf", "USD", "Liquid S&P 500 ETF price proxy."),
    WindSeries("QQQ.O", "Invesco QQQ ETF", "growth_proxy", "USD", "NASDAQ 100 ETF price proxy."),
    WindSeries(
        "RSP.P",
        "Invesco S&P 500 Equal Weight ETF",
        "breadth_proxy",
        "USD",
        "Equal-weight versus cap-weight market breadth proxy.",
    ),
    WindSeries("IWM.P", "iShares Russell 2000 ETF", "small_cap_proxy", "USD", "Small-cap risk proxy."),
    WindSeries("HYG.P", "iShares iBoxx High Yield Corporate Bond ETF", "credit_proxy", "USD", "High-yield credit ETF proxy."),
    WindSeries("LQD.P", "iShares Investment Grade Corporate Bond ETF", "credit_proxy", "USD", "Investment-grade credit ETF proxy."),
    WindSeries("TLT.O", "iShares 20+ Year Treasury Bond ETF", "duration_proxy", "USD", "Long-duration Treasury ETF proxy."),
    WindSeries("IEF.O", "iShares 7-10 Year Treasury Bond ETF", "duration_proxy", "USD", "Intermediate-duration Treasury ETF proxy."),
    WindSeries("TIP.P", "iShares TIPS Bond ETF", "real_rate_proxy", "USD", "Inflation-linked Treasury ETF proxy."),
    WindSeries("XLK.P", "Technology Select Sector SPDR", "sector_etf", "USD", "S&P technology sector ETF proxy."),
    WindSeries("XLC.P", "Communication Services Select Sector SPDR", "sector_etf", "USD", "S&P communication services sector ETF proxy."),
    WindSeries("XLY.P", "Consumer Discretionary Select Sector SPDR", "sector_etf", "USD", "S&P consumer discretionary sector ETF proxy."),
    WindSeries("XLF.P", "Financial Select Sector SPDR", "sector_etf", "USD", "S&P financial sector ETF proxy."),
    WindSeries("XLE.P", "Energy Select Sector SPDR", "sector_etf", "USD", "S&P energy sector ETF proxy."),
    WindSeries("XLU.P", "Utilities Select Sector SPDR", "sector_etf", "USD", "S&P utilities sector ETF proxy."),
    WindSeries("XLV.P", "Health Care Select Sector SPDR", "sector_etf", "USD", "S&P health care sector ETF proxy."),
    WindSeries("XLI.P", "Industrial Select Sector SPDR", "sector_etf", "USD", "S&P industrial sector ETF proxy."),
    WindSeries("XLP.P", "Consumer Staples Select Sector SPDR", "sector_etf", "USD", "S&P consumer staples sector ETF proxy."),
    WindSeries("XLB.P", "Materials Select Sector SPDR", "sector_etf", "USD", "S&P materials sector ETF proxy."),
    WindSeries("XLRE.P", "Real Estate Select Sector SPDR", "sector_etf", "USD", "S&P real estate sector ETF proxy."),
    WindSeries("AAPL.O", "Apple Inc.", "mag7_single_name", "USD", "Mega-cap single-name proxy."),
    WindSeries("MSFT.O", "Microsoft Corp.", "mag7_single_name", "USD", "Mega-cap single-name proxy."),
    WindSeries("NVDA.O", "NVIDIA Corp.", "mag7_single_name", "USD", "Mega-cap single-name proxy."),
    WindSeries("AMZN.O", "Amazon.com Inc.", "mag7_single_name", "USD", "Mega-cap single-name proxy."),
    WindSeries("GOOGL.O", "Alphabet Inc. Class A", "mag7_single_name", "USD", "Mega-cap single-name proxy."),
    WindSeries("META.O", "Meta Platforms Inc.", "mag7_single_name", "USD", "Mega-cap single-name proxy."),
    WindSeries("TSLA.O", "Tesla Inc.", "mag7_single_name", "USD", "Mega-cap single-name proxy."),
]


DERIVED_RATIOS = [
    ("QQQ.O", "SPY.P", "growth_vs_sp500_proxy", "QQQ / SPY"),
    ("RSP.P", "SPY.P", "equal_weight_vs_cap_weight_proxy", "RSP / SPY"),
    ("IWM.P", "SPY.P", "small_cap_vs_sp500_proxy", "IWM / SPY"),
    ("HYG.P", "LQD.P", "hy_credit_vs_ig_credit_proxy", "HYG / LQD"),
    ("XLK.P", "SPY.P", "technology_sector_vs_sp500_proxy", "XLK / SPY"),
    ("TLT.O", "IEF.O", "long_duration_vs_intermediate_duration_proxy", "TLT / IEF"),
]


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def write_text(path: Path, text: str) -> None:
    ensure_dir(path.parent)
    path.write_text(text, encoding="utf-8")


def write_json(path: Path, value: object) -> None:
    write_text(path, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def write_csv(path: Path, rows: list[dict[str, object]], fieldnames: list[str]) -> None:
    ensure_dir(path.parent)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fieldnames})


def safe_token(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_")


def safe_timestamp(value: str) -> str:
    return value.replace(":", "-").replace(".", "-")


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def rel_to_root(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path.expanduser().resolve())


def parse_iso_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def yyyymmdd(value: date) -> str:
    return value.strftime("%Y%m%d")


def normalize_wind_date(value: object) -> str:
    token = str(value).strip().replace("-", "").replace("/", "")
    if re.fullmatch(r"\d{8}", token):
        return f"{token[:4]}-{token[4:6]}-{token[6:8]}"
    return str(value).strip()


def parse_float(value: object) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if text in {"", ".", "NA", "NaN", "None", "nan"}:
        return None
    try:
        parsed = float(text)
    except ValueError:
        return None
    if math.isnan(parsed):
        return None
    return parsed


def wind_source_uri(series: WindSeries, begin: str, end: str) -> str:
    query = urlencode(
        {
            "codes": series.code,
            "fields": series.field,
            "beginTime": begin,
            "endTime": end,
            "options": series.options,
        }
    )
    return f"wind://wind_wsd?{query}"


def unwrap_payload(payload: dict[str, Any]) -> dict[str, Any]:
    inner = payload.get("data")
    if isinstance(inner, dict):
        return inner
    return payload


def payload_error(payload: object) -> str | None:
    if not isinstance(payload, dict):
        return "non_dict_payload"
    if payload.get("success") is False:
        return str(payload.get("error") or payload.get("message") or "success_false")
    if payload.get("error"):
        return str(payload.get("error"))
    for candidate in (payload, unwrap_payload(payload)):
        error_code = candidate.get("ErrorCode") if isinstance(candidate, dict) else None
        if isinstance(error_code, (int, float)) and error_code not in (0, None):
            return f"ErrorCode:{error_code}"
    return None


def extract_local_path(payload: dict[str, Any]) -> Path | None:
    inner = unwrap_payload(payload)
    candidates: list[Any] = [
        inner.get("client_save_path"),
        inner.get("local_save_path"),
        inner.get("collection_path"),
    ]
    data_ref = inner.get("data_reference")
    if isinstance(data_ref, dict):
        candidates.append(data_ref.get("path"))
    collection_ref = inner.get("collection_data_reference")
    if isinstance(collection_ref, dict):
        candidates.append(collection_ref.get("path"))

    for candidate in candidates:
        if not isinstance(candidate, str) or not candidate.strip():
            continue
        path = Path(candidate).expanduser()
        if path.exists() and path.is_file():
            return path
    return None


def summarize_payload(payload: object) -> str:
    try:
        text = json.dumps(payload, ensure_ascii=False)
    except TypeError:
        text = str(payload)
    return text[:700]


def read_wind_csv(path: Path, series: WindSeries) -> list[dict[str, object]]:
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"{path}: missing CSV header")

        field_col = series.field.upper()
        field_lookup = {name.upper(): name for name in reader.fieldnames}
        value_col = field_lookup.get(field_col)
        if value_col is None:
            value_candidates = [name for name in reader.fieldnames if name.lower() not in {"code", "time"}]
            if not value_candidates:
                raise ValueError(f"{path}: cannot locate value column for field {series.field}")
            value_col = value_candidates[-1]

        rows: list[dict[str, object]] = []
        for row in reader:
            raw_date = row.get("time") or row.get("date") or ""
            value = parse_float(row.get(value_col))
            if value is None or not raw_date:
                continue
            rows.append(
                {
                    "code": (row.get("code") or series.code).strip(),
                    "date": normalize_wind_date(raw_date),
                    "value": value,
                    "field": value_col.upper(),
                }
            )
        rows.sort(key=lambda item: str(item["date"]))
        return rows


async def fetch_series(
    client: WindRemoteProxyClient,
    series: WindSeries,
    begin: str,
    end: str,
    raw_run_dir: Path,
    retrieved_at: str,
) -> tuple[list[dict[str, object]], dict[str, object]]:
    args = {
        "codes": series.code,
        "fields": series.field,
        "beginTime": begin,
        "endTime": end,
        "options": series.options,
    }
    text = await client.call_tool("wind_wsd", args)
    payload_path = raw_run_dir / "payloads" / f"{safe_token(series.code)}_{safe_token(series.field)}.json"
    write_text(payload_path, text + ("\n" if not text.endswith("\n") else ""))

    try:
        payload: object = json.loads(text)
    except json.JSONDecodeError as exc:
        return [], {
            "code": series.code,
            "label": series.label,
            "category": series.category,
            "field": series.field.upper(),
            "fetch_status": "failed",
            "error": f"invalid_json_payload:{exc}",
            "payload_path": rel_to_root(payload_path),
        }

    error = payload_error(payload)
    local_path = extract_local_path(payload) if isinstance(payload, dict) else None
    if error is not None or local_path is None:
        return [], {
            "code": series.code,
            "label": series.label,
            "category": series.category,
            "field": series.field.upper(),
            "fetch_status": "failed",
            "error": error or "missing_materialized_local_csv",
            "payload_path": rel_to_root(payload_path),
            "payload_preview": summarize_payload(payload),
        }

    try:
        parsed_rows = read_wind_csv(local_path, series)
    except (OSError, ValueError) as exc:
        return [], {
            "code": series.code,
            "label": series.label,
            "category": series.category,
            "field": series.field.upper(),
            "fetch_status": "failed",
            "error": f"csv_parse_failed:{exc}",
            "payload_path": rel_to_root(payload_path),
            "raw_path": rel_to_root(local_path),
        }

    source_hash = sha256_file(local_path)
    source_url = wind_source_uri(series, begin, end)
    normalized_rows = [
        {
            "source_id": "wind_wsd",
            "code": series.code,
            "label": series.label,
            "category": series.category,
            "field": row["field"],
            "date": row["date"],
            "value": row["value"],
            "unit": series.unit,
            "source_name": "Wind paid database",
            "source_url": source_url,
            "retrieved_at": retrieved_at,
            "source_hash": source_hash,
            "raw_path": rel_to_root(local_path),
            "payload_path": rel_to_root(payload_path),
            "fetch_status": "downloaded",
            "transform_version": TRANSFORM_VERSION,
            "caveat": series.caveat,
        }
        for row in parsed_rows
    ]

    coverage = {
        "code": series.code,
        "label": series.label,
        "category": series.category,
        "field": series.field.upper(),
        "fetch_status": "downloaded",
        "observations": len(parsed_rows),
        "first_date": parsed_rows[0]["date"] if parsed_rows else "",
        "last_date": parsed_rows[-1]["date"] if parsed_rows else "",
        "source_url": source_url,
        "source_hash": source_hash,
        "raw_path": rel_to_root(local_path),
        "payload_path": rel_to_root(payload_path),
        "caveat": series.caveat,
    }
    return normalized_rows, coverage


def build_snapshot_rows(normalized_rows: list[dict[str, object]]) -> list[dict[str, object]]:
    by_code: dict[str, list[dict[str, object]]] = {}
    for row in normalized_rows:
        by_code.setdefault(str(row["code"]), []).append(row)

    snapshot_rows: list[dict[str, object]] = []
    for code in sorted(by_code):
        rows = sorted(by_code[code], key=lambda row: str(row["date"]))
        latest = rows[-1]
        item_id = "WIND_" + re.sub(r"[^A-Za-z0-9]+", "_", code).strip("_").upper() + "_CLOSE"
        snapshot_rows.append(
            {
                "item_id": item_id,
                "code": code,
                "label": latest["label"],
                "category": latest["category"],
                "field": latest["field"],
                "value": latest["value"],
                "unit": latest["unit"],
                "date": latest["date"],
                "source_name": latest["source_name"],
                "source_url": latest["source_url"],
                "retrieved_at": latest["retrieved_at"],
                "source_hash": latest["source_hash"],
                "raw_path": latest["raw_path"],
                "payload_path": latest["payload_path"],
                "fetch_status": latest["fetch_status"],
                "transform_version": latest["transform_version"],
                "caveat": latest["caveat"],
            }
        )
    return snapshot_rows


def build_derived_ratio_rows(
    normalized_rows: list[dict[str, object]],
    retrieved_at: str,
) -> list[dict[str, object]]:
    values_by_code: dict[str, dict[str, float]] = {}
    for row in normalized_rows:
        value = parse_float(row.get("value"))
        if value is None:
            continue
        values_by_code.setdefault(str(row["code"]), {})[str(row["date"])] = value

    ratio_rows: list[dict[str, object]] = []
    for numerator, denominator, item_id, label in DERIVED_RATIOS:
        numerator_values = values_by_code.get(numerator, {})
        denominator_values = values_by_code.get(denominator, {})
        common_dates = sorted(set(numerator_values) & set(denominator_values))
        if not common_dates:
            continue

        latest_date = common_dates[-1]
        denominator_latest = denominator_values[latest_date]
        if denominator_latest == 0:
            continue
        latest_ratio = numerator_values[latest_date] / denominator_latest

        change_20_obs_pct: float | str = ""
        if len(common_dates) >= 21:
            prior_date = common_dates[-21]
            prior_denominator = denominator_values[prior_date]
            if prior_denominator != 0:
                prior_ratio = numerator_values[prior_date] / prior_denominator
                if prior_ratio != 0:
                    change_20_obs_pct = round(100.0 * (latest_ratio / prior_ratio - 1.0), 6)

        ratio_rows.append(
            {
                "item_id": item_id,
                "label": label,
                "numerator_code": numerator,
                "denominator_code": denominator,
                "date": latest_date,
                "value": round(latest_ratio, 8),
                "unit": "ratio",
                "change_20_obs_pct": change_20_obs_pct,
                "retrieved_at": retrieved_at,
                "source_name": "Wind paid database",
                "source_codes": f"{numerator},{denominator}",
                "transform_version": TRANSFORM_VERSION,
                "caveat": "Derived locally from Wind close series; not a resolution source.",
            }
        )
    return ratio_rows


def patch_calibration_context(wind_context: dict[str, object]) -> None:
    context_path = ROOT / "data" / "generated" / "woshi_calibration_context.json"
    if not context_path.exists():
        return

    context = json.loads(context_path.read_text(encoding="utf-8"))
    context["wind_market_snapshot"] = wind_context.get("latest_snapshot", {})
    context["wind_series_coverage"] = wind_context.get("series_coverage", {})
    context["wind_derived_indicators"] = wind_context.get("derived_indicators", {})
    context["wind_failures"] = wind_context.get("failures", [])
    context.setdefault("files", {}).update(wind_context.get("files", {}))

    caveats = context.setdefault("caveats", [])
    wind_caveat = (
        "Wind is a paid supplementary market-data layer. Keep FRED SP500 as the stated "
        "resolution source unless the forecast question is explicitly redefined."
    )
    if wind_caveat not in caveats:
        caveats.append(wind_caveat)
    write_json(context_path, context)


def load_existing_wind_context() -> dict[str, object] | None:
    path = ROOT / "data" / "generated" / "woshi_wind_context.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def configure_wind_environment(raw_run_dir: Path) -> None:
    os.environ.setdefault("MCP_WIND_ENABLED", "1")
    os.environ.setdefault("MCP_WIND_TRANSPORT", "streamable-http")
    os.environ.setdefault("MCP_WIND_EXPOSE_SERVER_PATHS", "0")
    os.environ.setdefault("MCP_WIND_DISABLE_PROXY", "true")
    os.environ.setdefault("MCP_WIND_CONNECT_TIMEOUT_SECONDS", "20")
    os.environ.setdefault("MCP_WIND_TOOL_CALL_TIMEOUT_SECONDS", "60")
    os.environ.setdefault("DATA_DIR", str(ROOT / "data"))
    os.environ.setdefault("WIND_PATH", str(ROOT / "data" / "Wind"))
    os.environ["MCP_WIND_CLIENT_OUTPUT_PATH"] = str(raw_run_dir)

    if not os.getenv("MCP_WIND_REMOTE_URL", "").strip():
        raise SystemExit(
            "MCP_WIND_REMOTE_URL is required for Wind fetches. "
            "Set it in the environment together with MCP_WIND_AUTH_TOKEN."
        )


def select_series(codes: str) -> list[WindSeries]:
    if not codes.strip():
        return WIND_SERIES
    requested = {part.strip().upper() for part in codes.split(",") if part.strip()}
    selected = [series for series in WIND_SERIES if series.code.upper() in requested]
    missing = sorted(requested - {series.code.upper() for series in selected})
    if missing:
        raise SystemExit(f"Unknown Wind code(s) in --codes: {', '.join(missing)}")
    return selected


async def run_fetch(args: argparse.Namespace) -> int:
    as_of_date = parse_iso_date(args.as_of)
    begin = yyyymmdd(as_of_date - timedelta(days=args.lookback_days))
    end = yyyymmdd(as_of_date)
    retrieved_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    raw_run_dir = Path(args.client_output_dir).expanduser() if args.client_output_dir else (
        ROOT / "data" / "raw" / "wind" / safe_timestamp(retrieved_at)
    )
    if not raw_run_dir.is_absolute():
        raw_run_dir = ROOT / raw_run_dir
    ensure_dir(raw_run_dir)
    configure_wind_environment(raw_run_dir)

    normalized_market = ROOT / "data" / "normalized" / "market"
    context_dir = ROOT / "data" / "context"
    generated_dir = ROOT / "data" / "generated"

    selected_series = select_series(args.codes)
    client = WindRemoteProxyClient()
    normalized_rows: list[dict[str, object]] = []
    coverage_rows: list[dict[str, object]] = []
    failures: list[dict[str, object]] = []

    try:
        for series in selected_series:
            try:
                rows, coverage = await fetch_series(client, series, begin, end, raw_run_dir, retrieved_at)
            except Exception as exc:
                rows = []
                coverage = {
                    "code": series.code,
                    "label": series.label,
                    "category": series.category,
                    "field": series.field.upper(),
                    "fetch_status": "failed",
                    "error": str(exc),
                }
            if rows:
                normalized_rows.extend(rows)
                coverage_rows.append(coverage)
                print(f"[wind] {series.code}: {len(rows)} rows", file=sys.stderr)
            else:
                failures.append(coverage)
                print(f"[wind] {series.code}: failed - {coverage.get('error', 'unknown')}", file=sys.stderr)
    finally:
        close_stderr = io.StringIO()
        with contextlib.redirect_stderr(close_stderr):
            try:
                await client.close()
            except BaseException:
                pass
        unexpected_close_lines = [
            line
            for line in close_stderr.getvalue().splitlines()
            if "Attempted to exit cancel scope in a different task" not in line
            and "Error closing wind proxy transport" not in line
        ]
        if unexpected_close_lines:
            print("\n".join(unexpected_close_lines), file=sys.stderr)

    if not normalized_rows:
        raise SystemExit("No Wind rows were fetched successfully.")

    snapshot_rows = build_snapshot_rows(normalized_rows)
    ratio_rows = build_derived_ratio_rows(normalized_rows, retrieved_at)

    wind_series_csv = normalized_market / "wind_series.csv"
    wind_snapshot_csv = normalized_market / "wind_market_snapshot.csv"
    wind_ratios_csv = normalized_market / "wind_derived_indicators.csv"

    write_csv(
        wind_series_csv,
        normalized_rows,
        [
            "source_id",
            "code",
            "label",
            "category",
            "field",
            "date",
            "value",
            "unit",
            "source_name",
            "source_url",
            "retrieved_at",
            "source_hash",
            "raw_path",
            "payload_path",
            "fetch_status",
            "transform_version",
            "caveat",
        ],
    )
    write_csv(
        wind_snapshot_csv,
        snapshot_rows,
        [
            "item_id",
            "code",
            "label",
            "category",
            "field",
            "value",
            "unit",
            "date",
            "source_name",
            "source_url",
            "retrieved_at",
            "source_hash",
            "raw_path",
            "payload_path",
            "fetch_status",
            "transform_version",
            "caveat",
        ],
    )
    write_csv(
        wind_ratios_csv,
        ratio_rows,
        [
            "item_id",
            "label",
            "numerator_code",
            "denominator_code",
            "date",
            "value",
            "unit",
            "change_20_obs_pct",
            "retrieved_at",
            "source_name",
            "source_codes",
            "transform_version",
            "caveat",
        ],
    )

    latest_snapshot = {
        str(row["code"]): {
            "item_id": row["item_id"],
            "label": row["label"],
            "category": row["category"],
            "field": row["field"],
            "value": row["value"],
            "unit": row["unit"],
            "date": row["date"],
            "source_name": row["source_name"],
            "source_url": row["source_url"],
            "retrieved_at": row["retrieved_at"],
            "source_hash": row["source_hash"],
            "raw_path": row["raw_path"],
            "caveat": row["caveat"],
        }
        for row in snapshot_rows
    }
    derived_indicators = {
        str(row["item_id"]): {
            "label": row["label"],
            "value": row["value"],
            "unit": row["unit"],
            "date": row["date"],
            "change_20_obs_pct": row["change_20_obs_pct"],
            "source_codes": row["source_codes"],
            "caveat": row["caveat"],
        }
        for row in ratio_rows
    }

    wind_context = {
        "case_id": "woshi_fed_chair",
        "generated_at": retrieved_at,
        "as_of": args.as_of,
        "timezone": "Asia/Shanghai",
        "source_layer": {
            "name": "Wind paid database supplement",
            "client": "galaxy-selfevolve core.tools.mcp.wind_remote_proxy_client.WindRemoteProxyClient",
            "galaxy_repo": str(GALAXY_REPO),
            "transport": os.getenv("MCP_WIND_TRANSPORT", ""),
            "remote_url_configured": bool(os.getenv("MCP_WIND_REMOTE_URL", "").strip()),
            "token_configured": bool(os.getenv("MCP_WIND_AUTH_TOKEN", "").strip()),
        },
        "requested_window": {
            "beginTime": begin,
            "endTime": end,
            "lookback_days": args.lookback_days,
            "field": "close",
            "options": "Period=D",
        },
        "series_coverage": {str(row["code"]): row for row in coverage_rows},
        "latest_snapshot": latest_snapshot,
        "derived_indicators": derived_indicators,
        "failures": failures,
        "files": {
            "wind_series_csv": rel_to_root(wind_series_csv),
            "wind_market_snapshot_csv": rel_to_root(wind_snapshot_csv),
            "wind_derived_indicators_csv": rel_to_root(wind_ratios_csv),
            "wind_market_snapshot_json": "data/context/wind_market_snapshot.json",
            "wind_context_json": "data/generated/woshi_wind_context.json",
            "wind_raw_run_dir": rel_to_root(raw_run_dir),
        },
        "caveats": [
            "Wind is a paid-project supplementary source; do not cite it as a public resolution source.",
            "Wind close-series code coverage is best-effort. Failed codes are logged and not imputed.",
            "FRED SP500 remains the explicit resolution source for DD_entry_6m and MDD_path_6m unless the question is rewritten.",
        ],
    }

    write_json(context_dir / "wind_market_snapshot.json", latest_snapshot)
    write_json(generated_dir / "woshi_wind_context.json", wind_context)
    patch_calibration_context(wind_context)

    print(
        json.dumps(
            {
                "ok": True,
                "as_of": args.as_of,
                "retrieved_at": retrieved_at,
                "beginTime": begin,
                "endTime": end,
                "series_requested": len(selected_series),
                "series_succeeded": len(coverage_rows),
                "series_failed": len(failures),
                "normalized_rows": len(normalized_rows),
                "derived_indicators": len(ratio_rows),
                "outputs": wind_context["files"],
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", default=datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat())
    parser.add_argument("--lookback-days", type=int, default=365)
    parser.add_argument(
        "--codes",
        default="",
        help="Optional comma-separated subset from the configured Wind code list.",
    )
    parser.add_argument(
        "--client-output-dir",
        default="",
        help="Override MCP_WIND_CLIENT_OUTPUT_PATH. Defaults to data/raw/wind/<retrieved_at>.",
    )
    args = parser.parse_args(argv)
    if args.lookback_days <= 0:
        raise SystemExit("--lookback-days must be positive")
    return asyncio.run(run_fetch(args))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
