# Development process

## 1. Discover behavior

Examine project objectives, existing documentation, and relevant behavior. Use BDD to explore concrete examples from user, developer, and tester perspectives. Identify domain rules, boundaries, exceptions, and ambiguities. Raise material decisions for approval.

## 2. Specify acceptance

Prepare a PRD with stable requirement and acceptance-criterion identifiers. Describe observable outcomes, examples and Given-When-Then scenarios where useful. Assign each requirement an appropriate verification method. Create or update `docs/requirements_traceability.md` before implementation, preserving existing entries and recording sources, criteria, tests, components, evidence, status, unresolved decisions, and approved deviations.

## 3. Design and obtain approval

Translate the PRD into a technical specification covering responsibilities, interfaces, dependencies, configuration, algorithms, data validation, errors, numerical policies where relevant, and test designs. Prefer the simplest adequate architecture. Present the requirements inventory, acceptance criteria, design, project structure, verification strategy, implementation sequence, and unresolved decisions to the user. Wait for explicit approval of the design and test plan before implementation. Submit material scope or requirement changes for approval.

## 4. Implement after approval

For each independently implementable feature, write executable acceptance tests through the appropriate public interface. Run them and confirm RED for the intended reason. Write component tests before production code, implement the minimum necessary behavior, and confirm GREEN. Refactor without changing observable behavior, rerun relevant tests, and update traceability evidence. No test-first, no production code.

Use the established Python test framework, preferably pytest. Use Gherkin where it clarifies behavior and add a dedicated framework only when useful. A scenario or unexecuted test is not verification evidence.

## 5. Verify and audit

Run applicable suites and required manual or analytical checks. Use property tests, specialized tests, independent reasoning, inspection, or human evaluation as appropriate to the claim. Audit the original approved specification requirement by requirement separately from the test-suite result. Update traceability with actual evidence and final status. Report identified, implemented, and verified requirements, test results, unresolved items, approved deviations, and limitations.

## Research and parallel work

Preserve approved scientific conventions and distinguish synthetic fixtures from historical evidence. Keep confirmatory data isolated from model selection and follow the approved research protocol. For parallel work, record ownership, dependencies, shared interfaces, and acceptance evidence. Integrate and verify changes together. Scientific conclusions require the appropriate evidence and review.
