# Project agent instructions

## Execution hold

Do not start agents, coding, tests, experiments, or other task execution until the user explicitly authorizes a task. These instructions configure the process only. For an authorized coding task, follow the approval and verification stages below.

## Coding process

Read the complete [V6 assignment](docs/specifications/implementation_assignment_v6.txt) and [original process instructions](docs/specifications/development_process_requirements.txt). Follow [the development process](docs/development_process.md) and [Zenflow workflow](docs/zenflow_workflow.md). Preserve existing user changes and the existing requirements traceability record. Read the applicable specification and traceability record before proposing changes.

## Coordination

When the user authorizes parallel work, assign each task a single owner and an isolated worktree or agent sandbox. Agree on shared interfaces before dependent implementation. Record dependencies and handoffs in the task plan. Do not alter another task's files without coordination. Do not launch agents or assign work as part of configuring this process.

## Codex coordination

The primary agent coordinates the research, measurement, statistics, experiments, and scientific review roles defined in `.codex/agents/`. Use at most three concurrent subagents for independent work after explicit authorization. Keep planning and scientific decisions with the primary agent. Require approval of the design and test plan before implementation.

Give each agent a bounded assignment, relevant V6 sections, shared decisions, and file ownership. Avoid repeated repository scans and full specification copies in handoffs. Read the complete specification at the planning stage and consult relevant sections during implementation. Request concise evidence, file references, test results, and blockers. Preserve test-first development and requirement-level auditing. Run full suites at integration and targeted tests during development. Keep confirmatory data isolated and experiments separately authorized.

Subagents do not automatically get isolated Git worktrees. Arrange separate worktrees before concurrent edits, or use read-only parallel investigation and serialize edits. Do not create worktrees or launch agents during configuration.

## Context and Token Efficiency

Optimize execution for minimum total token consumption per successfully verified task.

1. Read applicable AGENTS.md instructions before beginning.
2. Retrieve only source files and documentation relevant to the current task.
3. Do not repeatedly inspect files already understood unless they have changed.
4. Preserve established project decisions and constraints.
5. Maintain concise task-state documentation when work spans multiple sessions.
6. Avoid repeating explanations or summarizing information already available in context.
7. Batch independent tool operations when practical.
8. Delegate only genuinely independent tasks.
9. Avoid repeated unsuccessful operations without investigating their cause.
10. Use the least expensive reasoning capability appropriate to the task.
11. Preserve existing conversation history whenever practical rather than rewriting earlier context.
12. Verify all changes against acceptance criteria and relevant tests.

Do not sacrifice correctness, test coverage, or architectural integrity to reduce token consumption.