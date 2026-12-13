"""Analyze a public PR through Team 16 and render its findings in the Actions job summary."""

import json
import os
from html import escape
from pathlib import Path

import httpx


def summary(result: dict) -> str:
    rows = [f"### Documentation Tracker · {result['status']}", "",
            f"Commit `{result['head_commit']}` · analysis `{result['analysis_id']}`",
            f"{len(result['changes'])} changes, {len(result['issues'])} findings, "
            f"{len(result['unmapped'])} unmapped paths, {len(result['skipped'])} skipped files.", ""]
    if result["error"]:
        rows.append(f"Analysis incomplete · {result['error']['code']}")
    for issue in result["issues"]:
        rows.append(f"- `{issue['finding_id']}` {escape(issue['explanation'])}")
    if result["issues"]:
        rows.extend(["", "Review each finding using the comment procedure in docs/RELEASE.md."])
    return "\n".join(rows) + "\n"


def main() -> None:
    pr = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())["pull_request"]
    payload = {"repository": pr["head"]["repo"]["full_name"], "commit_id": pr["head"]["sha"],
               "base_commit": pr["base"]["sha"]}
    response = httpx.post("https://doc-tracker-team16.onrender.com/system/analyze", json=payload, timeout=90)
    response.raise_for_status()
    result = response.json()
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as file:
        file.write(summary(result))
    if result["status"] != "SUCCESS":
        raise SystemExit("Analysis incomplete")


if __name__ == "__main__":
    main()
