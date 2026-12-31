# Google Stitch Skills integration

This repository is configured to use Google Stitch Skills for relevant UI/design work when the plugins and Stitch MCP server are available.

## One-time Codex installation (on your computer)

Run this once in a terminal where Codex CLI is installed:

```bash
codex plugin marketplace add google-labs-code/stitch-skills --ref main \
  --sparse .agents/plugins \
  --sparse plugins/stitch-design \
  --sparse plugins/stitch-build \
  --sparse plugins/stitch-utilities
```

Then install the three plugins from the Stitch Skills marketplace:
- `stitch-design`
- `stitch-build`
- `stitch-utilities`

Complete Google's Stitch MCP setup and authentication: https://stitch.withgoogle.com/docs/mcp/setup/

Important: repository instructions cannot install a marketplace in a user's local Codex environment or supply Stitch credentials. Until the one-time installation and MCP authentication are complete, agents must report Stitch as unavailable and use their normal review workflow.

The skills are used for UI/design tasks only; they are not general-purpose code scanners and should not run for unrelated backend/data-only changes.

Official repository (Apache-2.0): https://github.com/google-labs-code/stitch-skills
