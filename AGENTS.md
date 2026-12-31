# Repository agent instructions

## Google Stitch design workflow

For any task that creates, changes, reviews, or refactors a user-facing UI (web, mobile, dashboard, landing page, component system, or visual design):

1. Check whether the Google Stitch Skills plugins are installed and whether the Stitch MCP server is authenticated and available.
2. When available, use the relevant official Google Stitch skill(s) from `google-labs-code/stitch-skills`: design generation/editing, code-to-design, design-system extraction/management, and the matching React or React Native build skill as appropriate.
3. Use Stitch as a design and UI workflow aid, then inspect the actual source code and run the repository's existing tests/build/lint checks. Do not treat a generated mockup as proof that the implementation works.
4. Check consistency with the repository's existing design system, responsive behaviour, accessibility, and component conventions.
5. If Stitch plugins or MCP credentials are unavailable, say so clearly and continue with a normal code/UI review. Never claim Stitch was run when it was not.

Do not invoke Stitch for backend-only changes, data pipelines, API-only changes, dependency maintenance, or security scans unless the task also affects the user-facing interface. Stitch Skills are design/build tools, not a general-purpose code or security scanner.

Official source: https://github.com/google-labs-code/stitch-skills

## Cursor plugins — code quality and workflow reliability

For every task that changes application code, tests, CI/CD, build/release automation, or GitHub Actions:

1. Use the official Cursor plugins below when they are installed and available. Never claim a plugin ran when it did not.
   - **Cursor Team Kit**: use the relevant `fix-ci`, `loop-on-ci`, `verify-this`, `run-smoke-tests`, and compiler/type-check workflows.
   - **Thermos**: review the proposed diff for security, correctness, regressions, and maintainability before declaring the work complete. Report only evidence-backed findings in the changed scope.
   - **Agent Compatibility**: run a compatibility pass for changes to repository startup, scripts, validation, documentation, CI/workflow reliability, or major architecture. Treat its score as heuristic, not proof.
   - **CLI for Agents**: apply only when creating or refactoring command-line tools.
2. Start by inspecting the actual repository scripts, workflow YAML, current branch/PR checks, and failed job logs. Establish the root cause before editing.
3. Make the smallest safe fix for one root cause at a time. Preserve existing triggers, schedules, secrets, permissions, publishing/deployment contracts, and branch protections unless the task explicitly authorizes changing them.
4. Validate the changed workflow/configuration (use `actionlint` when available), then run the repository's relevant lint, type-check, unit/integration/smoke tests, and build commands. Use only commands that actually exist in this repository.
5. After pushing, inspect the real GitHub check results and failed logs. Use Team Kit's CI-fix/loop skills when available; iterate on each genuine failure and re-check the complete required check set.
6. Before delivery, run Thermos on the final diff and verify the claimed fix with repeatable evidence. Do not disable tests, skip CI, hide errors, add blanket `continue-on-error`, or force a green status with fake success exits.
7. If a plugin, credential, CLI, local runtime, or GitHub check is unavailable, state that limitation and perform the closest valid manual checks. Do not invent test results or promise zero errors; say the workflow is verified only when the actual checks pass.

These Cursor plugins assist the coding agent; they do **not** execute as GitHub Actions jobs by themselves. GitHub Actions remains the source of truth for CI status.

When Claude-BugHunter is installed and available, also use it automatically for code-fix requests as requested: review applicable security risks, investigate confirmed findings, fix appropriate issues, and verify them. Ask before security-sensitive changes. Never claim it ran when unavailable.

Official marketplace: https://github.com/cursor/plugins
