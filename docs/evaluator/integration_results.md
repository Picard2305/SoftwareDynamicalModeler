# Telemetry evaluator integration verification

The user approved the [integration plan](python_project_integration_plan.md) and directed that the original Python checkout’s uncommitted work be preserved and live paging remain disabled. The integration branch is `integration/telemetry-evaluator` in the isolated checkout. Its source checkpoint is `9214204`, based on the original Python repository’s `239523e`. The `sdmodeler` submodule remains at `852cd714dc342ba2476ae1064c791573c3b29cb3`.

## Local verification

| Check | Observed result |
| --- | --- |
| Python baseline | **206 passed, 29 existing PySINDy warnings** in 117.05 s. The existing archived queue-analysis reproduction was part of the suite. The native shared-counter k6 executable was enabled. |
| Installation and public CLI acceptance | The import acceptance test first failed because the evaluator module was absent. After import, the registry initially exposed the native adapter as an ordinary synthetic profile, which broke the original demo. Restricting the demo to its original six synthetic profiles restored that CLI. |
| Native adapter acceptance and components | Six initial cases failed for the missing CLI and timing logic. The reviewed adapter and demo passed nine focused tests, including missing and contradictory terminal outcomes, duplicate submissions, uncertainty at the deadline, and read-only input handling. |
| Combined Windows regression | **325 passed, 29 existing PySINDy warnings** in 499.34 s. The combined run enabled the local Collector v0.167.0 and the shared-counter k6 executable. `pip check` in the combined environment reported no broken requirements. |
| Fresh dependencies | Created an isolated virtual environment and installed both requirements files from 34 cached wheels. `pip check` passed. The public package index did not supply the dependencies in this environment. The test requirements now explicitly include the plotting dependencies used by the existing CLI tests. |
| Fresh Windows checkout | **14 passed, one existing PySINDy warning** in 127.44 s in the newly installed environment and a checkout path containing a space. The tests covered both CLIs, the native adapter, raw fixture bytes, archived analysis reproduction, repository hygiene and plotting. A subsequent native smoke produced 2/2 timely HTTP acknowledgments and 1/2 timely observed worker completions. The checkout remained clean. |
| Older evaluator database | Migrated a disposable copy of a real schema-2 evaluator store to schema 5. All 28 revision replays matched and SQLite integrity and foreign-key checks passed. The source database digest was unchanged. |
| Frozen imported artifacts | Tested hashes of the actual Git blobs and working-tree files. The test first failed because Git normalized captured CRLF bytes. Scoped Git attributes now preserve each original capture and evidence file. The focused regression passed. |
| Original work preservation | Verified 2,596 original files against their recorded digests, including the archived research records. The original Git status and tracked diff also matched. The isolated copy preserved 2,592 bytes-identical original files. Its four intentional updates were `.gitignore`, the main README, test dependencies and the appended traceability section. The untracked raw research records remain in both working trees and outside the integration commits. |
| Rollback rehearsal | Switched the disposable verification checkout to the prerequisite checkpoint and verified that the evaluator directory was absent. The original CLI, archived reproduction and repository-hygiene tests passed **10 tests** with two existing warnings in 91.79 s. The same checkout was returned to the integration revision. |

The integration runner logs, dirty working-tree manifest, SQLite migration report and archived standalone runtime logs are in the adjacent local `integration/evidence/` directory outside this checkout. [Imported artifact fingerprints](import-provenance.json) identify the standalone source evidence carried into the branch.

## Requirement audit

| Requirement | Evidence and status |
| --- | --- |
| INT-01 / INT-AC-01 | Local verification complete. Original source and submodule checks passed. The Python baseline and combined suite both reproduced the archived queue analysis. |
| INT-02 / INT-AC-02 | Local verification complete. A fresh Windows checkout and isolated install passed both public CLI checks, the evaluator demo and pinned replay. The offline install resolved both requirements files and `pip check` passed. |
| INT-03 / INT-AC-03, INT-AC-04 | Local verification complete. Two actual caller acknowledgments and one observed successful completion matched the synthetic oracle. The duplicate attempt did not inflate counts. Lost or contradictory outcomes withheld the completion verdict, while the prior durable queue contract passed regression. The importer recorded new receipt time and provenance without changing the source records. |
| INT-04 / INT-AC-05 | Local verification complete. The combined suite covered scoped reads, evaluator restart and test-inbox idempotency. Schema-2 migration, replay, artifact hashes and the ignored runtime path were checked. Native operation does not configure notifications. The governed configuration rejected live delivery in the existing acceptance tests. |
| INT-05 / INT-AC-06 | Windows combined and clean-checkout regression, Collector recovery, archived analysis and rollback passed. The CI workflow declares Windows and Linux checks. Execution of the Linux CI job remains pending. Target deployment, native workload and operator evidence remain in the separate rollout register. |

## Code review

Review scope included the native input adapter, queue rule, smoke CLI, evidence fields, dependency wiring, CI and new or changed acceptance tests. The unchanged import carries its standalone audit. The review checked clear domain names, component boundaries, side effects, source protection, shared logic, and observable tests.

| Finding | Disposition |
| --- | --- |
| The synthetic profile demo enumerated the newly registered observed-queue profile, which needs native queue input. | Corrected. The normal demo retains its six fixture profiles and the dedicated native demo supplies its own observed queue inputs. |
| The native importer could classify a worker result despite disagreement between lifecycle and job records. | Corrected. A conflicting terminal result produces insufficient completion evidence. The new acceptance case establishes this behavior through the public interface. |
| Git converted the original bytes of imported frozen artifacts. | Corrected. Scoped attributes preserve raw fixture and evidence bytes. The SHA-256 test verifies the committed and checked-out bytes. |

**Clean Code gate** — Pass. All findings above were corrected and rechecked. No workflow or scientific-protocol deviations were approved. Live paging remains disabled.
