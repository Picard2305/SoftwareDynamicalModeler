# Zenflow and Zencoder workflow setup

The repository instructions in `AGENTS.md` and `docs/development_process.md` define the coding process. For a Zenflow task or Zencoder saved prompt, use the following text.

## Task instruction

Follow `AGENTS.md` and `docs/development_process.md`. Begin with BDD discovery and prepare the PRD, stable requirement and acceptance IDs, verification methods, technical design, test plan, and proposed implementation sequence. Update the applicable requirements traceability record before implementation. Surface material ambiguities and decisions for approval. Present the complete proposal and wait for explicit user approval of the design and test plan. Do not implement while approval is pending.

After approval, work feature by feature using executable acceptance tests and component tests first. Record RED for the intended reason, implement the minimum behavior, verify GREEN, refactor, and rerun relevant tests. Record actual results and update traceability. Finish with the complete applicable suites, required analytical or manual checks, and a separate requirement-by-requirement audit. Report limitations and approved deviations. Never claim an unexecuted test passed.

For authorized parallel tasks, use isolated workspaces and single ownership. Agree on shared interfaces, record dependencies, and provide handoffs with changed files, test evidence, and unresolved decisions. Preserve existing user changes. Do not start experiments or inspect confirmatory results without the required authorization.

## Suggested workflow stages

1. Discover and specify behavior.
2. Propose design and verification plan, then pause for explicit user approval.
3. Implement approved features using RED, GREEN, and refactoring.
4. Integrate, run verification, and audit traceability.
5. Present results for review.

Keep automatic progression past the approval stage disabled. These instructions are a template and do not authorize starting a task.
