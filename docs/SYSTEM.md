# Documentation Tracker • Team 16, Pod 15/16 • v0.6.1

The registered host is https://doc-tracker-team16.onrender.com. Check both health responses against the intended Git commit before assigning hosted results to this version. [Operations](RELEASE.md) and [validation](evidence/phase6/) document release checks.

The course testing interface governs the common endpoints. The agreed [pod contract 2.5.0](contract/pod-contract.md) §9 resolves differences with the [v1.1 specification](contract/spec-v1.1.md). The [mapping](contract/mapping-v1.1.yaml) and two golden files are pinned. Team 16 adds review endpoints without changing any shared field or test ID.

## 1. What the system does

`POST /system/analyze` takes a public GitHub repository (`owner/name`), a commit and an
optional base. It resolves the base (first parent, or the empty tree for a root commit),
lists every changed file with `git diff-tree -r -M`, classifies each path under
`mapping-v1.1`, runs the prose documentation detector on mapped implementation files and
saves the result once. `GET /system/analysis/{id}` returns that saved result unchanged.
`GET /system/health` lists `features: ["prose_detector"]`.

For each change, classification and detection use the same ordered mapping. The detector flags documentation drift for people to review. It never decides that a
document is correct, and every finding starts `PENDING_REVIEW`.

## 2. Interface (contract 2.5.0)

| Operation | Success | Errors |
|---|---|---|
| POST /system/analyze | 200 AnalysisResult (`status` SUCCESS, or ERROR with `CHANGE_LIMIT_EXCEEDED` / `MAPPING_UNSUPPORTED`) | 400 INVALID_REQUEST; 404 REPOSITORY_NOT_FOUND, COMMIT_NOT_FOUND; 500 ANALYSIS_FAILED, STORAGE_FAILED |
| GET /system/analysis/{analysis_id} | 200 the saved result, unchanged | 404 ANALYSIS_NOT_FOUND; 500 STORAGE_FAILED |
| GET /system/health | 200 status, tool_version, config_version, storage, features | none |
| POST /system/generate | not implemented (optional, `model_drift` only) | |
| POST /system/analysis/{analysis_id}/reviews/{finding_id} | 201 separate decision from a verified GitHub comment | 400 invalid body, 403 denied, 404 missing finding, 409 duplicate, 500 storage, 503 verification unavailable |
| GET /system/analysis/{analysis_id}/reviews/{finding_id} | 200 decision | 404 missing, 500 storage |
| POST /system/test/setup | 201 session_id | 400; 409 duplicate id or another session active (until its report is read, at most 720 s); 500 |
| GET /system/test/report | 200 coverage.code for the session | 400; 404; 409 preparing; 500 |
| POST /tester/test/setup | 201 session_id | 400; system failure forwarded; 500 communication |
| POST /tester/test/run | 200 suite report (T-01 to T-33) | 400 invalid ID; 404; 409 already run; 500 run limit reached |
| GET /tester/test/report | 200 stored report | 400; 404; 409 not finished |

FastAPI's default 422 is replaced by 400 INVALID_REQUEST. Field names and enums follow
[pod-contract.openapi.yml](contract/pod-contract.openapi.yml); the generated documents are in
[openapi/](../openapi/).

## 3. Models

### 3.1 Architecture and data flow

```mermaid
flowchart TB
  Client["Engineering, compliance, grader or PR job"]
  Staff["Reviewer with a GitHub account"]
  subgraph Render["Service boundary • one Docker container, one Uvicorn process"]
    T["Tester /tester • 33 cases"]
    TR[("RAM • reports and session IDs")]
    C1["C1 /system validation and routing"]
    Cov["Session line coverage"]
    C2["C2 Fetch and resolve • temporary bare clone"]
    C3["C3 Diff and classify"]
    M[("mapping-v1.1")]
    C4["C4 Prose and Python AST checks"]
    C5["C5 Build and persist"]
    C6["C6 Read saved analysis"]
    C7["C7 Verify and import an authorized decision"]
    S{"Configured store"}
    L[("Local files • ephemeral on Render")]
    Log[("Structured stdout")]
    T <--> TR
    T -->|self-test requests| C1
    C1 <--> Cov
    C1 --> C2 --> C3 --> C4 --> C5
    M --> C3
    M --> C4
    C1 --> C6
    C1 --> C7
    C5 --> S
    C6 <--> S
    C7 <--> S
    S <--> L
    C5 --> Log
  end
  Client -->|HTTPS setup, run, report| T
  Client <-->|HTTPS analysis, retrieval and review IDs| C1
  T <-->|HTTPS pod calls and results| Peer["Team 15 system"]
  C2 <-->|HTTPS Git objects| Repo["Untrusted public GitHub input"]
  Staff -->|decision| GH["GitHub issue or PR comment"]
  C7 <-->|HTTPS comment lookup| GH
  S <-->|optional authenticated HTTPS| Durable[("Separate GitHub evidence repository")]
```

C2 reads public input through Git. C7 reads the designated GitHub review thread and writes a distinct record through the same store as C5. Local disk and GitHub are alternative backends. The tester calls the selected system over HTTP, including during self-tests. C3 classifies paths both during detection and when assembling the change list.

### 3.2 Analysis lifecycle

```mermaid
stateDiagram-v2
  [*] --> Validate
  Validate --> Rejected400: invalid body or field
  Validate --> Resolve: valid request
  Resolve --> NotFound404: repository or commit missing
  Resolve --> Failed500: git failure or 60 s timeout
  Resolve --> DiffClassify: head and base resolved
  DiffClassify --> ErrorResult: more than 2000 changed files
  DiffClassify --> Detect: within limit
  Detect --> ErrorResult: mapped document has unsupported type
  Detect --> SuccessResult: every mapped check completed
  ErrorResult --> Persist
  Detect --> Failed500: unreadable required blob or parse failure
  SuccessResult --> Persist
  Persist --> Saved200: exclusive local link or GitHub 201
  Persist --> Failed500: STORAGE_FAILED
  Rejected400 --> [*]
  NotFound404 --> [*]
  Failed500 --> [*]
  Saved200 --> [*]
```

### 3.3 Classification and detection decision model

Classification: first matching rule wins, in the order REQUIREMENT, SPECIFICATION,
ARCHITECTURE, DESIGN, IMPLEMENTATION, DOCUMENTATION, else OTHER. Binary and other
unsupported files are listed in `skipped` with `UNSUPPORTED_FILE_TYPE`.

Detection, for each changed IMPLEMENTATION path:

| Condition | Result |
|---|---|
| No mapping entry, and the path was added or modified | listed in `unmapped`; no finding |
| Mapped document has an unsupported extension | saved ERROR, `MAPPING_UNSUPPORTED` |
| Source deleted and its document still exists | ORPHANED_DOCUMENTATION |
| Document absent at head | MISSING_DOCUMENTATION |
| Document exists but did not change in the diff | OUTDATED_DOCUMENTATION |
| Python source: new public function, class or UPPER_CASE constant not named in the document | UNDOCUMENTED_SYMBOL (fact = name) |
| Removed symbol still named in the document | STALE_REFERENCE |
| Parameter added and not named, or removed and still named | STALE_SIGNATURE (fact = function.param) |
| Constant value changed and the document still shows the old value or lacks the new one | STALE_VALUE |

Layer 2 parses Python with `ast.parse` and `ast.literal_eval`; it never imports or runs
the code. `finding_id = "fnd-" + sha256("{head}|{type}|{code}|{doc}|{fact or ''}")[:16]`.

### 3.4 Information model

```mermaid
classDiagram
  class AnalysisResult {
    analysis_id: an-32hex
    repository: owner/name
    head_commit: sha40
    base_commit: sha40 or null
    config_version: mapping-v1.1
    tool_version: string
    status: SUCCESS or ERROR
    unmapped: list of paths
    created_at: ISO 8601 UTC
  }
  class Change {
    path: string
    old_path: string or null
    change_type: ADDED MODIFIED DELETED RENAMED COPIED TYPE_CHANGED
    category: 7 categories
  }
  class Skipped {
    path: string
    reason: UNSUPPORTED_FILE_TYPE
  }
  class Finding {
    finding_id: fnd-16hex
    issue_type: 7 types
    code_file: string
    documentation_file: string
    change_category: IMPLEMENTATION
    fact: string or null
    explanation: string
    verification_status: PENDING_REVIEW
  }
  class ErrorBody {
    code: string
    message: string
  }
  AnalysisResult "1" *-- "0..*" Change : changes
  AnalysisResult "1" *-- "0..*" Skipped : skipped
  AnalysisResult "1" *-- "0..*" Finding : issues
  AnalysisResult "1" *-- "0..1" ErrorBody : error
  class Review {
    analysis_id: string
    finding_id: string
    head_commit: sha40
    reviewer: GitHub login
    reviewer_id: integer
    decision: CONFIRMED or DISMISSED
    reviewed_at: UTC datetime
    comment_url: string
  }
  Finding "1" -- "0..1" Review : keyed by analysis and finding
```

### 3.5 Tester: one test's outcome (contract 2.5.0, sections 4 and 5)

```mermaid
flowchart TD
  Start["Next test T-01 to T-33"] --> Limit{"570 s run limit reached?"}
  Limit -->|yes| SkipLimit["In progress: tester error. Remaining: skip. Save and return 500."]
  Limit -->|no| Needs{"Needs a feature?"}
  Needs -->|no| Run["Send project calls, compare with golden-outputs.json"]
  Needs -->|yes| Health{"GET /health answered at start?"}
  Health -->|no| ErrHealth["error, source communication or system"]
  Health -->|yes| Has{"Target lists the feature?"}
  Has -->|yes| Run2["Send calls, compare with golden or model-golden answers"]
  Has -->|no| Fallback{"T-21 on a model_drift target,<br/>or T-23 on any target?"}
  Fallback -->|yes| L2["T-21: /analyze at L2 twice<br/>T-23: L8 must answer 200 SUCCESS"]
  Fallback -->|no| SkipFeat["skip: target does not implement the feature"]
  Run --> Outcome["pass, fail, or error (system / communication)"]
  Run2 --> Outcome
  L2 --> Outcome
  Outcome --> Cover["Components count when the target answered;<br/>criteria count only on pass or fail"]
  Cover --> End{"Last test?"}
  End -->|no| Start
  End -->|yes| Report["Read code coverage, add design coverage on self only, store report then return 200"]
```

T-18 to T-21 need `prose_detector`; T-22 and T-24 to T-33 need `model_drift`; T-23 runs on
every system (on a system without `model_drift`, L8 must answer 200 SUCCESS). On our system
the tester therefore runs 22 tests and skips 11; on Team 15's system it runs 30 and skips 3.

## 4. Review and storage decisions

1. **Reproducibility (REQ-01/02/07).** Phase 2 §7.2 selected explicit links and deterministic rules. The three mappings cover model, training and tokenizer files. Python module-level comparisons add evidence beyond co-change. A rewritten but misleading explanation can still pass. There is no runtime LLM. See the [investigation](MAPPING_INVESTIGATION.md).
2. **Preserve the first result (REQ-03/04/06).** Each run uses its own an-UUID. A first authorized review creates a separate key combining analysis and finding, since identical findings can recur across runs. Further imports for that pair return 409. Corrections require a new run. GET returns older analysis JSON directly, preserving earlier field layouts.
3. **Authorize from GitHub (AC-05).** The importer reads a public issue or PR conversation comment in REVIEW_REPO. It requires an unedited GitHub User comment with OWNER or COLLABORATOR association and an exact decision command. The stored author, numeric ID and time come from GitHub. This replaces the planned separate permission lookup with an association policy for the designated team repository. It trusts repository membership and account control. A mistaken collaborator grant therefore permits decisions. See [review steps](RELEASE.md#review-a-finding).
4. **Deployment (AC-06).** A successful local save publishes a synced temporary file via an exclusive hard link. GitHub mode serializes create requests in one worker, omits an update SHA and requires 201. Reads go to the configured backend. Loss of the network can leave a write outcome uncertain. Local files on a disposable instance have no redeploy guarantee. GitHub administrators can change the underlying history.
5. **State.** The tester retains each ID, target and completed report until restart. The system admits one session until report read or 720 seconds, then freezes its coverage on the next setup. Direct project calls lack a session ID and can affect counts during a suite. A restart clears sessions. Run a single worker.

## Design coverage

Design v0.6.1 uses ten observable requirements. A requirement counts once when all its mapped pod cases finish pass or fail. Skips and errors leave it uncovered. The two supplementary requirements remain in the denominator. The earlier v0.6.0 architecture count covered C1-C6. Since C7 is now implemented, this measurement follows the course design-requirements definition. See [tester implementation](../doctracker/tester/app.py) and [coverage checks](../tests/test_model_coverage.py).

| ID | Design requirement | Pod or supplementary checks |
|---|---|---|
| D1 | Resolve default, explicit and empty-tree bases | T-01, T-06, T-07 |
| D2 | Distinguish change kinds, categories, renames and skips | T-02 to T-05 |
| D3 | Distinguish absent, unchanged and co-updated prose | T-18 to T-20 |
| D4 | Initialize every finding for human review | T-21 |
| D5 | Keep separate retrievable runs and reject unknown IDs | T-14 to T-16 |
| D6 | Reject invalid inputs and missing resources predictably | T-08 to T-13 |
| D7 | Produce stable significant fields across five runs | T-17 |
| D8 | Process the L8 trap fixture successfully | T-23 |
| D9 | Preserve authorized decisions separately and reject untrusted comments | Supplementary tests/test_phase6.py |
| D10 | Retrieve two unchanged runs after a process restart | Supplementary scripts/check_restart.py |

## Limits and residual gaps

| ID | Consequence and response |
|---|---|
| LIM-01 | Review imports depend on a public GitHub comment and GitHub availability. Verify real human decisions on the deployed release. |
| LIM-02 | Team 16 implements prose only. T-22 and T-24 through T-33 skip. Run the separate C7 checks. |
| LIM-03 | Ephemeral storage loses history on replacement. Enable dedicated evidence storage and demonstrate retrieval after redeploy. |
| LIM-04 | Free-tier idle starts consume the setup budget. Check health before a scheduled run. |
| LIM-05 | Only explicitly mapped paths and selected Python facts receive detailed review. Inspect unmapped changes manually. |
| LIM-06 | A stalled session blocks others for up to 720 seconds. Retrieve the report or await expiry. |
| LIM-07 | Public GitHub only. Over 2,000 changed files yields saved ERROR. Required blobs over 1,000,000 bytes or invalid text can cause HTTP 500. Each Git command has 60 seconds. |
| LIM-08 | Check both versions and commit identities at the registered host. Stale deployments can still return healthy status. |
