#!/usr/bin/env python3
"""Inspect a Woshi galaxy run from process and artifact evidence.

This checker is intentionally read-only. It avoids fragile ``pgrep -f``
monitoring and reports whether a run is still active, finished, or stopped
without durable forecast finalization.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_QUESTION_PATH = ROOT / "data" / "questions" / "woshi-factor-card-prompts-v2.jsonl"
DEFAULT_STALE_SECONDS = 15 * 60


@dataclass
class TaskStatus:
    task_id: str
    path: Path | None
    main_agent_path: Path | None
    lines: int
    parse_errors: int
    finalize_count: int
    record_forecast_count: int
    summary_status: str
    mtime: float | None
    last_event: str

    @property
    def completed(self) -> bool:
        return self.summary_status == "success" or self.finalize_count > 0 or self.record_forecast_count > 0

    @property
    def state(self) -> str:
        if self.summary_status == "success":
            return "summary_success"
        if self.finalize_count > 0:
            return "main_agent_finalize"
        if self.record_forecast_count > 0:
            return "record_forecast_called"
        if self.main_agent_path is not None and self.main_agent_path.exists():
            return "incomplete_trace"
        return "missing_trace"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, help="Galaxy output directory to inspect.")
    parser.add_argument("--question-path", type=Path, default=DEFAULT_QUESTION_PATH)
    parser.add_argument(
        "--process-token",
        action="append",
        default=[],
        help=(
            "Extra token that identifies the live galaxy process. Can be repeated. "
            "Defaults include the run directory, main.py, and known Woshi configs."
        ),
    )
    parser.add_argument(
        "--stale-seconds",
        type=int,
        default=DEFAULT_STALE_SECONDS,
        help="Artifact inactivity threshold for a running process.",
    )
    parser.add_argument("--watch", action="store_true", help="Poll until the run is no longer active.")
    parser.add_argument("--interval", type=int, default=30, help="Polling interval for --watch.")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    parser.add_argument(
        "--exit-code",
        action="store_true",
        help="Return non-zero for RUNNING or incomplete stopped runs.",
    )
    return parser.parse_args()


def find_default_run_dir() -> Path:
    candidates = sorted((ROOT / "runs" / "galaxy").glob("*/woshi_factor_cards*"), key=lambda path: path.stat().st_mtime)
    if not candidates:
        raise FileNotFoundError("no runs/galaxy/*/woshi_factor_cards* directory found; pass --run-dir")
    return candidates[-1]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def local_timestamp(epoch_seconds: float | None) -> str:
    if epoch_seconds is None:
        return "NA"
    return datetime.fromtimestamp(epoch_seconds).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []

    records: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line_number, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                record = json.loads(stripped)
            except json.JSONDecodeError as exc:
                records.append(
                    {
                        "_parse_error": str(exc),
                        "_line_number": line_number,
                    }
                )
                continue
            if isinstance(record, dict):
                record["_line_number"] = line_number
                records.append(record)
    return records


def expected_task_ids(question_path: Path) -> list[str]:
    tasks: list[str] = []
    for record in read_jsonl(question_path):
        task_id = record.get("task_id") or record.get("id")
        if isinstance(task_id, str) and task_id:
            tasks.append(task_id)
    return tasks


def summary_statuses(summary_path: Path) -> tuple[dict[str, str], dict[str, int]]:
    statuses: dict[str, str] = {}
    counts: dict[str, int] = {}
    for record in read_jsonl(summary_path):
        status = str(record.get("status") or "unknown")
        counts[status] = counts.get(status, 0) + 1
        task_id = record.get("id") or record.get("task_id")
        if isinstance(task_id, str) and task_id:
            statuses[task_id] = status
    return statuses, counts


def summarize_last_event(record: dict[str, Any] | None) -> str:
    if not record:
        return "NA"

    if record.get("_parse_error"):
        return f"parse_error:{record.get('_line_number')}"

    event_type = record.get("type")
    role = record.get("role")
    name = record.get("name")
    tool_calls = record.get("tool_calls")

    parts: list[str] = []
    if isinstance(event_type, str) and event_type:
        parts.append(f"type={event_type}")
    if isinstance(role, str) and role:
        parts.append(f"role={role}")
    if isinstance(name, str) and name:
        parts.append(f"name={name}")
    if isinstance(tool_calls, list) and tool_calls:
        names: list[str] = []
        for call in tool_calls:
            if not isinstance(call, dict):
                continue
            function = call.get("function")
            if isinstance(function, dict) and function.get("name"):
                names.append(str(function["name"]))
            elif call.get("type"):
                names.append(str(call["type"]))
        if names:
            parts.append("tool_calls=" + ",".join(names))
    return " ".join(parts) or ",".join(list(record.keys())[:3])


def count_record_forecast_calls(record: dict[str, Any]) -> int:
    count = 0
    tool_calls = record.get("tool_calls")
    if not isinstance(tool_calls, list):
        return count
    for call in tool_calls:
        if not isinstance(call, dict):
            continue
        function = call.get("function")
        if isinstance(function, dict) and function.get("name") == "record_forecast":
            count += 1
    return count


def inspect_main_agent(path: Path) -> dict[str, Any]:
    records = read_jsonl(path)
    finalize_count = 0
    record_forecast_count = 0
    parse_errors = 0

    for record in records:
        if record.get("_parse_error"):
            parse_errors += 1
            continue
        if record.get("type") == "finalize":
            finalize_count += 1
        record_forecast_count += count_record_forecast_calls(record)

    return {
        "lines": len(records),
        "parse_errors": parse_errors,
        "finalize_count": finalize_count,
        "record_forecast_count": record_forecast_count,
        "last_event": summarize_last_event(records[-1] if records else None),
        "mtime": path.stat().st_mtime if path.exists() else None,
    }


def inspect_tasks(run_dir: Path, expected_ids: list[str], summary_by_task: dict[str, str]) -> list[TaskStatus]:
    task_dirs = {path.name: path for path in sorted(run_dir.iterdir()) if path.is_dir()} if run_dir.exists() else {}
    task_ids = list(expected_ids)
    for task_id in task_dirs:
        if task_id not in task_ids:
            task_ids.append(task_id)

    statuses: list[TaskStatus] = []
    for task_id in task_ids:
        task_path = task_dirs.get(task_id)
        main_agent_path = task_path / "main_agent.jsonl" if task_path else None
        if main_agent_path is not None and main_agent_path.exists():
            info = inspect_main_agent(main_agent_path)
        else:
            info = {
                "lines": 0,
                "parse_errors": 0,
                "finalize_count": 0,
                "record_forecast_count": 0,
                "last_event": "NA",
                "mtime": None,
            }

        statuses.append(
            TaskStatus(
                task_id=task_id,
                path=task_path,
                main_agent_path=main_agent_path,
                lines=int(info["lines"]),
                parse_errors=int(info["parse_errors"]),
                finalize_count=int(info["finalize_count"]),
                record_forecast_count=int(info["record_forecast_count"]),
                summary_status=summary_by_task.get(task_id, ""),
                mtime=info["mtime"],
                last_event=str(info["last_event"]),
            )
        )
    return statuses


def process_table() -> list[dict[str, str]]:
    result = subprocess.run(
        ["ps", "-axo", "pid=,ppid=,stat=,etime=,command="],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    rows: list[dict[str, str]] = []
    for line in result.stdout.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split(maxsplit=4)
        if len(parts) < 5:
            continue
        rows.append(
            {
                "pid": parts[0],
                "ppid": parts[1],
                "stat": parts[2],
                "etime": parts[3],
                "command": parts[4],
            }
        )
    return rows


def is_relevant_process(command: str, run_dir: Path, extra_tokens: list[str]) -> bool:
    if "check_woshi_galaxy_run.py" in command:
        return False
    if "ps -axo" in command:
        return False
    if "pgrep -f" in command or "tail -" in command:
        return False

    if "main.py" in command and str(run_dir) in command:
        return True
    if "main.py" in command and run_dir.name in command:
        return True
    if extra_tokens:
        return any(token and token in command for token in extra_tokens)
    return False


def matching_processes(run_dir: Path, extra_tokens: list[str]) -> list[dict[str, str]]:
    current_pid = str(os.getpid())
    parent_pid = str(os.getppid())
    matches: list[dict[str, str]] = []
    for row in process_table():
        if row["pid"] in {current_pid, parent_pid}:
            continue
        if is_relevant_process(row["command"], run_dir, extra_tokens):
            matches.append(row)
    return matches


def latest_artifact_mtime(run_dir: Path, tasks: list[TaskStatus], summary_path: Path) -> float | None:
    mtimes = [task.mtime for task in tasks if task.mtime is not None]
    if summary_path.exists():
        mtimes.append(summary_path.stat().st_mtime)
    if not mtimes and run_dir.exists():
        mtimes.append(run_dir.stat().st_mtime)
    return max(mtimes) if mtimes else None


def overall_state(processes: list[dict[str, str]], tasks: list[TaskStatus], latest_mtime: float | None, stale_seconds: int) -> str:
    completed = sum(task.completed for task in tasks)
    total = len(tasks)
    now_epoch = utc_now().timestamp()

    if processes:
        if latest_mtime is not None and now_epoch - latest_mtime > stale_seconds:
            return "RUNNING_STALE"
        return "RUNNING"
    if total > 0 and completed == total:
        return "FINISHED"
    if completed > 0:
        return "STOPPED_PARTIAL"
    return "STOPPED_INCOMPLETE"


def build_report(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = (args.run_dir or find_default_run_dir()).resolve()
    question_path = args.question_path.resolve()
    summary_path = run_dir / "task_summary.jsonl"
    expected_ids = expected_task_ids(question_path) if question_path.exists() else []
    summary_by_task, summary_counts = summary_statuses(summary_path)
    tasks = inspect_tasks(run_dir, expected_ids, summary_by_task)
    processes = matching_processes(run_dir, args.process_token)
    latest_mtime = latest_artifact_mtime(run_dir, tasks, summary_path)
    state = overall_state(processes, tasks, latest_mtime, args.stale_seconds)

    return {
        "state": state,
        "checked_at": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z"),
        "run_dir": str(run_dir),
        "question_path": str(question_path),
        "process_count": len(processes),
        "processes": processes,
        "summary_path": str(summary_path),
        "summary_exists": summary_path.exists(),
        "summary_status_counts": summary_counts,
        "expected_task_count": len(expected_ids),
        "task_dir_count": len([path for path in run_dir.iterdir() if path.is_dir()]) if run_dir.exists() else 0,
        "completed_task_count": sum(task.completed for task in tasks),
        "incomplete_task_count": sum(not task.completed for task in tasks),
        "latest_artifact_mtime": local_timestamp(latest_mtime),
        "latest_artifact_age_seconds": None if latest_mtime is None else round(utc_now().timestamp() - latest_mtime),
        "tasks": [
            {
                "task_id": task.task_id,
                "state": task.state,
                "lines": task.lines,
                "parse_errors": task.parse_errors,
                "finalize_count": task.finalize_count,
                "record_forecast_count": task.record_forecast_count,
                "summary_status": task.summary_status,
                "mtime": local_timestamp(task.mtime),
                "last_event": task.last_event,
            }
            for task in tasks
        ],
    }


def print_text_report(report: dict[str, Any]) -> None:
    print(f"state={report['state']}")
    print(f"checked_at={report['checked_at']}")
    print(f"run_dir={report['run_dir']}")
    print(f"processes={report['process_count']}")
    print(f"summary={'present' if report['summary_exists'] else 'missing'}")
    if report["summary_status_counts"]:
        print(f"summary_status_counts={json.dumps(report['summary_status_counts'], sort_keys=True)}")
    print(
        "tasks="
        f"{report['completed_task_count']}/{max(report['expected_task_count'], report['task_dir_count'])} completed "
        f"(expected={report['expected_task_count']} dirs={report['task_dir_count']})"
    )
    print(
        f"latest_artifact_mtime={report['latest_artifact_mtime']} "
        f"age_seconds={report['latest_artifact_age_seconds']}"
    )

    if report["processes"]:
        print("processes:")
        for proc in report["processes"]:
            print(f"  pid={proc['pid']} etime={proc['etime']} stat={proc['stat']} cmd={proc['command']}")

    print("task_status:")
    for task in report["tasks"]:
        print(
            f"  {task['task_id']}: {task['state']} "
            f"lines={task['lines']} finalize={task['finalize_count']} "
            f"record_forecast={task['record_forecast_count']} "
            f"mtime={task['mtime']} last={task['last_event']}"
        )

    if report["state"] == "STOPPED_INCOMPLETE":
        print(
            "diagnosis=no live galaxy main process, no completed task evidence; "
            "inspect logs before retrying."
        )
    elif report["state"] == "STOPPED_PARTIAL":
        print(
            "diagnosis=no live galaxy main process, but some tasks finalized; "
            "collect completed cards and rerun only missing task ids."
        )
    elif report["state"] == "RUNNING_STALE":
        print(
            "diagnosis=matching process exists, but run artifacts have not changed past "
            "the stale threshold; inspect logs/API state before waiting longer."
        )


def main() -> int:
    args = parse_args()
    while True:
        report = build_report(args)
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            print_text_report(report)

        if not args.watch or report["state"] not in {"RUNNING", "RUNNING_STALE"}:
            break

        import time

        print(f"watch_sleep_seconds={args.interval}")
        time.sleep(max(1, args.interval))

    if not args.exit_code:
        return 0
    if report["state"] == "FINISHED":
        return 0
    if report["state"] in {"RUNNING", "RUNNING_STALE"}:
        return 2
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
