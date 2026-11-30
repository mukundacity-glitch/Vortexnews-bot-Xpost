# Cursor plugins for this repository

This repository is prepared to use the official Cursor plugin marketplace:

https://github.com/cursor/plugins

## Recommended installation (User scope)

Install these plugins once in Cursor at **User** scope so they are available across all repositories:

1. **Cursor Team Kit** (`cursor-team-kit`) — CI diagnosis and repair, iterative CI monitoring, smoke tests, compiler/type checks, and evidence-based verification.
2. **Thermos** (`thermos`) — deep security/correctness and maintainability review of code changes.
3. **Agent Compatibility** (`agent-compatibility`) — checks repository startup, validation, and documentation reliability.

Install **CLI for Agents** (`cli-for-agent`) when you are actively building or refactoring command-line tools. Do not install unrelated integrations just because they are listed in the marketplace; many require separate accounts, credentials, or scopes.

## Install in Cursor

Open **Customize → Plugins / Marketplace**, search for each plugin by its exact ID above, choose **Install**, and select **User** scope. The Cursor plugin marketplace also documents the `/add-plugin <plugin-id>` flow inside Cursor Agent.

Useful plugin commands:
- `/add-plugin cursor-team-kit`
- `/add-plugin thermos`
- `/add-plugin agent-compatibility`
- `/add-plugin cli-for-agent` (only for CLI-focused work)

## How the repository uses them

The always-on rule in `.cursor/rules/workflow-quality.mdc` and this repository's `AGENTS.md` define when the plugins should be used. For code/workflow changes, the agent should inspect real CI failures, fix root causes one at a time, run the repository's real checks, review the final diff, and verify the actual GitHub check results.

**Important:** Cursor plugins are agent-side tools. Installing them does not add jobs to GitHub Actions or run them in the cloud workflow itself. GitHub Actions remains the source of truth for whether a workflow passed. No tool can guarantee that future workflows will never fail; the process is designed to detect, fix, and verify failures rather than hide them.

## Official documentation

- Marketplace repository: https://github.com/cursor/plugins
- Cursor plugin installation and scope: https://cursor.com/docs/plugins
