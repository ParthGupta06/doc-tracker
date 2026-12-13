# Mapping investigation and Phase 6 disposition

Baseline: Phase 2 sections 3.1, 4.1, 6.2 and Risk 1. The implemented rule is a
warning heuristic based on explicit paths and file co-change. No confidence score
is included. These are Team 16 implementation/test observations, not newly approved
pod expectations or a claim that semantic correctness is solved.

| Fixture | Label / expected behavior | Automated observation |
|---|---|---|
| c1-impl-only | Changed model, unchanged document | OUTDATED_DOCUMENTATION and UNDOCUMENTED_SYMBOL |
| c8-missing-doc | Added tokenizer, expected document absent | One MISSING_DOCUMENTATION finding |
| c7-code-and-doc | Correct source/document update | No warning |
| c5-docs-only | Documentation-only update | No warning |
| c9-incorrect-doc | Source threshold 0.8, edited document still says 0.6 | STALE_VALUE in the retained Python fact check |
| c10-unreadable-doc | Changed mapped markdown contains binary bytes | FileUnreadable, API 500 ANALYSIS_FAILED, no saved result |

The Phase 4 co-change prototype missed c9. Team 16 added deterministic Python fact comparisons in the agreed v1.1 detector. See [the retained tests](../tests/test_detection.py), [detector](../doctracker/system/detect.py), and [contract §§1 and 3](contract/pod-contract.md). An unrelated edit to a document can still hide semantic errors outside these checks. c9 and c10 are local extensions. The shared suite uses the original pinned c0-c8 inputs.
