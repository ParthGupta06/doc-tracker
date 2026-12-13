"""Run exactly one pod suite. Exit 1 on malformed evidence, or unsuccessful checks with --strict."""

from __future__ import annotations

import argparse
import json
import os
import time
from collections import Counter
from pathlib import Path
from typing import Any

import httpx

OUTCOMES = {"pass", "fail", "error", "skip"}
SOURCES = {"tester", "system", "communication", "unknown"}
PLANNED = [f"T-{i:02d}" for i in range(1, 34)]


def well_formed(report: dict[str, Any]) -> list[str]:
    problems = []
    rows = report.get("results")
    coverage = report.get("coverage")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows) or not isinstance(coverage, dict):
        return ["missing results or coverage"]
    if [row.get("test_id") for row in rows] != PLANNED:
        problems.append("expected T-01 through T-33 once in order")
    for row in rows:
        if row.get("outcome") not in OUTCOMES:
            problems.append(f"{row.get('test_id')}: bad outcome")
        if not isinstance(row.get("message"), str) or not row["message"].strip():
            problems.append(f"{row.get('test_id')}: empty message")
        if row.get("outcome") == "error" and row.get("source") not in SOURCES:
            problems.append(f"{row.get('test_id')}: error without valid source")
    for key in ["code", "component", "system"] + (["model"] if "model" in coverage else []):
        item = coverage.get(key)
        if not isinstance(item, dict) or not isinstance(item.get("basis"), str) or not item["basis"].strip():
            problems.append(f"coverage.{key} missing or without basis")
            continue
        covered, total = item.get("covered"), item.get("total")
        if "covered" in item and "total" in item and covered is None and total is None:
            continue
        if type(covered) is not int or type(total) is not int or not 0 <= covered <= total:
            problems.append(f"coverage.{key}: invalid counts")
    return problems


def run_once(client: httpx.Client, tester: str, sid: str) -> httpx.Response:
    try:
        response = client.post(f"{tester}/test/run", json={"session_id": sid})
        if response.status_code == 200:
            return response
        print(f"run -> HTTP {response.status_code}, looking up stored report")
    except httpx.TransportError as exc:
        print(f"run -> {type(exc).__name__}, looking up stored report")
    for _ in range(31):
        response = client.get(f"{tester}/test/report", params={"session_id": sid})
        if response.status_code != 409:
            return response
        time.sleep(2)
    return response


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tester", default=os.environ.get("TESTER_BASE_URL"))
    parser.add_argument("--target", default=os.environ.get("TARGET_BASE_URL"))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument("--strict", action="store_true", help="fail CI on fail/error or an entirely skipped suite")
    parser.add_argument("--self-test", action="store_true", help="require same-team design coverage")
    args = parser.parse_args()
    if not args.tester or not args.target:
        parser.error("--tester and --target (or TESTER_BASE_URL / TARGET_BASE_URL) are required")
    tester, target = args.tester.rstrip("/"), args.target.rstrip("/")
    with httpx.Client(timeout=args.timeout) as client:
        setup = client.post(f"{tester}/test/setup", json={"target_url": target}, timeout=120)
        print(f"setup -> HTTP {setup.status_code} {setup.text}", flush=True)
        if setup.status_code != 201:
            return 2
        sid = setup.json()["session_id"]
        response = run_once(client, tester, sid)
        if response.status_code != 200:
            print(f"report -> HTTP {response.status_code}. Recover via {tester}/test/report?session_id={sid}")
            return 2
        report = response.json()
    if args.out:
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if not isinstance(report, dict) or report.get("session_id") != sid or report.get("target_url") != target:
        print("MALFORMED: session or target mismatch")
        return 1
    problems = well_formed(report)
    if args.self_test and "model" not in report.get("coverage", {}):
        problems.append("missing self-test model coverage")
    if problems:
        print("\n".join(problems))
        return 1
    counts = Counter(row["outcome"] for row in report["results"])
    print(f"session {sid}: " + " ".join(f"{key}={counts[key]}" for key in ("pass", "fail", "error", "skip")))
    for row in report["results"]:
        if row["outcome"] in ("fail", "error"):
            print(f"  {row['test_id']} {row['outcome']}: {row['message']}")
    for key, item in report["coverage"].items():
        print(f"  coverage.{key}: {item['covered']}/{item['total']}")
    return int(args.strict and (counts["fail"] + counts["error"] > 0 or counts["pass"] == 0))


if __name__ == "__main__":
    raise SystemExit(main())
