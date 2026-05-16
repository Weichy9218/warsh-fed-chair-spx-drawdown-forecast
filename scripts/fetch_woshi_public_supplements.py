#!/usr/bin/env python3
"""Fetch public supplemental datasets for the Woshi forecast database.

This script only ingests public, auditable sources that can be represented as
local tables. It does not change the FRED SP500 resolution source; the extended
SPX layer is for F1 calibration and analog measurement only.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
USER_AGENT = "finance-woshi-public-supplements/1.0 weichy@example.invalid"

OPENINTRO_SP500_URL = "https://www.openintro.org/data/csv/sp500_1950_2018.csv"
FED_BOARD_URL = "https://www.federalreserve.gov/aboutthefed/bios/board/default.htm"
FED_MEMBERSHIP_URL = "https://www.federalreserve.gov/aboutthefed/bios/board/boardmembership.htm"
WHITEHOUSE_SEARCH_URL = "https://www.whitehouse.gov/?s=Kevin%20Warsh%20Federal%20Reserve"
CONGRESS_SEARCH_URL = "https://www.congress.gov/search?q=%7B%22source%22%3A%22nominations%22%2C%22search%22%3A%22Kevin%20Warsh%20Federal%20Reserve%22%7D"
SENATE_BANKING_SEARCH_URL = "https://www.banking.senate.gov/search/?q=Kevin+Warsh"
SSGA_SPY_HOLDINGS_URL = "https://www.ssga.com/us/en/intermediary/etfs/library-content/products/fund-data/etfs/us/holdings-daily-us-en-spy.xlsx"

AI_COMPANIES = {
    "MSFT": {"cik": "0000789019", "name": "Microsoft"},
    "META": {"cik": "0001326801", "name": "Meta Platforms"},
    "GOOGL": {"cik": "0001652044", "name": "Alphabet"},
    "AMZN": {"cik": "0001018724", "name": "Amazon"},
    "NVDA": {"cik": "0001045810", "name": "NVIDIA"},
}

SEC_PRIMARY_TAGS = {
    "capex": "PaymentsToAcquirePropertyPlantAndEquipment",
    "operating_cash_flow": "NetCashProvidedByUsedInOperatingActivities",
}
MIN_SEC_PERIOD_END = "2025-01-01"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def safe_timestamp(value: str) -> str:
    return value.replace(":", "-").replace(".", "-")


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path.resolve())


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def write_json(path: Path, value: object) -> None:
    ensure_dir(path.parent)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    ensure_dir(path.parent)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fieldnames})


def fetch_bytes(url: str, *, timeout: int = 45, attempts: int = 3) -> bytes:
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Encoding": "identity",
        },
    )
    last_error: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            with urlopen(request, timeout=timeout) as response:
                return response.read()
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt == attempts:
                break
            time.sleep(min(2 * attempt, 6))
    assert last_error is not None
    raise last_error


def latest_file(path: Path, pattern: str) -> Path | None:
    files = sorted(path.glob(pattern))
    return files[-1] if files else None


def fetch_or_cache(
    url: str,
    raw_path: Path,
    *,
    offline: bool,
    required: bool = False,
) -> tuple[bytes | None, dict[str, Any]]:
    ensure_dir(raw_path.parent)
    status = "downloaded"
    error = ""
    path = raw_path

    if offline:
        cached = latest_file(raw_path.parent, f"*{raw_path.suffix}")
        if cached is None:
            if required:
                raise FileNotFoundError(f"no cached raw file for offline source: {url}")
            return None, {"source_url": url, "fetch_status": "missing_cache", "fetch_error": "offline cache miss"}
        path = cached
        data = path.read_bytes()
        status = "cached"
    else:
        try:
            data = fetch_bytes(url)
            path.write_bytes(data)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            cached = latest_file(raw_path.parent, f"*{raw_path.suffix}")
            if cached is None:
                if required:
                    raise
                return None, {"source_url": url, "fetch_status": "fetch_error", "fetch_error": str(exc)}
            path = cached
            data = path.read_bytes()
            status = "cached_after_fetch_error"
            error = str(exc)

    return data, {
        "source_url": url,
        "raw_path": rel(path),
        "source_hash": sha256_bytes(data),
        "fetch_status": status,
        "fetch_error": error,
    }


def parse_number(value: Any) -> float | None:
    text = str(value).replace(",", "").strip()
    if not text or text in {"-", "NA", "N/A", "nan"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def read_csv_rows(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(text.splitlines()))


def fetch_extended_spx(retrieved_at: str, offline: bool) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    raw_path = ROOT / "data" / "raw" / "extended_prices" / "openintro_sp500" / f"{safe_timestamp(retrieved_at)}.csv"
    data, fetch_meta = fetch_or_cache(OPENINTRO_SP500_URL, raw_path, offline=offline, required=True)
    assert data is not None
    rows = read_csv_rows(data.decode("utf-8-sig"))

    fred_rows: list[dict[str, str]] = []
    fred_path = ROOT / "data" / "normalized" / "market" / "fred_series.csv"
    if fred_path.exists():
        with fred_path.open(newline="", encoding="utf-8") as handle:
            fred_rows = [
                row
                for row in csv.DictReader(handle)
                if row.get("series_id") == "SP500" and row.get("value") not in {"", "NA", "."}
            ]

    by_date: dict[str, dict[str, Any]] = {}
    for row in rows:
        date = row.get("Date", "").strip()
        close = parse_number(row.get("Adj.Close") or row.get("Close"))
        if date and close is not None:
            by_date[date] = {
                "source_id": "openintro_sp500_1950_2018",
                "series_id": "SPX_EXTENDED",
                "label": "S&P 500 daily close alternate history",
                "date": date,
                "value": close,
                "unit": "index",
                "source_name": "OpenIntro sp500_1950_2018",
                "source_url": OPENINTRO_SP500_URL,
                "retrieved_at": retrieved_at,
                "source_hash": fetch_meta["source_hash"],
                "raw_path": fetch_meta["raw_path"],
                "caveat": "Alternate calibration layer through 2018; FRED SP500 remains the resolution source.",
            }

    for row in fred_rows:
        value = parse_number(row.get("value"))
        date = row.get("date", "").strip()
        if date and value is not None:
            by_date[date] = {
                "source_id": "fred_sp500_extension",
                "series_id": "SPX_EXTENDED",
                "label": "S&P 500 daily close alternate history",
                "date": date,
                "value": value,
                "unit": "index",
                "source_name": "FRED SP500 recent extension",
                "source_url": row.get("source_url", ""),
                "retrieved_at": retrieved_at,
                "source_hash": row.get("source_hash", ""),
                "raw_path": row.get("raw_path", ""),
                "caveat": "Recent public FRED SP500 rows appended to OpenIntro history for calibration continuity.",
            }

    normalized = [by_date[date] for date in sorted(by_date)]
    meta = {
        "source_id": "openintro_sp500_plus_fred",
        "label": "S&P 500 daily close alternate history",
        "source_name": "OpenIntro sp500_1950_2018 plus FRED SP500 recent extension",
        "source_url": OPENINTRO_SP500_URL,
        "raw_path": fetch_meta["raw_path"],
        "source_hash": fetch_meta["source_hash"],
        "retrieved_at": retrieved_at,
        "observations": len(normalized),
        "first_date": normalized[0]["date"] if normalized else "",
        "last_date": normalized[-1]["date"] if normalized else "",
        "openintro_rows": len(rows),
        "fred_extension_rows": len(fred_rows),
        "caveat": (
            "Alternate SPX calibration layer. It combines OpenIntro's 1950-2018 "
            "S&P 500 dataset with recent FRED SP500 rows; do not use as the formal resolution source."
        ),
        "fetch_status": fetch_meta["fetch_status"],
        "fetch_error": fetch_meta["fetch_error"],
    }
    return normalized, meta


def extract_title(html: str) -> str:
    match = re.search(r"<title>(.*?)</title>", html, flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return ""
    return re.sub(r"\s+", " ", match.group(1)).strip()


def fetch_warsh_official_status(retrieved_at: str, offline: bool) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    sources = [
        ("fed_board_current", FED_BOARD_URL),
        ("fed_board_membership", FED_MEMBERSHIP_URL),
        ("whitehouse_search", WHITEHOUSE_SEARCH_URL),
        ("congress_nomination_search", CONGRESS_SEARCH_URL),
        ("senate_banking_search", SENATE_BANKING_SEARCH_URL),
    ]
    rows: list[dict[str, Any]] = []
    for source_id, url in sources:
        suffix = ".html"
        raw_path = ROOT / "data" / "raw" / "official_status" / source_id / f"{safe_timestamp(retrieved_at)}{suffix}"
        data, fetch_meta = fetch_or_cache(url, raw_path, offline=offline)
        text = data.decode("utf-8", errors="replace") if data else ""
        lower = text.lower()
        has_warsh = "warsh" in lower
        has_chair_phrase = bool(re.search(r"warsh.{0,120}(chair|federal reserve|board of governors)", lower, re.DOTALL))
        has_powell_chair = "jerome h. powell, chair" in lower or "powell, chair" in lower
        row = {
            "source_id": source_id,
            "source_name": official_source_name(source_id),
            "source_url": url,
            "retrieved_at": retrieved_at,
            "fetch_status": fetch_meta.get("fetch_status", ""),
            "fetch_error": fetch_meta.get("fetch_error", ""),
            "raw_path": fetch_meta.get("raw_path", ""),
            "source_hash": fetch_meta.get("source_hash", ""),
            "page_title": extract_title(text),
            "mentions_warsh": has_warsh,
            "mentions_warsh_chair_context": has_chair_phrase,
            "shows_powell_as_chair": has_powell_chair,
            "official_t0_evidence": False,
            "status_inference": "",
            "caveat": "",
        }
        if source_id == "fed_board_current" and has_powell_chair and not has_warsh:
            row["status_inference"] = "official_current_board_page_shows_powell_chair_no_warsh"
            row["caveat"] = "This is official current-board evidence against Warsh being listed as Chair on the retrieved page."
        elif has_warsh:
            row["status_inference"] = "official_or_search_page_mentions_warsh"
            row["caveat"] = "Mention alone is not T0; T0 requires official swearing-in or first-day evidence."
        else:
            row["status_inference"] = "no_warsh_match_on_retrieved_page"
            row["caveat"] = "Absence on a search page is weaker evidence than a direct official status page."
        rows.append(row)

    official_t0_resolved = any(row["official_t0_evidence"] for row in rows)
    meta = {
        "retrieved_at": retrieved_at,
        "official_t0_resolved": official_t0_resolved,
        "status": "unresolved_no_official_t0" if not official_t0_resolved else "resolved_official_t0",
        "official_current_chair": "Jerome H. Powell" if any(row["shows_powell_as_chair"] for row in rows) else "",
        "caveat": "Ledger uses official pages/search surfaces only. News reports are intentionally excluded from T0 resolution.",
    }
    return rows, meta


def official_source_name(source_id: str) -> str:
    return {
        "fed_board_current": "Federal Reserve current Board page",
        "fed_board_membership": "Federal Reserve Board membership table",
        "whitehouse_search": "White House site search",
        "congress_nomination_search": "Congress.gov nominations search",
        "senate_banking_search": "Senate Banking Committee search",
    }.get(source_id, source_id)


def companyfacts_url(cik: str) -> str:
    return f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"


def extract_latest_quarter_fact(
    facts: dict[str, Any],
    tag: str,
    *,
    min_period_end: str = MIN_SEC_PERIOD_END,
) -> dict[str, Any] | None:
    units = facts.get("us-gaap", {}).get(tag, {}).get("units", {})
    values = units.get("USD", [])
    candidates = [
        value
        for value in values
        if value.get("form") in {"10-Q", "10-K"}
        and isinstance(value.get("frame"), str)
        and re.fullmatch(r"CY[0-9]{4}Q[1-4]", value.get("frame", ""))
        and str(value.get("end", "")) >= min_period_end
    ]
    if not candidates:
        return None
    return sorted(candidates, key=lambda item: (item.get("end", ""), item.get("filed", "")))[-1]


def fetch_sec_ai_capex_ocf(retrieved_at: str, offline: bool) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    for ticker, spec in AI_COMPANIES.items():
        url = companyfacts_url(spec["cik"])
        raw_path = ROOT / "data" / "raw" / "sec_companyfacts" / ticker / f"{safe_timestamp(retrieved_at)}.json"
        data, fetch_meta = fetch_or_cache(url, raw_path, offline=offline, required=True)
        assert data is not None
        payload = json.loads(data.decode("utf-8"))
        facts = payload.get("facts", {})
        company_name = str(payload.get("entityName", spec["name"]))
        latest_by_metric: dict[str, dict[str, Any] | None] = {}

        for metric, tag in SEC_PRIMARY_TAGS.items():
            fact = extract_latest_quarter_fact(facts, tag)
            latest_by_metric[metric] = fact
            if fact is None:
                diagnostics.append(
                    {
                        "ticker": ticker,
                        "metric": metric,
                        "tag": tag,
                        "status": "missing_recent_primary_quarter_fact",
                        "source_url": url,
                        "raw_path": fetch_meta["raw_path"],
                        "caveat": f"No quarterly frame found for the primary SEC tag with period_end >= {MIN_SEC_PERIOD_END}.",
                    }
                )
                continue
            rows.append(
                {
                    "ticker": ticker,
                    "company_name": company_name,
                    "metric": metric,
                    "tag": tag,
                    "period_end": fact.get("end", ""),
                    "fy": fact.get("fy", ""),
                    "fp": fact.get("fp", ""),
                    "frame": fact.get("frame", ""),
                    "form": fact.get("form", ""),
                    "filed": fact.get("filed", ""),
                    "value_usd": fact.get("val", ""),
                    "unit": "USD",
                    "source_name": "SEC companyfacts API",
                    "source_url": url,
                    "retrieved_at": retrieved_at,
                    "source_hash": fetch_meta["source_hash"],
                    "raw_path": fetch_meta["raw_path"],
                    "caveat": "Latest available quarterly frame for the primary SEC tag; company fiscal calendars differ.",
                }
            )

        capex = latest_by_metric.get("capex")
        ocf = latest_by_metric.get("operating_cash_flow")
        if capex and ocf and parse_number(capex.get("val")) is not None and parse_number(ocf.get("val")):
            ratio = abs(float(capex["val"])) / float(ocf["val"])
            rows.append(
                {
                    "ticker": ticker,
                    "company_name": company_name,
                    "metric": "capex_to_operating_cash_flow",
                    "tag": "derived",
                    "period_end": max(str(capex.get("end", "")), str(ocf.get("end", ""))),
                    "fy": capex.get("fy", ""),
                    "fp": capex.get("fp", ""),
                    "frame": capex.get("frame", ""),
                    "form": capex.get("form", ""),
                    "filed": max(str(capex.get("filed", "")), str(ocf.get("filed", ""))),
                    "value_usd": round(ratio, 6),
                    "unit": "ratio",
                    "source_name": "SEC companyfacts API / derived locally",
                    "source_url": url,
                    "retrieved_at": retrieved_at,
                    "source_hash": fetch_meta["source_hash"],
                    "raw_path": fetch_meta["raw_path"],
                    "caveat": "abs(capex) divided by operating cash flow using latest quarterly SEC frames.",
                }
            )

    meta = {
        "retrieved_at": retrieved_at,
        "companies": list(AI_COMPANIES),
        "row_count": len(rows),
        "diagnostic_count": len(diagnostics),
        "primary_tags": SEC_PRIMARY_TAGS,
        "caveat": "SEC companyfacts values are standardized XBRL facts; tag availability differs by company.",
    }
    return rows, diagnostics, meta


def parse_xlsx_rows(path: Path) -> list[list[str]]:
    namespace = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with ZipFile(path) as archive:
        shared: list[str] = []
        shared_root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
        for item in shared_root.findall("a:si", namespace):
            texts = [
                text_node.text or ""
                for text_node in item.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")
            ]
            shared.append("".join(texts))

        sheet_root = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
        rows: list[list[str]] = []
        for row in sheet_root.findall(".//a:sheetData/a:row", namespace):
            values: list[str] = []
            for cell in row.findall("a:c", namespace):
                value_node = cell.find("a:v", namespace)
                value = "" if value_node is None else value_node.text or ""
                if cell.get("t") == "s" and value:
                    value = shared[int(value)]
                values.append(value)
            rows.append(values)
        return rows


def fetch_spy_holdings(retrieved_at: str, offline: bool) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    raw_path = ROOT / "data" / "raw" / "holdings" / "ssga_spy" / f"{safe_timestamp(retrieved_at)}.xlsx"
    data, fetch_meta = fetch_or_cache(SSGA_SPY_HOLDINGS_URL, raw_path, offline=offline, required=True)
    assert data is not None
    xlsx_path = ROOT / fetch_meta["raw_path"]
    rows = parse_xlsx_rows(xlsx_path)

    as_of = ""
    header_index = -1
    for index, row in enumerate(rows):
        if len(row) >= 2 and row[0] == "Holdings:":
            as_of = row[1].replace("As of ", "").strip()
        if row[:4] == ["Name", "Ticker", "Identifier", "SEDOL"]:
            header_index = index
            break
    if header_index < 0:
        raise ValueError(f"could not find holdings header in {xlsx_path}")

    holdings: list[dict[str, Any]] = []
    header = rows[header_index]
    for row in rows[header_index + 1 :]:
        if len(row) < len(header) or not row[1]:
            continue
        item = dict(zip(header, row))
        weight = parse_number(item.get("Weight"))
        if weight is None:
            continue
        holdings.append(
            {
                "fund": "SPY",
                "as_of": as_of,
                "name": item.get("Name", ""),
                "ticker": item.get("Ticker", ""),
                "identifier": item.get("Identifier", ""),
                "weight_pct": weight,
                "sector": item.get("Sector", ""),
                "shares_held": item.get("Shares Held", ""),
                "source_name": "State Street SPDR SPY daily holdings",
                "source_url": SSGA_SPY_HOLDINGS_URL,
                "retrieved_at": retrieved_at,
                "source_hash": fetch_meta["source_hash"],
                "raw_path": fetch_meta["raw_path"],
                "caveat": "Public ETF holdings proxy for S&P 500 concentration; fund holdings may differ slightly from index weights.",
            }
        )

    sorted_holdings = sorted(holdings, key=lambda row: float(row["weight_pct"]), reverse=True)
    mag7 = {"AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "GOOG", "META", "TSLA"}
    concentration = [
        {
            "metric_id": "top_5_weight_pct",
            "fund": "SPY",
            "as_of": as_of,
            "value": round(sum(float(row["weight_pct"]) for row in sorted_holdings[:5]), 6),
            "unit": "percent",
            "component_tickers": ",".join(row["ticker"] for row in sorted_holdings[:5]),
            "source_name": "State Street SPDR SPY daily holdings",
            "source_url": SSGA_SPY_HOLDINGS_URL,
            "retrieved_at": retrieved_at,
            "source_hash": fetch_meta["source_hash"],
            "raw_path": fetch_meta["raw_path"],
            "caveat": "Derived from public SPY holdings weights.",
        },
        {
            "metric_id": "top_10_weight_pct",
            "fund": "SPY",
            "as_of": as_of,
            "value": round(sum(float(row["weight_pct"]) for row in sorted_holdings[:10]), 6),
            "unit": "percent",
            "component_tickers": ",".join(row["ticker"] for row in sorted_holdings[:10]),
            "source_name": "State Street SPDR SPY daily holdings",
            "source_url": SSGA_SPY_HOLDINGS_URL,
            "retrieved_at": retrieved_at,
            "source_hash": fetch_meta["source_hash"],
            "raw_path": fetch_meta["raw_path"],
            "caveat": "Derived from public SPY holdings weights.",
        },
        {
            "metric_id": "mag7_weight_pct",
            "fund": "SPY",
            "as_of": as_of,
            "value": round(sum(float(row["weight_pct"]) for row in sorted_holdings if row["ticker"] in mag7), 6),
            "unit": "percent",
            "component_tickers": ",".join(row["ticker"] for row in sorted_holdings if row["ticker"] in mag7),
            "source_name": "State Street SPDR SPY daily holdings",
            "source_url": SSGA_SPY_HOLDINGS_URL,
            "retrieved_at": retrieved_at,
            "source_hash": fetch_meta["source_hash"],
            "raw_path": fetch_meta["raw_path"],
            "caveat": "Derived from public SPY holdings weights; treats GOOGL and GOOG as Alphabet share classes.",
        },
    ]
    meta = {
        "retrieved_at": retrieved_at,
        "as_of": as_of,
        "holding_count": len(holdings),
        "top_5_weight_pct": concentration[0]["value"],
        "top_10_weight_pct": concentration[1]["value"],
        "mag7_weight_pct": concentration[2]["value"],
        "source_url": SSGA_SPY_HOLDINGS_URL,
        "raw_path": fetch_meta["raw_path"],
        "source_hash": fetch_meta["source_hash"],
        "fetch_status": fetch_meta["fetch_status"],
        "fetch_error": fetch_meta["fetch_error"],
    }
    return sorted_holdings, concentration, meta


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", default=datetime.now().date().isoformat())
    parser.add_argument("--offline", action="store_true", help="Use latest cached raw files instead of downloading.")
    args = parser.parse_args(argv)

    retrieved_at = utc_now_iso()
    normalized_market = ROOT / "data" / "normalized" / "market"
    normalized_events = ROOT / "data" / "normalized" / "events"
    context_dir = ROOT / "data" / "context"
    generated_dir = ROOT / "data" / "generated"

    extended_rows, extended_meta = fetch_extended_spx(retrieved_at, args.offline)
    warsh_rows, warsh_meta = fetch_warsh_official_status(retrieved_at, args.offline)
    sec_rows, sec_diagnostics, sec_meta = fetch_sec_ai_capex_ocf(retrieved_at, args.offline)
    holdings_rows, concentration_rows, holdings_meta = fetch_spy_holdings(retrieved_at, args.offline)

    write_csv(
        normalized_market / "extended_spx_prices.csv",
        extended_rows,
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
    write_csv(
        normalized_events / "warsh_official_status_ledger.csv",
        warsh_rows,
        [
            "source_id",
            "source_name",
            "source_url",
            "retrieved_at",
            "fetch_status",
            "fetch_error",
            "raw_path",
            "source_hash",
            "page_title",
            "mentions_warsh",
            "mentions_warsh_chair_context",
            "shows_powell_as_chair",
            "official_t0_evidence",
            "status_inference",
            "caveat",
        ],
    )
    write_csv(
        normalized_market / "sec_ai_capex_ocf.csv",
        sec_rows,
        [
            "ticker",
            "company_name",
            "metric",
            "tag",
            "period_end",
            "fy",
            "fp",
            "frame",
            "form",
            "filed",
            "value_usd",
            "unit",
            "source_name",
            "source_url",
            "retrieved_at",
            "source_hash",
            "raw_path",
            "caveat",
        ],
    )
    write_csv(
        normalized_market / "sec_ai_capex_ocf_diagnostics.csv",
        sec_diagnostics,
        ["ticker", "metric", "tag", "status", "source_url", "raw_path", "caveat"],
    )
    write_csv(
        normalized_market / "spy_holdings.csv",
        holdings_rows,
        [
            "fund",
            "as_of",
            "name",
            "ticker",
            "identifier",
            "weight_pct",
            "sector",
            "shares_held",
            "source_name",
            "source_url",
            "retrieved_at",
            "source_hash",
            "raw_path",
            "caveat",
        ],
    )
    write_csv(
        normalized_market / "spy_concentration_metrics.csv",
        concentration_rows,
        [
            "metric_id",
            "fund",
            "as_of",
            "value",
            "unit",
            "component_tickers",
            "source_name",
            "source_url",
            "retrieved_at",
            "source_hash",
            "raw_path",
            "caveat",
        ],
    )

    supplement_context = {
        "case_id": "woshi_fed_chair",
        "generated_at": retrieved_at,
        "as_of": f"{args.as_of} Asia/Shanghai",
        "extended_spx": extended_meta,
        "warsh_official_status": warsh_meta,
        "sec_ai_capex_ocf": sec_meta,
        "spy_holdings": holdings_meta,
        "files": {
            "extended_spx_prices_csv": "data/normalized/market/extended_spx_prices.csv",
            "warsh_official_status_ledger_csv": "data/normalized/events/warsh_official_status_ledger.csv",
            "sec_ai_capex_ocf_csv": "data/normalized/market/sec_ai_capex_ocf.csv",
            "sec_ai_capex_ocf_diagnostics_csv": "data/normalized/market/sec_ai_capex_ocf_diagnostics.csv",
            "spy_holdings_csv": "data/normalized/market/spy_holdings.csv",
            "spy_concentration_metrics_csv": "data/normalized/market/spy_concentration_metrics.csv",
        },
        "caveats": [
            "Extended SPX is an alternate calibration layer and not the FRED SP500 resolution source.",
            "Warsh T0 is unresolved unless an official row has official_t0_evidence=true.",
            "SEC companyfacts tag coverage differs by company; missing primary tags remain explicit diagnostics.",
            "SPY holdings are a public ETF proxy for S&P 500 concentration.",
        ],
    }
    write_json(context_dir / "public_supplements_context.json", supplement_context)
    write_json(generated_dir / "woshi_public_supplements_context.json", supplement_context)

    print(
        json.dumps(
            {
                "ok": True,
                "retrieved_at": retrieved_at,
                "extended_spx_observations": extended_meta["observations"],
                "extended_spx_first_date": extended_meta["first_date"],
                "extended_spx_last_date": extended_meta["last_date"],
                "warsh_status": warsh_meta["status"],
                "sec_rows": len(sec_rows),
                "sec_diagnostics": len(sec_diagnostics),
                "spy_holdings": len(holdings_rows),
                "spy_concentration": {
                    row["metric_id"]: row["value"] for row in concentration_rows
                },
                "outputs": supplement_context["files"],
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
