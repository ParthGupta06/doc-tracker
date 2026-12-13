"""AC-06. Capture c2 twice, then verify the same records after an operator restart."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("capture", "verify"))
    parser.add_argument("system")
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    system = args.system.rstrip("/")
    with httpx.Client(base_url=system + "/", timeout=90) as client:
        health = client.get("health").raise_for_status().json()
        now = datetime.now(UTC).isoformat()
        if args.step == "capture":
            manifest = Path(__file__).resolve().parents[1] / "doctracker/tester/commits.json"
            sha = json.loads(manifest.read_text())["commits"]["c2-add-mod-del"]
            body = {"repository": "ParthGupta06/doc-tracker-fixtures", "commit_id": sha}
            runs = [client.post("analyze", json=body).raise_for_status().json() for _ in range(2)]
            if any(run["status"] != "SUCCESS" or run["head_commit"] != sha for run in runs):
                raise SystemExit("Fixture did not complete")
            if runs[0]["analysis_id"] == runs[1]["analysis_id"]:
                raise SystemExit("Duplicate analysis ID")
            record = {"system": system, "before": now, "health": health, "runs": runs}
        else:
            record = json.loads(args.evidence.read_text())
            if record["system"] != system:
                raise SystemExit("Different target")
            record.update(after=now, health_after=health)
        for run in record["runs"]:
            analysis_id = run["analysis_id"]
            retrieved = client.get("analysis/" + analysis_id).raise_for_status().json()
            if retrieved != run:
                raise SystemExit(f"Record changed: {analysis_id}")
            print(f"{analysis_id} matched every saved field")
    record[args.step + "_matched"] = True
    with args.evidence.open("x" if args.step == "capture" else "w") as output:
        json.dump(record, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
