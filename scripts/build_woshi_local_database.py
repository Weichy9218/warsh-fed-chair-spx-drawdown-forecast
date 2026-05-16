#!/usr/bin/env python3
"""Build the local Warsh/Fed-chair forecast evidence database.

The script follows the file-database pattern used by the Hormuz interface:
raw source snapshots are saved first, normalized tables are derived from
those raw files, and generated/context JSON bundles are the inputs intended
for forecast agents.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable
from urllib.error import URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
FRED_GRAPH_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
FRED_SERIES_URL = "https://fred.stlouisfed.org/series/{series_id}"
FED_CHAIR_SOURCE_URL = "https://www.federalreserve.gov/aboutthefed/bios/board/boardmembership.htm"
FACTSET_URL = (
    "https://advantage.factset.com/hubfs/Website/Resources%20Section/"
    "Research%20Desk/Earnings%20Insight/EarningsInsight_050826.pdf"
)

WINDOW_OBS = 126


@dataclass(frozen=True)
class FredSeries:
    series_id: str
    label: str
    unit: str
    source_name: str
    caveat: str


FRED_SERIES = [
    FredSeries(
        "SP500",
        "S&P 500",
        "index",
        "FRED / S&P Dow Jones Indices LLC",
        "Resolution price source for DD_entry_6m. Public FRED graph endpoint currently exposes about 10 years of history.",
    ),
    FredSeries(
        "VIXCLS",
        "CBOE Volatility Index: VIX",
        "index",
        "FRED / CBOE",
        "Options-implied volatility proxy; daily close.",
    ),
    FredSeries(
        "DGS10",
        "10-Year Treasury Constant Maturity Rate",
        "percent",
        "FRED / Board of Governors H.15",
        "Nominal long-rate anchor for duration and term-premium risk.",
    ),
    FredSeries(
        "DGS2",
        "2-Year Treasury Constant Maturity Rate",
        "percent",
        "FRED / Board of Governors H.15",
        "Front-end Treasury-rate anchor for policy-path repricing.",
    ),
    FredSeries(
        "T10Y2Y",
        "10-Year Treasury Minus 2-Year Treasury Spread",
        "percent",
        "FRED / Board of Governors H.15",
        "Yield-curve slope proxy; complements locally computed DGS10-DGS2.",
    ),
    FredSeries(
        "DFII10",
        "10-Year Treasury Inflation-Indexed Security",
        "percent",
        "FRED / Board of Governors H.15",
        "Real-yield anchor; starts in 2003.",
    ),
    FredSeries(
        "T10YIE",
        "10-Year Breakeven Inflation Rate",
        "percent",
        "FRED / Federal Reserve Bank of St. Louis",
        "Market-implied long-horizon inflation compensation proxy.",
    ),
    FredSeries(
        "T5YIE",
        "5-Year Breakeven Inflation Rate",
        "percent",
        "FRED / Federal Reserve Bank of St. Louis",
        "Market-implied medium-horizon inflation compensation proxy.",
    ),
    FredSeries(
        "DFF",
        "Effective Federal Funds Rate",
        "percent",
        "FRED / Board of Governors H.15",
        "Policy-rate anchor; daily effective fed funds rate.",
    ),
    FredSeries(
        "BAMLH0A0HYM2",
        "ICE BofA US High Yield Index Option-Adjusted Spread",
        "percent",
        "FRED / ICE Data Indices, LLC",
        "High-yield credit stress proxy. FRED public history may be license-limited.",
    ),
    FredSeries(
        "BAMLC0A0CM",
        "ICE BofA US Corporate Index Option-Adjusted Spread",
        "percent",
        "FRED / ICE Data Indices, LLC",
        "Investment-grade credit spread proxy. FRED public history may be license-limited.",
    ),
    FredSeries(
        "WALCL",
        "Federal Reserve total assets",
        "millions USD",
        "FRED / Board of Governors H.4.1",
        "Fed balance-sheet/liquidity context; weekly Wednesday level.",
    ),
    FredSeries(
        "WRESBAL",
        "Reserve Balances with Federal Reserve Banks",
        "millions USD",
        "FRED / Board of Governors H.4.1",
        "Bank-reserve liquidity context; weekly Wednesday level.",
    ),
    FredSeries(
        "RRPONTSYD",
        "Overnight Reverse Repurchase Agreements: Treasury Securities Sold by the Federal Reserve",
        "billions USD",
        "FRED / Federal Reserve Bank of New York",
        "RRP drain/source context for liquidity state.",
    ),
    FredSeries(
        "WTREGEN",
        "U.S. Treasury General Account",
        "millions USD",
        "FRED / U.S. Treasury / Board of Governors H.4.1",
        "Treasury cash balance proxy; higher TGA can drain reserves at the margin.",
    ),
    FredSeries(
        "NFCI",
        "Chicago Fed National Financial Conditions Index",
        "index",
        "FRED / Federal Reserve Bank of Chicago",
        "Broad financial-conditions context; weekly.",
    ),
    FredSeries(
        "VXVCLS",
        "CBOE S&P 500 3-Month Volatility Index",
        "index",
        "FRED / CBOE",
        "Three-month implied-volatility proxy; use with VIXCLS as a VIX-curve proxy, not a 6M SPX option surface.",
    ),
]


FED_CHAIR_STARTS = [
    {
        "chair": "Marriner S. Eccles",
        "T0": "1936-02-01",
        "official_source_url": FED_CHAIR_SOURCE_URL,
        "source_note": "Federal Reserve Board membership table lists Chair service Feb. 1, 1936 - Jan. 31, 1948.",
    },
    {
        "chair": "Thomas B. McCabe",
        "T0": "1948-04-15",
        "official_source_url": FED_CHAIR_SOURCE_URL,
        "source_note": "Federal Reserve Board membership table lists Chair service Apr. 15, 1948 - Mar. 31, 1951.",
    },
    {
        "chair": "Wm. McC. Martin, Jr.",
        "T0": "1951-04-02",
        "official_source_url": FED_CHAIR_SOURCE_URL,
        "source_note": "Federal Reserve Board membership table lists Chair service Apr. 2, 1951 - Jan. 31, 1970.",
    },
    {
        "chair": "Arthur F. Burns",
        "T0": "1970-02-01",
        "official_source_url": FED_CHAIR_SOURCE_URL,
        "source_note": "Federal Reserve Board membership table lists Chair service Feb. 1, 1970 - Jan. 31, 1978.",
    },
    {
        "chair": "G. William Miller",
        "T0": "1978-03-08",
        "official_source_url": FED_CHAIR_SOURCE_URL,
        "source_note": "Federal Reserve Board membership table lists Chair service Mar. 8, 1978 - Aug. 6, 1979.",
    },
    {
        "chair": "Paul A. Volcker",
        "T0": "1979-08-06",
        "official_source_url": FED_CHAIR_SOURCE_URL,
        "source_note": "Federal Reserve Board membership table lists Chair service Aug. 6, 1979 - Aug. 11, 1987.",
    },
    {
        "chair": "Alan Greenspan",
        "T0": "1987-08-11",
        "official_source_url": FED_CHAIR_SOURCE_URL,
        "source_note": "Federal Reserve Board membership table lists Chair service Aug. 11, 1987 - Jan. 31, 2006.",
    },
    {
        "chair": "Ben S. Bernanke",
        "T0": "2006-02-01",
        "official_source_url": FED_CHAIR_SOURCE_URL,
        "source_note": "Federal Reserve Board membership table lists Chair service Feb. 1, 2006 - Jan. 31, 2014.",
    },
    {
        "chair": "Janet L. Yellen",
        "T0": "2014-02-03",
        "official_source_url": FED_CHAIR_SOURCE_URL,
        "source_note": "Federal Reserve Board membership table lists Chair service Feb. 3, 2014 - Feb. 3, 2018.",
    },
    {
        "chair": "Jerome H. Powell",
        "T0": "2018-02-05",
        "official_source_url": FED_CHAIR_SOURCE_URL,
        "source_note": "Federal Reserve Board membership table lists Chair service Feb. 5, 2018 - present.",
    },
    {
        "chair": "Kevin M. Warsh (conditional)",
        "T0": "",
        "official_source_url": FED_CHAIR_SOURCE_URL,
        "source_note": "No official first day as Federal Reserve Chair is established by this local database build.",
    },
]


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def safe_timestamp(value: str) -> str:
    return value.replace(":", "-").replace(".", "-")


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def fetch_bytes(url: str, timeout: int = 45, attempts: int = 3) -> bytes:
    curl = shutil.which("curl")
    if curl:
        try:
            return subprocess.check_output(
                [
                    curl,
                    "-L",
                    "--fail",
                    "--retry",
                    str(max(0, attempts - 1)),
                    "--connect-timeout",
                    "10",
                    "--max-time",
                    str(timeout),
                    "-sS",
                    url,
                ],
                stderr=subprocess.PIPE,
            )
        except subprocess.CalledProcessError:
            # Fall through to urllib so callers still get cache fallback with a
            # useful exception if both download paths fail.
            pass

    request = Request(url, headers={"User-Agent": "finance-woshi-local-db/1.0"})
    last_error: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            with urlopen(request, timeout=timeout) as response:
                return response.read()
        except (URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt == attempts:
                break
            time.sleep(min(2 * attempt, 5))
    assert last_error is not None
    raise last_error


def latest_file(path: Path, pattern: str) -> Path | None:
    files = sorted(path.glob(pattern))
    return files[-1] if files else None


def write_text(path: Path, text: str) -> None:
    ensure_dir(path.parent)
    path.write_text(text, encoding="utf-8")


def write_json(path: Path, value: object) -> None:
    write_text(path, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def read_json_if_exists(path: Path) -> dict[str, object] | None:
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def attach_existing_wind_context(context: dict[str, object]) -> dict[str, object]:
    wind_context = read_json_if_exists(ROOT / "data" / "generated" / "woshi_wind_context.json")
    if wind_context is None:
        return context

    context["wind_market_snapshot"] = wind_context.get("latest_snapshot", {})
    context["wind_series_coverage"] = wind_context.get("series_coverage", {})
    context["wind_derived_indicators"] = wind_context.get("derived_indicators", {})
    context["wind_failures"] = wind_context.get("failures", [])

    files = context.setdefault("files", {})
    if isinstance(files, dict) and isinstance(wind_context.get("files"), dict):
        files.update(wind_context["files"])

    caveats = context.setdefault("caveats", [])
    wind_caveat = (
        "Wind is a paid supplementary market-data layer. Keep FRED SP500 as the stated "
        "resolution source unless the forecast question is explicitly redefined."
    )
    if isinstance(caveats, list) and wind_caveat not in caveats:
        caveats.append(wind_caveat)
    return context


def attach_existing_public_supplements(context: dict[str, object]) -> dict[str, object]:
    supplement = read_json_if_exists(ROOT / "data" / "generated" / "woshi_public_supplements_context.json")
    if supplement is None:
        return context

    context["public_supplements"] = supplement
    context["warsh_official_status"] = supplement.get("warsh_official_status", {})
    context["sec_ai_capex_ocf"] = supplement.get("sec_ai_capex_ocf", {})
    context["spy_holdings"] = supplement.get("spy_holdings", {})

    files = context.setdefault("files", {})
    if isinstance(files, dict) and isinstance(supplement.get("files"), dict):
        files.update(supplement["files"])

    caveats = context.setdefault("caveats", [])
    if isinstance(caveats, list):
        for caveat in supplement.get("caveats", []):
            if isinstance(caveat, str) and caveat not in caveats:
                caveats.append(caveat)
    return context


def csv_escape_rows(path: Path, rows: list[dict[str, object]], fieldnames: list[str]) -> None:
    ensure_dir(path.parent)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fieldnames})


def parse_fred_csv(text: str, series_id: str) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    reader = csv.DictReader(text.splitlines())
    if not reader.fieldnames or "observation_date" not in reader.fieldnames:
        raise ValueError(f"{series_id}: missing observation_date column")
    value_col = series_id if series_id in reader.fieldnames else reader.fieldnames[-1]
    for row in reader:
        date = (row.get("observation_date") or "").strip()
        raw_value = (row.get(value_col) or "").strip()
        if not date:
            continue
        value: float | None
        if raw_value in {"", "."}:
            value = None
        else:
            value = float(raw_value)
        rows.append({"date": date, "value": value, "raw_value": raw_value})
    return rows


def download_fred_series(
    series: FredSeries,
    raw_root: Path,
    retrieved_at: str,
    offline: bool,
) -> tuple[list[dict[str, object]], dict[str, object]]:
    raw_dir = raw_root / "fred" / series.series_id
    ensure_dir(raw_dir)
    source_url = FRED_GRAPH_URL.format(series_id=series.series_id)
    raw_path = raw_dir / f"{safe_timestamp(retrieved_at)}.csv"
    status = "downloaded"
    error = ""

    if offline:
        existing = latest_file(raw_dir, "*.csv")
        if existing is None:
            raise FileNotFoundError(f"{series.series_id}: no cached raw CSV for offline mode")
        raw_path = existing
        data = raw_path.read_bytes()
        status = "cached"
    else:
        try:
            data = fetch_bytes(source_url)
            raw_path.write_bytes(data)
        except (URLError, TimeoutError, OSError) as exc:
            existing = latest_file(raw_dir, "*.csv")
            if existing is None:
                raise RuntimeError(f"{series.series_id}: download failed and no cache exists: {exc}") from exc
            raw_path = existing
            data = raw_path.read_bytes()
            status = "cached_after_fetch_error"
            error = str(exc)

    text = data.decode("utf-8-sig")
    parsed = parse_fred_csv(text, series.series_id)
    source_hash = sha256_bytes(data)
    meta = {
        "series_id": series.series_id,
        "label": series.label,
        "unit": series.unit,
        "source_name": series.source_name,
        "source_url": source_url,
        "series_url": FRED_SERIES_URL.format(series_id=series.series_id),
        "raw_path": str(raw_path.relative_to(ROOT)),
        "source_hash": source_hash,
        "retrieved_at": retrieved_at,
        "fetch_status": status,
        "fetch_error": error,
        "observations": len(parsed),
        "first_date": next((row["date"] for row in parsed if row["value"] is not None), ""),
        "last_date": next((row["date"] for row in reversed(parsed) if row["value"] is not None), ""),
        "caveat": series.caveat,
    }
    return parsed, meta


def quantile(values: list[float], probability: float) -> float | None:
    clean = sorted(value for value in values if not math.isnan(value))
    if not clean:
        return None
    if len(clean) == 1:
        return clean[0]
    position = probability * (len(clean) - 1)
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return clean[int(position)]
    weight = position - lower
    return clean[lower] * (1 - weight) + clean[upper] * weight


def round_or_na(value: float | None, digits: int = 3) -> float | str:
    if value is None:
        return "NA"
    return round(value, digits)


def compute_window_metrics(
    observations: list[dict[str, object]],
    start_index: int,
    window_obs: int = WINDOW_OBS,
) -> dict[str, object] | None:
    window = observations[start_index : start_index + window_obs]
    if len(window) < window_obs:
        return None
    p0 = float(window[0]["value"])
    pmin_row = min(window, key=lambda row: float(row["value"]))
    pmin = float(pmin_row["value"])
    dd_entry = 100.0 * (pmin / p0 - 1.0)

    peak = p0
    peak_date = str(window[0]["date"])
    mdd = 0.0
    mdd_peak_date = peak_date
    mdd_trough_date = peak_date
    for row in window:
        close = float(row["value"])
        date = str(row["date"])
        if close > peak:
            peak = close
            peak_date = date
        drawdown = 100.0 * (close / peak - 1.0)
        if drawdown < mdd:
            mdd = drawdown
            mdd_peak_date = peak_date
            mdd_trough_date = date

    return {
        "start_index": start_index,
        "P0_date": window[0]["date"],
        "P0": p0,
        "Pmin_date": pmin_row["date"],
        "Pmin": pmin,
        "window_end_date": window[-1]["date"],
        "DD_entry_6m": dd_entry,
        "MDD_path_6m": mdd,
        "MDD_peak_date": mdd_peak_date,
        "MDD_trough_date": mdd_trough_date,
    }


def compute_rolling_drawdowns(sp500_rows: list[dict[str, object]]) -> list[dict[str, object]]:
    observations = [row for row in sp500_rows if row["value"] is not None]
    rolling: list[dict[str, object]] = []
    for index in range(0, len(observations) - WINDOW_OBS + 1):
        metrics = compute_window_metrics(observations, index)
        if metrics is None:
            continue
        rolling.append(metrics)
    return rolling


def summarize_rolling(rolling: list[dict[str, object]]) -> dict[str, object]:
    dd_values = [float(row["DD_entry_6m"]) for row in rolling]
    mdd_values = [float(row["MDD_path_6m"]) for row in rolling]
    quantiles = {
        "q05": 0.05,
        "q10": 0.10,
        "q25": 0.25,
        "q50": 0.50,
        "q75": 0.75,
        "q90": 0.90,
        "q95": 0.95,
    }
    return {
        "window_obs": WINDOW_OBS,
        "window_count": len(rolling),
        "first_P0_date": rolling[0]["P0_date"] if rolling else "",
        "last_P0_date": rolling[-1]["P0_date"] if rolling else "",
        "dd_entry_6m_quantiles": {
            key: round_or_na(quantile(dd_values, probability), 3)
            for key, probability in quantiles.items()
        },
        "mdd_path_6m_quantiles": {
            key: round_or_na(quantile(mdd_values, probability), 3)
            for key, probability in quantiles.items()
        },
        "threshold_probabilities_dd_entry": {
            "P_le_neg5": round(sum(value <= -5.0 for value in dd_values) / len(dd_values), 4) if dd_values else "NA",
            "P_le_neg10": round(sum(value <= -10.0 for value in dd_values) / len(dd_values), 4) if dd_values else "NA",
            "P_le_neg15": round(sum(value <= -15.0 for value in dd_values) / len(dd_values), 4) if dd_values else "NA",
            "P_le_neg20": round(sum(value <= -20.0 for value in dd_values) / len(dd_values), 4) if dd_values else "NA",
            "P_le_neg30": round(sum(value <= -30.0 for value in dd_values) / len(dd_values), 4) if dd_values else "NA",
        },
        "worst_dd_entry_window": serialize_metric_row(min(rolling, key=lambda row: float(row["DD_entry_6m"]))) if rolling else None,
        "worst_mdd_path_window": serialize_metric_row(min(rolling, key=lambda row: float(row["MDD_path_6m"]))) if rolling else None,
        "coverage_note": (
            "Baseline uses only observations exposed by the public FRED SP500 CSV endpoint. "
            "As of this build, that endpoint begins in 2016, so this is not a full post-1950 S&P 500 baseline."
        ),
    }


def serialize_metric_row(row: dict[str, object]) -> dict[str, object]:
    out = dict(row)
    for key in ["P0", "Pmin", "DD_entry_6m", "MDD_path_6m"]:
        if key in out and out[key] != "":
            out[key] = round(float(out[key]), 6)
    return out


def latest_non_missing(rows: list[dict[str, object]]) -> dict[str, object] | None:
    return next((row for row in reversed(rows) if row["value"] is not None), None)


def observation_on_or_before(rows: list[dict[str, object]], target_date: str) -> dict[str, object] | None:
    return next(
        (row for row in reversed(rows) if row["value"] is not None and str(row["date"]) <= target_date),
        None,
    )


def series_change(
    rows: list[dict[str, object]],
    latest: dict[str, object],
    calendar_days: int,
) -> tuple[str, float | str]:
    latest_date = datetime.strptime(str(latest["date"]), "%Y-%m-%d").date()
    target_date = latest_date.fromordinal(latest_date.toordinal() - calendar_days).isoformat()
    prior = observation_on_or_before(rows, target_date)
    if prior is None:
        return "", "NA"
    latest_value = float(latest["value"])
    prior_value = float(prior["value"])
    return str(prior["date"]), round(latest_value - prior_value, 6)


def build_market_state_feature_rows(
    series_rows: dict[str, list[dict[str, object]]],
    series_meta: dict[str, dict[str, object]],
    retrieved_at: str,
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []

    for series in FRED_SERIES:
        latest = latest_non_missing(series_rows[series.series_id])
        if latest is None:
            continue
        prior_1m_date, change_1m = series_change(series_rows[series.series_id], latest, 30)
        prior_3m_date, change_3m = series_change(series_rows[series.series_id], latest, 90)
        meta = series_meta[series.series_id]
        rows.append(
            {
                "feature_id": f"{series.series_id}_level",
                "label": f"{series.label} latest level",
                "category": feature_category(series.series_id),
                "date": latest["date"],
                "value": latest["value"],
                "unit": series.unit,
                "change_1m": change_1m,
                "change_3m": change_3m,
                "reference_date_1m": prior_1m_date,
                "reference_date_3m": prior_3m_date,
                "source_name": meta["source_name"],
                "source_url": meta["series_url"],
                "retrieved_at": retrieved_at,
                "source_hash": meta["source_hash"],
                "raw_path": meta["raw_path"],
                "transform_version": "market_state_features_v1",
                "caveat": meta["caveat"],
            }
        )

    spread_specs = [
        ("DGS10_minus_DGS2", "10Y Treasury minus 2Y Treasury", "rates_curve", "DGS10", "DGS2", "percent"),
        ("DGS10_minus_DFF", "10Y Treasury minus effective fed funds", "rates_curve", "DGS10", "DFF", "percent"),
        ("DGS10_minus_DFII10", "10Y nominal Treasury minus 10Y real yield", "inflation_compensation", "DGS10", "DFII10", "percent"),
        ("T10YIE_minus_T5YIE", "10Y breakeven minus 5Y breakeven", "inflation_compensation", "T10YIE", "T5YIE", "percent"),
        ("BAMLH0A0HYM2_minus_BAMLC0A0CM", "HY OAS minus IG OAS", "credit", "BAMLH0A0HYM2", "BAMLC0A0CM", "percent"),
        ("VIXCLS_minus_VXVCLS", "VIX minus 3M VIX proxy", "options_vol_curve", "VIXCLS", "VXVCLS", "index"),
    ]
    for feature_id, label, category, left_id, right_id, unit in spread_specs:
        left = latest_non_missing(series_rows.get(left_id, []))
        right = latest_non_missing(series_rows.get(right_id, []))
        if left is None or right is None:
            continue
        value = round(float(left["value"]) - float(right["value"]), 6)
        source_hashes = ",".join(
            [str(series_meta[left_id]["source_hash"]), str(series_meta[right_id]["source_hash"])]
        )
        rows.append(
            {
                "feature_id": feature_id,
                "label": label,
                "category": category,
                "date": max(str(left["date"]), str(right["date"])),
                "value": value,
                "unit": unit,
                "change_1m": "NA",
                "change_3m": "NA",
                "reference_date_1m": "",
                "reference_date_3m": "",
                "source_name": "FRED / derived locally",
                "source_url": f"{series_meta[left_id]['series_url']} ; {series_meta[right_id]['series_url']}",
                "retrieved_at": retrieved_at,
                "source_hash": source_hashes,
                "raw_path": f"{series_meta[left_id]['raw_path']} ; {series_meta[right_id]['raw_path']}",
                "transform_version": "market_state_features_v1",
                "caveat": "Derived from FRED component series; use component metadata for source caveats.",
            }
        )
    return rows


def feature_category(series_id: str) -> str:
    if series_id in {"DFF", "DGS2", "DGS10", "T10Y2Y", "DFII10"}:
        return "rates"
    if series_id in {"T10YIE", "T5YIE"}:
        return "inflation_compensation"
    if series_id in {"BAMLH0A0HYM2", "BAMLC0A0CM"}:
        return "credit"
    if series_id in {"WALCL", "WRESBAL", "RRPONTSYD", "WTREGEN", "NFCI"}:
        return "liquidity_financial_conditions"
    if series_id in {"VIXCLS", "VXVCLS"}:
        return "options_volatility"
    return "market_state"


def first_observation_on_or_after(observations: list[dict[str, object]], date: str) -> tuple[int, dict[str, object]] | None:
    for index, row in enumerate(observations):
        if str(row["date"]) >= date:
            return index, row
    return None


def build_transition_rows(sp500_rows: list[dict[str, object]]) -> list[dict[str, object]]:
    observations = [row for row in sp500_rows if row["value"] is not None]
    first_date = str(observations[0]["date"]) if observations else ""
    last_date = str(observations[-1]["date"]) if observations else ""
    rows: list[dict[str, object]] = []

    for chair in FED_CHAIR_STARTS:
        t0 = chair["T0"]
        row: dict[str, object] = {
            "chair": chair["chair"],
            "T0": t0,
            "P0_date": "",
            "P0": "",
            "Pmin_date": "",
            "DD_entry_6m": "",
            "MDD_path_6m": "",
            "window_end_date": "",
            "MDD_peak_date": "",
            "MDD_trough_date": "",
            "coverage_status": "",
            "official_source_url": chair["official_source_url"],
            "source_note": chair["source_note"],
            "caveat": "",
        }
        if not t0:
            row["coverage_status"] = "unresolved_T0"
            row["caveat"] = "No official first day as Fed Chair is established for this conditional row."
        elif not first_date or t0 < first_date:
            row["coverage_status"] = "outside_fred_sp500_coverage"
            row["caveat"] = f"T0 precedes public FRED SP500 CSV coverage start ({first_date}); metric left NA."
        else:
            start = first_observation_on_or_after(observations, t0)
            if start is None:
                row["coverage_status"] = "after_latest_fred_observation"
                row["caveat"] = f"T0 is after latest local FRED SP500 observation ({last_date}); metric left NA."
            else:
                start_index, _ = start
                metrics = compute_window_metrics(observations, start_index)
                if metrics is None:
                    row["coverage_status"] = "insufficient_forward_observations"
                    row["P0_date"] = observations[start_index]["date"]
                    row["P0"] = round(float(observations[start_index]["value"]), 6)
                    row["caveat"] = f"Fewer than {WINDOW_OBS} forward FRED SP500 observations after P0; metric left NA."
                else:
                    row.update(
                        {
                            "P0_date": metrics["P0_date"],
                            "P0": round(float(metrics["P0"]), 6),
                            "Pmin_date": metrics["Pmin_date"],
                            "DD_entry_6m": round(float(metrics["DD_entry_6m"]), 6),
                            "MDD_path_6m": round(float(metrics["MDD_path_6m"]), 6),
                            "window_end_date": metrics["window_end_date"],
                            "MDD_peak_date": metrics["MDD_peak_date"],
                            "MDD_trough_date": metrics["MDD_trough_date"],
                            "coverage_status": "computed_from_fred_sp500",
                            "caveat": "Computed from public FRED SP500 observations using the project formula.",
                        }
                    )
        rows.append(row)
    return rows


def parse_extended_price_csv(path: Path) -> list[dict[str, object]]:
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"{path}: missing CSV header")
        field_lookup = {field.lower().strip(): field for field in reader.fieldnames}
        date_col = first_present(field_lookup, ["date", "observation_date", "time"])
        value_col = first_present(
            field_lookup,
            ["close", "adj close", "adj_close", "sp500", "value", "px_last", "price"],
        )
        if date_col is None or value_col is None:
            raise ValueError(
                f"{path}: need a date column and one close/value column; found {reader.fieldnames}"
            )

        rows: list[dict[str, object]] = []
        for row in reader:
            raw_date = str(row.get(date_col, "")).strip()
            raw_value = str(row.get(value_col, "")).replace(",", "").strip()
            if not raw_date or raw_value in {"", ".", "NA", "nan"}:
                continue
            try:
                normalized_date = normalize_date_token(raw_date)
                value = float(raw_value)
            except ValueError:
                continue
            rows.append({"date": normalized_date, "value": value, "raw_value": raw_value})
    rows.sort(key=lambda item: str(item["date"]))
    return rows


def first_present(mapping: dict[str, str], candidates: list[str]) -> str | None:
    for candidate in candidates:
        if candidate in mapping:
            return mapping[candidate]
    return None


def normalize_date_token(value: str) -> str:
    value = value.strip()
    for fmt in ["%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%Y%m%d"]:
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            pass
    return datetime.fromisoformat(value[:10]).date().isoformat()


def load_extended_spx_layer(
    extended_spx_csv: str,
    raw_root: Path,
    retrieved_at: str,
) -> tuple[list[dict[str, object]], dict[str, object]] | None:
    source_path: Path | None = None
    if extended_spx_csv:
        source_path = Path(extended_spx_csv).expanduser()
        if not source_path.is_absolute():
            source_path = ROOT / source_path
        if not source_path.exists():
            raise FileNotFoundError(f"extended SPX CSV not found: {source_path}")
    else:
        normalized_path = ROOT / "data" / "normalized" / "market" / "extended_spx_prices.csv"
        raw_dir = raw_root / "extended_prices" / "spx_daily_close"
        source_path = normalized_path if normalized_path.exists() else latest_file(raw_dir, "*.csv")
        if source_path is None:
            return None

    rows = parse_extended_price_csv(source_path)
    if not rows:
        raise ValueError(f"{source_path}: no parseable extended SPX rows")

    raw_dir = raw_root / "extended_prices" / "spx_daily_close"
    ensure_dir(raw_dir)
    if source_path.resolve().parent != raw_dir.resolve():
        raw_path = raw_dir / f"{safe_timestamp(retrieved_at)}-{source_path.name}"
        raw_path.write_bytes(source_path.read_bytes())
    else:
        raw_path = source_path

    data = raw_path.read_bytes()
    meta = {
        "source_id": "extended_spx_daily_close",
        "label": "S&P 500 daily close alternate history",
        "unit": "index",
        "source_name": "Existing alternate S&P 500 daily close CSV",
        "source_url": str(source_path),
        "raw_path": str(raw_path.relative_to(ROOT)),
        "source_hash": sha256_bytes(data),
        "retrieved_at": retrieved_at,
        "observations": len(rows),
        "first_date": rows[0]["date"],
        "last_date": rows[-1]["date"],
        "caveat": (
            "Alternate historical price layer for calibration and chair-transition measurement only. "
            "FRED SP500 remains the stated resolution source."
        ),
    }
    return rows, meta


def build_extended_spx_rows(
    rows: list[dict[str, object]],
    meta: dict[str, object],
) -> list[dict[str, object]]:
    return [
        {
            "source_id": meta["source_id"],
            "series_id": "SPX_EXTENDED",
            "label": meta["label"],
            "date": row["date"],
            "value": row["value"],
            "unit": meta["unit"],
            "source_name": meta["source_name"],
            "source_url": meta["source_url"],
            "retrieved_at": meta["retrieved_at"],
            "source_hash": meta["source_hash"],
            "raw_path": meta["raw_path"],
            "caveat": meta["caveat"],
        }
        for row in rows
    ]


def extract_factset_valuation(pdf_path: Path, retrieved_at: str) -> dict[str, object]:
    text_path = pdf_path.with_suffix(".txt")
    text = ""
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        subprocess.run([pdftotext, str(pdf_path), str(text_path)], check=True, capture_output=True)
        text = text_path.read_text(encoding="utf-8", errors="replace")

    valuation_text = extract_factset_valuation_text(text)
    forward_pe = match_float(r"forward 12-month P/E ratio for the S&P 500 is ([0-9]+(?:\.[0-9]+)?)", valuation_text)
    avg_5y = match_float(r"5-year average(?: of)?\s*\(?([0-9]+(?:\.[0-9]+)?)\)?", valuation_text)
    avg_10y = match_float(r"10-year average(?: of)?\s*\(?([0-9]+(?:\.[0-9]+)?)\)?", valuation_text)
    cy2026_eps_growth = match_float(r"CY 2026, analysts are (?:predicting|projecting).*?earnings growth of ([0-9]+(?:\.[0-9]+)?)%", text)

    return {
        "source_id": "factset-earnings-insight-2026-05-08",
        "label": "S&P 500 forward valuation",
        "source_name": "FactSet Earnings Insight",
        "source_url": FACTSET_URL,
        "date": "2026-05-08",
        "retrieved_at": retrieved_at,
        "raw_path": str(pdf_path.relative_to(ROOT)),
        "text_path": str(text_path.relative_to(ROOT)) if text_path.exists() else "",
        "source_hash": sha256_bytes(pdf_path.read_bytes()),
        "forward_12m_pe": forward_pe if forward_pe is not None else "NA",
        "forward_12m_pe_5y_avg": avg_5y if avg_5y is not None else "NA",
        "forward_12m_pe_10y_avg": avg_10y if avg_10y is not None else "NA",
        "cy2026_eps_growth_pct": cy2026_eps_growth if cy2026_eps_growth is not None else "NA",
        "caveat": "Extracted from FactSet PDF via pdftotext; verify manually if numbers change format.",
    }


def match_float(pattern: str, text: str) -> float | None:
    match = re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return None
    return float(match.group(1))


def extract_factset_valuation_text(text: str) -> str:
    marker = "Valuation: Forward P/E Ratio is"
    index = text.find(marker)
    if index >= 0:
        return text[index : index + 1200]
    return text


def download_factset(raw_root: Path, retrieved_at: str, offline: bool) -> dict[str, object]:
    raw_dir = raw_root / "valuation" / "factset"
    ensure_dir(raw_dir)
    pdf_path = raw_dir / f"{safe_timestamp(retrieved_at)}-earnings-insight-2026-05-08.pdf"
    if offline:
        existing = latest_file(raw_dir, "*.pdf")
        if existing is None:
            raise FileNotFoundError("FactSet valuation: no cached PDF for offline mode")
        pdf_path = existing
    else:
        try:
            pdf_path.write_bytes(fetch_bytes(FACTSET_URL))
        except (URLError, TimeoutError, OSError) as exc:
            existing = latest_file(raw_dir, "*.pdf")
            if existing is None:
                raise RuntimeError(f"FactSet valuation download failed and no cache exists: {exc}") from exc
            pdf_path = existing
    return extract_factset_valuation(pdf_path, retrieved_at)


def build_current_snapshot_rows(
    series_rows: dict[str, list[dict[str, object]]],
    series_meta: dict[str, dict[str, object]],
    valuation: dict[str, object],
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for series in FRED_SERIES:
        latest = next((row for row in reversed(series_rows[series.series_id]) if row["value"] is not None), None)
        meta = series_meta[series.series_id]
        rows.append(
            {
                "item_id": series.series_id,
                "label": series.label,
                "value": latest["value"] if latest else "",
                "unit": series.unit,
                "date": latest["date"] if latest else "",
                "source_name": meta["source_name"],
                "source_url": meta["series_url"],
                "retrieved_at": meta["retrieved_at"],
                "source_hash": meta["source_hash"],
                "raw_path": meta["raw_path"],
                "caveat": meta["caveat"],
            }
        )

    valuation_items = [
        ("forward_12m_pe", "S&P 500 forward 12-month P/E", "x"),
        ("forward_12m_pe_5y_avg", "S&P 500 forward 12-month P/E 5-year average", "x"),
        ("forward_12m_pe_10y_avg", "S&P 500 forward 12-month P/E 10-year average", "x"),
        ("cy2026_eps_growth_pct", "S&P 500 CY2026 expected EPS growth", "percent"),
    ]
    for key, label, unit in valuation_items:
        rows.append(
            {
                "item_id": key,
                "label": label,
                "value": valuation.get(key, "NA"),
                "unit": unit,
                "date": valuation["date"],
                "source_name": valuation["source_name"],
                "source_url": valuation["source_url"],
                "retrieved_at": valuation["retrieved_at"],
                "source_hash": valuation["source_hash"],
                "raw_path": valuation["raw_path"],
                "caveat": valuation["caveat"],
            }
        )
    return rows


def build_context_json(
    *,
    as_of: str,
    retrieved_at: str,
    series_meta: dict[str, dict[str, object]],
    rolling_summary: dict[str, object],
    transition_rows: list[dict[str, object]],
    snapshot_rows: list[dict[str, object]],
    valuation: dict[str, object],
    market_state_feature_rows: list[dict[str, object]],
    extended_spx_meta: dict[str, object] | None,
    extended_rolling_summary: dict[str, object] | None,
    extended_transition_rows: list[dict[str, object]] | None,
) -> dict[str, object]:
    snapshot_items = {
        str(row["item_id"]): {
            "label": row["label"],
            "value": row["value"],
            "unit": row["unit"],
            "date": row["date"],
            "source_name": row["source_name"],
            "source_url": row["source_url"],
            "retrieved_at": row["retrieved_at"],
            "source_hash": row["source_hash"],
            "caveat": row["caveat"],
        }
        for row in snapshot_rows
    }
    computed_transitions = [row for row in transition_rows if row["coverage_status"] == "computed_from_fred_sp500"]
    extended_computed_transitions = [
        row
        for row in (extended_transition_rows or [])
        if row["coverage_status"] == "computed_from_extended_spx"
    ]
    context = {
        "case_id": "woshi_fed_chair",
        "generated_at": retrieved_at,
        "as_of": as_of,
        "timezone": "Asia/Shanghai",
        "resolution": {
            "event_trigger": "Kevin Warsh first official day as Chair of the Federal Reserve on or before 2027-01-31",
            "event_source": "Official Federal Reserve or White House source",
            "price_source": "FRED SP500",
            "horizon_obs": WINDOW_OBS,
            "DD_entry_6m": "100 * (min SP500 close over 126 available observations including P0 as day 1 / P0 - 1)",
            "MDD_path_6m": "largest peak-to-trough closing drawdown inside the same 126-observation window",
        },
        "source_coverage": {
            "fred_sp500_first_date": series_meta["SP500"]["first_date"],
            "fred_sp500_last_date": series_meta["SP500"]["last_date"],
            "fred_sp500_observations": series_meta["SP500"]["observations"],
            "transition_rows_computed_from_fred": len(computed_transitions),
            "transition_rows_total": len(transition_rows),
            "coverage_note": rolling_summary["coverage_note"],
        },
        "rolling_126_obs_baseline": rolling_summary,
        "fed_chair_transition_table": transition_rows,
        "current_market_snapshot": snapshot_items,
        "market_state_features": {
            str(row["feature_id"]): {
                "label": row["label"],
                "category": row["category"],
                "date": row["date"],
                "value": row["value"],
                "unit": row["unit"],
                "change_1m": row["change_1m"],
                "change_3m": row["change_3m"],
                "source_name": row["source_name"],
                "source_url": row["source_url"],
                "retrieved_at": row["retrieved_at"],
                "source_hash": row["source_hash"],
                "caveat": row["caveat"],
            }
            for row in market_state_feature_rows
        },
        "valuation_snapshot": valuation,
        "files": {
            "fred_series_csv": "data/normalized/market/fred_series.csv",
            "market_state_features_csv": "data/normalized/market/market_state_features.csv",
            "sp500_rolling_126_drawdowns_csv": "data/normalized/market/sp500_rolling_126_drawdowns.csv",
            "fed_chair_transitions_csv": "data/normalized/events/fed_chair_transitions.csv",
            "current_market_snapshot_csv": "data/normalized/market/current_market_snapshot.csv",
            "current_market_snapshot_json": "data/context/current_market_snapshot.json",
            "calibration_context_json": "data/generated/woshi_calibration_context.json",
        },
        "caveats": [
            "Do not use social-media charts as source of truth; this database reconstructs what FRED coverage can support.",
            "The public FRED SP500 graph endpoint currently exposes about 10 years of data; older Fed-chair transitions remain NA unless a licensed historical S&P source is added.",
            "Kevin Warsh is represented as conditional/unresolved unless an official first-day source is added.",
            "Valuation uses a FactSet PDF snapshot and is not a FRED series.",
        ],
    }
    if extended_spx_meta is not None and extended_rolling_summary is not None and extended_transition_rows is not None:
        context["extended_spx_layer"] = {
            "source_metadata": extended_spx_meta,
            "rolling_126_obs_baseline": extended_rolling_summary,
            "fed_chair_transition_table": extended_transition_rows,
            "computed_transition_rows": len(extended_computed_transitions),
            "files": {
                "extended_spx_prices_csv": "data/normalized/market/extended_spx_prices.csv",
                "extended_spx_rolling_126_drawdowns_csv": "data/normalized/market/extended_spx_rolling_126_drawdowns.csv",
                "fed_chair_transitions_extended_spx_csv": "data/normalized/events/fed_chair_transitions_extended_spx.csv",
            },
            "caveat": (
                "Extended SPX is an alternate calibration layer. Do not use it to resolve the forecast "
                "unless the resolution rule is explicitly changed away from FRED SP500."
            ),
        }
        context["source_coverage"]["extended_spx_first_date"] = extended_spx_meta["first_date"]
        context["source_coverage"]["extended_spx_last_date"] = extended_spx_meta["last_date"]
        context["source_coverage"]["transition_rows_computed_from_extended_spx"] = len(extended_computed_transitions)
        context["files"].update(context["extended_spx_layer"]["files"])
    context = attach_existing_public_supplements(context)
    return attach_existing_wind_context(context)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", default=datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat())
    parser.add_argument("--offline", action="store_true", help="Use latest cached raw files instead of downloading.")
    parser.add_argument(
        "--extended-spx-csv",
        default="",
        help=(
            "Optional CSV with date + close/value columns for an alternate SPX daily close history. "
            "This is used for calibration/F1 transition measurement only; FRED SP500 remains the resolution source."
        ),
    )
    args = parser.parse_args(argv)

    retrieved_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    raw_root = ROOT / "data" / "raw"
    normalized_market = ROOT / "data" / "normalized" / "market"
    normalized_events = ROOT / "data" / "normalized" / "events"
    context_dir = ROOT / "data" / "context"
    generated_dir = ROOT / "data" / "generated"
    events_dir = ROOT / "data" / "events"

    series_rows: dict[str, list[dict[str, object]]] = {}
    series_meta: dict[str, dict[str, object]] = {}
    normalized_fred_rows: list[dict[str, object]] = []

    for series in FRED_SERIES:
        rows, meta = download_fred_series(series, raw_root, retrieved_at, args.offline)
        series_rows[series.series_id] = rows
        series_meta[series.series_id] = meta
        for row in rows:
            normalized_fred_rows.append(
                {
                    "source_id": "fred",
                    "series_id": series.series_id,
                    "label": series.label,
                    "date": row["date"],
                    "value": "" if row["value"] is None else row["value"],
                    "unit": series.unit,
                    "source_name": series.source_name,
                    "source_url": meta["source_url"],
                    "retrieved_at": meta["retrieved_at"],
                    "source_hash": meta["source_hash"],
                    "raw_path": meta["raw_path"],
                    "caveat": series.caveat,
                }
            )

    valuation = download_factset(raw_root, retrieved_at, args.offline)

    sp500_rows = series_rows["SP500"]
    rolling = compute_rolling_drawdowns(sp500_rows)
    rolling_summary = summarize_rolling(rolling)
    transition_rows = build_transition_rows(sp500_rows)
    snapshot_rows = build_current_snapshot_rows(series_rows, series_meta, valuation)
    market_state_feature_rows = build_market_state_feature_rows(series_rows, series_meta, retrieved_at)

    extended_spx = load_extended_spx_layer(args.extended_spx_csv, raw_root, retrieved_at)
    extended_spx_rows: list[dict[str, object]] = []
    extended_spx_meta: dict[str, object] | None = None
    extended_rolling: list[dict[str, object]] = []
    extended_rolling_summary: dict[str, object] | None = None
    extended_transition_rows: list[dict[str, object]] | None = None
    if extended_spx is not None:
        extended_spx_raw_rows, extended_spx_meta = extended_spx
        extended_spx_rows = build_extended_spx_rows(extended_spx_raw_rows, extended_spx_meta)
        extended_rolling = compute_rolling_drawdowns(extended_spx_raw_rows)
        extended_rolling_summary = summarize_rolling(extended_rolling)
        extended_rolling_summary["coverage_note"] = (
            "Alternate SPX daily close calibration layer. FRED SP500 remains the resolution source."
        )
        extended_transition_rows = build_transition_rows(extended_spx_raw_rows)
        for row in extended_transition_rows:
            if row["coverage_status"] == "computed_from_fred_sp500":
                row["coverage_status"] = "computed_from_extended_spx"
                row["caveat"] = "Computed from alternate SPX daily close layer; FRED SP500 remains the resolution source."

    context = build_context_json(
        as_of=args.as_of,
        retrieved_at=retrieved_at,
        series_meta=series_meta,
        rolling_summary=rolling_summary,
        transition_rows=transition_rows,
        snapshot_rows=snapshot_rows,
        valuation=valuation,
        market_state_feature_rows=market_state_feature_rows,
        extended_spx_meta=extended_spx_meta,
        extended_rolling_summary=extended_rolling_summary,
        extended_transition_rows=extended_transition_rows,
    )

    csv_escape_rows(
        normalized_market / "fred_series.csv",
        normalized_fred_rows,
        [
            "source_id",
            "series_id",
            "label",
            "date",
            "value",
            "unit",
            "source_name",
            "source_url",
            "retrieved_at",
            "source_hash",
            "raw_path",
            "caveat",
        ],
    )
    csv_escape_rows(
        normalized_market / "sp500_rolling_126_drawdowns.csv",
        [serialize_metric_row(row) for row in rolling],
        [
            "start_index",
            "P0_date",
            "P0",
            "Pmin_date",
            "Pmin",
            "window_end_date",
            "DD_entry_6m",
            "MDD_path_6m",
            "MDD_peak_date",
            "MDD_trough_date",
        ],
    )
    csv_escape_rows(
        normalized_market / "market_state_features.csv",
        market_state_feature_rows,
        [
            "feature_id",
            "label",
            "category",
            "date",
            "value",
            "unit",
            "change_1m",
            "change_3m",
            "reference_date_1m",
            "reference_date_3m",
            "source_name",
            "source_url",
            "retrieved_at",
            "source_hash",
            "raw_path",
            "transform_version",
            "caveat",
        ],
    )
    csv_escape_rows(
        normalized_events / "fed_chair_transitions.csv",
        transition_rows,
        [
            "chair",
            "T0",
            "P0_date",
            "P0",
            "Pmin_date",
            "DD_entry_6m",
            "MDD_path_6m",
            "window_end_date",
            "MDD_peak_date",
            "MDD_trough_date",
            "coverage_status",
            "official_source_url",
            "source_note",
            "caveat",
        ],
    )
    if extended_spx_meta is not None and extended_transition_rows is not None:
        csv_escape_rows(
            normalized_market / "extended_spx_prices.csv",
            extended_spx_rows,
            [
                "source_id",
                "series_id",
                "label",
                "date",
                "value",
                "unit",
                "source_name",
                "source_url",
                "retrieved_at",
                "source_hash",
                "raw_path",
                "caveat",
            ],
        )
        csv_escape_rows(
            normalized_market / "extended_spx_rolling_126_drawdowns.csv",
            [serialize_metric_row(row) for row in extended_rolling],
            [
                "start_index",
                "P0_date",
                "P0",
                "Pmin_date",
                "Pmin",
                "window_end_date",
                "DD_entry_6m",
                "MDD_path_6m",
                "MDD_peak_date",
                "MDD_trough_date",
            ],
        )
        csv_escape_rows(
            normalized_events / "fed_chair_transitions_extended_spx.csv",
            extended_transition_rows,
            [
                "chair",
                "T0",
                "P0_date",
                "P0",
                "Pmin_date",
                "DD_entry_6m",
                "MDD_path_6m",
                "window_end_date",
                "MDD_peak_date",
                "MDD_trough_date",
                "coverage_status",
                "official_source_url",
                "source_note",
                "caveat",
            ],
        )
    csv_escape_rows(
        normalized_market / "current_market_snapshot.csv",
        snapshot_rows,
        [
            "item_id",
            "label",
            "value",
            "unit",
            "date",
            "source_name",
            "source_url",
            "retrieved_at",
            "source_hash",
            "raw_path",
            "caveat",
        ],
    )
    write_json(events_dir / "fed_chair_appointments.json", FED_CHAIR_STARTS)
    write_json(context_dir / "current_market_snapshot.json", context["current_market_snapshot"])
    write_json(generated_dir / "woshi_calibration_context.json", context)

    print(json.dumps(
        {
            "ok": True,
            "as_of": args.as_of,
            "retrieved_at": retrieved_at,
            "fred_series": len(FRED_SERIES),
            "sp500_observations": series_meta["SP500"]["observations"],
            "rolling_windows": rolling_summary["window_count"],
            "computed_transition_rows": context["source_coverage"]["transition_rows_computed_from_fred"],
            "market_state_features": len(market_state_feature_rows),
            "extended_spx_observations": extended_spx_meta["observations"] if extended_spx_meta else 0,
            "computed_extended_transition_rows": context["source_coverage"].get("transition_rows_computed_from_extended_spx", 0),
            "outputs": context["files"],
        },
        indent=2,
        ensure_ascii=False,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
