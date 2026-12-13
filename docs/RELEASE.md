# Team 16 operations and validation • v0.6.1

## Build and release

1. Use Git and Python 3.13 on Linux or macOS. From the project root follow the [README](../README.md) environment setup. For a fresh release run the following commands with both evidence variables unset so fixture tests cannot write to an operational store.

```sh
ruff check .
mypy doctracker
pip-audit -r requirements.txt
python -m scripts.export_openapi --check
coverage run --source=doctracker -m pytest -v
coverage report
docker build -t doctracker .
```

2. Review the [branch workflow](../.github/workflows/ci.yml) and select the exact passing commit. For public pull requests its last static job step calls the registered analyzer with the PR head repository and head/base SHAs. Open the Actions job summary for the analysis ID, counts and findings. A missing base in a fork, failed check or service error requires inspection. The workflow has read-only repository permission.
3. The registered service is **doc-tracker-team16**. [render.yaml](../render.yaml) specifies Docker, Ohio, Free, auto-deploy off and health path `/system/health`. [Dockerfile](../Dockerfile) installs Git and the pinned requirements, drops to appuser and starts a single Uvicorn process on PORT (8000 locally). On Render select that commit for manual deployment or configure the service-specific secret RENDER_DEPLOY_HOOK in Actions before pushing a version tag. Check that the repo variable DEPLOY_BASE_URL equals `https://doc-tracker-team16.onrender.com`. A tag workflow with the hook configured asks Render to deploy its SHA. The job polls both health endpoints for the same commit and runs contract probes and the suite. A release tag alone establishes source identity.
4. Verify the two JSON responses against the tag and deployment log. Save them with UTC time, the Render event and suite artifacts. Run the [README recipes](../README.md) sequentially. For reverse tests use Team 15's base `https://documentationmodeldrifter-production.up.railway.app/tester` and change only the target. Keep each service version, CLI output and report. Registry row 24 should list the two Team 16 bases, contract 2.5.0 §8 link and limits below.
5. For rollback, first export required local analyses, select the previous known good commit, preserve the same evidence settings, verify both health responses, then repeat retrieval and the pod suite. A redeploy invalidates in-memory sessions. The prior release can read its original analysis records. Review imports require v0.6.1.

```sh
git rev-parse 'v0.6.1^{commit}'
curl -fsS https://doc-tracker-team16.onrender.com/system/health
curl -fsS https://doc-tracker-team16.onrender.com/tester/health
python scripts/contract_status.py https://doc-tracker-team16.onrender.com/system
```

## Configuration and recovery

| Setting | Use |
|---|---|
| FIXTURE_REPO | Defaults to ParthGupta06/doc-tracker-fixtures. The second fixture is kaan-kanadasi/doc-tracker-model-fixtures. Contract §3 fixes both histories. |
| TESTER_BASE_URL, TARGET_BASE_URL | CLI alternatives to --tester and --target. Use distinct base paths with no test suffix, credentials, query or fragment. |
| TESTER_SETUP_TIMEOUT, TESTER_CALL_TIMEOUT | Seconds per outgoing setup and request, capped at 110 and 90. The code report has a 15-second limit. |
| EVIDENCE_DIR | Local directory, default data/runs. For a local process restart use the same directory. |
| EVIDENCE_REPO, EVIDENCE_TOKEN | Configure both on Render for durable evidence. Use an initialized, dedicated GitHub repository and a fine-grained token with Contents read/write on only that repository. Store the token in Render's secret settings. Partial configuration fails startup. |
| EVIDENCE_BRANCH | Existing evidence branch, default main. Keep it separate from reviewed code. |
| REVIEW_REPO | Designated public team issue/PR repository, default ParthGupta06/doc-tracker. |
| RENDER, RENDER_GIT_COMMIT | Render supplies the environment marker and commit. They control hosted target restrictions and health identity. |

No grader credentials are required for the suite or public analysis. Use approved public fixtures. For review access, the team owner manages GitHub collaborator invitations through the course's private channel. Production evidence is readable via IDs, so use public test data only. Check repository permissions and token expiration after rotation. If the backend or branch changes, export the old files, copy them under identical keys, compare them and check GETs before switching. The application reads a single active store.

## Execute and recover a test session

The CLI calls tester POST /test/setup with target_url. The tester generates an ID, calls system POST /test/setup with that ID and an empty setup object and waits for 201. Limits are 120 seconds for tester setup, 90 for system setup, 600 for a tester run and 90 per project call. A competing setup gets 409 until coverage is read or 720 seconds elapse. Always start a new session to repeat a suite.

The CLI submits one POST /test/run. If the response is lost or the tester aborts, it polls GET /test/report with the same ID. After a 409, poll again later. To recover manually, set SID to the ID printed by setup and run the command below. A 404 after an instance restart requires fresh setup.

```sh
curl -fsSG https://doc-tracker-team16.onrender.com/tester/test/report --data-urlencode "session_id=$SID"
```

Check one T-01 to T-33 row each, in order. A pass can be an expected error. A fail records an observed mismatch, an error identifies the source that prevented evaluation, and a skip records an unexecuted case. Code measures system lines, component counts answered components, system counts judged criteria, and model measures [design requirements](SYSTEM.md#design-coverage) only for self-tests. Null counts require a reason. On Team 16 inspect any skips other than T-22 and T-24 to T-33. On Team 15 the expected skips are T-18 to T-20. Compare the JSON response and subsequent lookup. Save reports externally before service restarts.

## Review a finding

1. POST a public commit to /system/analyze. The c1 fixture supplies two findings for a rehearsal. Record the returned analysis_id, head_commit and each finding_id. Inspect the change and document first.

```sh
SYSTEM=https://doc-tracker-team16.onrender.com/system
curl -fsS "$SYSTEM/analyze" -H 'Content-Type: application/json' -d '{"repository":"ParthGupta06/doc-tracker-fixtures","commit_id":"add930c827b4f242d173fe6d26ebc068c8dd65fb"}'
```

2. A human GitHub owner or collaborator posts one unedited conversation comment on a designated REVIEW_REPO issue or PR. Use exactly `/doctracker ANALYSIS_ID FINDING_ID HEAD_COMMIT CONFIRMED` or replace the final word with `DISMISSED`. Substitute the three returned identifiers, with the full head SHA. Copy the numeric ID following #issuecomment- from the comment permalink.
3. Set AID, FID and COMMENT_ID to those values. The importer fetches the comment itself. The first accepted decision for that analysis and finding wins. Replays return 409. A lookup after a lost response resolves whether the write succeeded.

```sh
curl -fsS "$SYSTEM/analysis/$AID/reviews/$FID" -H 'Content-Type: application/json' -d "{\"comment_id\":$COMMENT_ID}"
curl -fsS "$SYSTEM/analysis/$AID/reviews/$FID"
curl -fsS "$SYSTEM/analysis/$AID"
```

4. For AC-05, confirm one synthetic fixture finding, dismiss another, and try a non-collaborator's command on a fresh finding. Expect 201, 201 and 403. Keep the two records, links, denied status and an unchanged analysis. An unavailable GitHub check returns 503. Restore connectivity or wait for quota reset. An original decision cannot be edited through this API. Reanalyze for a correction.

## Verify durability

Run capture against the registered service with storage=github. Save the timestamped deployment event, perform a controlled restart or redeployment, check the same commit and storage mode, then run verify with the same file. It checks both full JSON documents. A successful read by itself does not establish a restart. Choose a new evidence filename for each rehearsal.

```sh
python scripts/check_restart.py capture https://doc-tracker-team16.onrender.com/system restart.json
python scripts/check_restart.py verify https://doc-tracker-team16.onrender.com/system restart.json
```

## Monitor and maintain

- **User experience.** Probe both health paths and a known small analysis followed by GET. Record successful round-trip proportion, status codes, ERROR bodies and end-to-end duration from an external client. Inspect p95 over a defined window and keep cold starts separate. A healthy process can still lose access to Git or storage.
- **Diagnostics.** Render Events shows deploy and restart times. Logs contain analysis IDs, stage, commit, config, status, duration_ms, changes, findings, skips and storage on successful persistence. Pair started and completed or stopped events. Count write/read failures and session conflicts separately. Compare Render memory, CPU, usage and transfer charts with latency. These are operator procedures. Automated alerts and an aggregated application dashboard remain future work.
- **Incidents.** For 500 check the failed stage, disk, evidence branch, token permissions and GitHub limits. Treat uncertain writes as unresolved until checked. For 409 retrieve the active report or wait for expiry. For a mismatch preserve the exact JSON and IDs, reproduce the pinned input locally and add a regression. Review requirement changes with both teams before bumping the shared files. Rerun the full suite after updates. Track dependency advisories and refresh generated schemas with `python -m scripts.export_openapi` after reviewing changes.
