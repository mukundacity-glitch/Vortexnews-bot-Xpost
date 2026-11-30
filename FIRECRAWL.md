# Firecrawl MCP

This repository is configured to use Firecrawl through the hosted, keyless MCP endpoint.

## Available tools

- Search the web and return results.
- Scrape a public page into clean content.
- Parse supported documents and PDFs.

The keyless endpoint requires no API key and is rate-limited. It does not include every Firecrawl feature (for example, full crawl/map workflows).

## Enable it in Codex

1. Open this repository in Codex and trust the project when prompted.
2. Restart Codex if the server does not appear automatically.
3. Run `/mcp` and confirm that `firecrawl` is connected.

The project MCP settings are in `.codex/config.toml`. No secret or API key is stored in this repository.

## Full account access

To use an authenticated Firecrawl account instead, change the endpoint to `https://mcp.firecrawl.dev/v2/mcp-oauth`, then authenticate locally with `codex mcp login firecrawl`. Do not commit API keys or OAuth credentials.

## Important

This is a hosted Firecrawl MCP connection, not the full self-hosted Firecrawl Docker stack. For local-only scraping or a self-hosted deployment, install and operate Firecrawl on a machine or server that is available to your development environment.
