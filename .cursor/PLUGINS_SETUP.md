# Cursor plugins for this repository

Official marketplace: https://github.com/cursor/plugins

## Recommended installation

Install these in Cursor at **User** scope so the same tools are available across your repositories:

1. **Cursor Team Kit** (`cursor-team-kit`) — core workflow plugin for CI diagnosis/fixes, iterative CI monitoring, smoke tests, compiler/type checks, and evidence-based verification.
2. **Agent Compatibility** (`agent-compatibility`) — repository startup, validation, and documentation reliability checks.

Install **CLI for Agents** (`cli-for-agent`) only when actively building or refactoring command-line tools.

## Thermos compatibility note

**Do not install Thermos (`thermos`) alongside Cursor Team Kit until its duplicate skill entries are resolved.** The current Team Kit repository still contains `thermo-nuclear-code-quality-review` skill/agent files, and the Thermos README explicitly says to remove the legacy Team Kit copies to avoid duplicate names. Use Team Kit plus the already-requested Claude-BugHunter review for now. Thermos can be added after the duplicate entries are removed or the official Team Kit plugin is updated.

## Install in Cursor

Open **Customize → Plugins / Marketplace**, search for the exact plugin IDs above, choose **Install**, and select **User** scope. The Team Kit plugin also documents the Cursor Agent command `/add-plugin cursor-team-kit`.

## How the repository uses them

The always-on rule in `.cursor/rules/workflow-quality.mdc` and `AGENTS.md` define the CI-quality loop: inspect actual failing logs, fix root causes one at a time, run repo-defined checks, review the final diff, and verify actual GitHub checks after push.

**Important:** Cursor plugins are coding-agent tools, not GitHub Actions jobs. Installing them does not run them inside the cloud workflow. GitHub Actions remains the source of truth for CI status. No tool can guarantee zero future failures; report a fix as verified only when the actual checks pass.

## Official documentation

- Cursor plugin installation: https://cursor.com/docs/plugins
- Marketplace repository: https://github.com/cursor/plugins
- Team Kit: https://github.com/cursor/plugins/tree/main/cursor-team-kit
- Thermos compatibility note: https://github.com/cursor/plugins/tree/main/thermos
