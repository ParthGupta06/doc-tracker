# Documentation Tracker

Team 16 · Pod 15/16 · ECE 30861 / CSCI 46500 · Fall 2026

Documentation Tracker compares GitHub commits, classifies the diff, flags drift in explicitly mapped documents, and saves one JSON record per analysis. The Phase 6 source release is **v0.6.1**. Use the registered host's health responses to identify its running version. [Dated service observations](docs/evidence/phase6/health.json)

| Registered service | Base URL |
|---|---|
| System | https://doc-tracker-team16.onrender.com/system |
| Tester | https://doc-tracker-team16.onrender.com/tester |

## Run the pod suite

From a checkout with Python 3.13, Git and internet access, use a virtual environment. The published fixtures require no login or reset.

```sh
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python scripts/run_suite.py --tester https://doc-tracker-team16.onrender.com/tester --target https://doc-tracker-team16.onrender.com/system --self-test --strict --out self.json
python scripts/run_suite.py --tester https://doc-tracker-team16.onrender.com/tester --target https://documentationmodeldrifter-production.up.railway.app/system --strict --out peer.json
```

To test the checked-out release locally, run `python -m pytest -q`, then `python -m uvicorn doctracker.main:app --host 127.0.0.1 --port 8000`. In a second activated terminal run the same command with both service hosts replaced by `http://127.0.0.1:8000`. The first pytest run mirrors Team 15's public fixture. The HTTP suite uses both public GitHub repositories directly.

Every report contains 33 ordered results. Team 16 expects 22 passes and 11 feature skips. Team 15 expects 30 passes and 3 skips. The CLI validates the report, and `--strict` fails on a failure, error or wholly skipped suite. `--self-test` additionally requires design coverage. See [setup, recovery and coverage](docs/RELEASE.md).

## Engineering records

- [Phase 6 report](docs/PHASE6.md) and [run evidence](docs/evidence/phase6/)
- [Architecture, requirements mapping and known limits](docs/SYSTEM.md) and [printable figures](output/pdf/Phase6-Engineering-Figures.pdf)
- [Operator and reviewer runbook](docs/RELEASE.md)
- [Shared contract 2.5.0](docs/contract/pod-contract.md), [requirements](docs/contract/spec-v1.1.md), [system API](docs/contract/pod-contract.openapi.yml), [tester API](docs/contract/pod-tester.openapi.yml)
- [Generated API descriptions](openapi/) and [detector investigation](docs/MAPPING_INVESTIGATION.md)
