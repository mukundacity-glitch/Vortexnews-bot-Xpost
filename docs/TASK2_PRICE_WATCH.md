# Task 2 — FPLVORTEX Price Watch, Player Comparison & Projected Goals

This is a separate, once-daily Task 2 workflow. It does not modify Task 1 or the
existing news bot. It is deliberately **fail-closed** and does not publish to X.

## What is implemented

- Fetches official FPL `bootstrap-static` and `fixtures` data at runtime.
- Resolves the active/next Gameweek dynamically.
- Records official player prices and the official transfer/ownership fields.
- Compares current prices with the last committed official observation.
- Keeps first-run baseline and forecast-accuracy claims honest: no prior record
  means no historical comparison or forecast accuracy.
- Potential price forecasts require a named provider adapter. A URL alone is
  not treated as a validated probability feed.
- Selects a same-position, similar-price player comparison candidate pair using
  live official FPL bootstrap fields.
- Tries the Solio fallback endpoint and accepts only a timestamped canonical
  fixture schema: `model_version` or `version`, `timestamp` or `updated_at`,
  and `fixtures[]` rows containing `gameweek`, `team`, `opponent`,
  `projected_goals`, and `clean_sheet_probability`.
- Prints exactly four family status lines on every run and saves a JSON report.
- Persists the official price snapshot in `data/task2_state.json` after a
  successful scheduled run.

## Current deliberate limitations

The full requested graphics/posts are **not implemented yet**. This repository
runtime does not currently contain the user's supplied Five FPL Picks reference,
Projected Goals portrait reference, or the exact original logo/footer raster
assets required for pixel-preserving rendering. The workflow therefore marks
the relevant families BLOCKED rather than creating substitute graphics.

There is no configured odds-provider adapter, trusted press-conference
readiness feed, or authenticated publisher. The price projection feed is not
configured. The workflow does not invent probabilities, odds, xG, clean-sheet
probabilities, press-conference readiness, or publication IDs.

The Solio endpoint is accepted only if its response matches the explicit
canonical schema above. If its live schema differs, the run reports
NO VERIFIED DATA instead of guessing field mappings.

No Redis lock, shared queue, cross-task deduplication, event trigger, continuous
price watcher, or separate-chat delivery is claimed.

## Schedule

GitHub Actions cron is UTC. The configured `0 0 * * *` run is 7:00 PM ET in
standard time and 8:00 PM ET during daylight time. GitHub Actions scheduled
workflows do not automatically adjust cron for ET daylight saving time.
This is a daily catch-up check, not a five-minute watcher or exact event-time
publisher.

## Run manually

GitHub → Actions → **02 - FPLVORTEX Price Watch & Projections** → Run workflow.

The JSON report is uploaded as a workflow artifact. No public post is sent.
