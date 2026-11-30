# Task 2 — FPLVORTEX Price Watch, Five Picks & Projected Goals

This is a separate, once-daily Task 2 workflow. It does not modify Task 1 or the
existing news bot. It is deliberately **fail-closed** and does not publish to X.

## What is implemented

- Fetches official FPL `bootstrap-static` and `fixtures` data at runtime.
- Resolves the active/next Gameweek dynamically from the live event list.
- Records official player prices and official transfer/ownership fields.
- Compares current prices with the last committed official observation.
- Distinguishes a genuinely missing first-run baseline from corrupt, unreadable
  or unknown-schema history. Corrupt history blocks the run; it is never silently
  replaced with a fresh baseline.
- Validates state schema, player price types and timezone-aware observation
  timestamps before saving. State writes use an atomic temporary-file replace.
- Potential price forecasts require a named provider adapter. A URL alone is
  not treated as a validated probability feed.
- Selects five available player candidates from current official FPL fields,
  with at least 180 season minutes and no more than one candidate per club.
  Candidates are ranked using form, points per game, ep_next and total points.
  This is a data shortlist, not a personalised squad recommendation.
- Tries the Solio fallback endpoint and accepts only a timestamped canonical
  fixture schema: `model_version` or `version`, timezone-aware
  `timestamp` or `updated_at`, and `fixtures[]` rows containing
  `gameweek`, `team`, `opponent`, `projected_goals`, and
  `clean_sheet_probability`.
- Rejects Solio timestamps more than five minutes in the future or older than
  24 hours, invalid probability ranges, and rows outside the current/next
  Gameweek scope when that scope is known.
- Prints exactly four family status lines on every run and saves a JSON report.
- Persists the official price snapshot in `data/task2_state.json` after a
  valid bootstrap and intact prior history.

## Current deliberate limitations

The complete requested graphics and posts are **not implemented yet**. This
repository runtime does not currently contain the user's supplied Five FPL Picks
reference, Projected Goals portrait reference, or the exact original logo/footer
raster assets required for pixel-preserving rendering. The workflow therefore
reports the data status but withholds the relevant graphics rather than creating
substitute artwork.

There is no configured player-level price-projection provider, odds-provider
adapter, trusted press-conference readiness feed, or authenticated publisher.
The workflow does not invent probabilities, odds, xG, clean-sheet probabilities,
press-conference readiness, or publication IDs.

The Solio endpoint is accepted only if its live response matches the explicit
canonical schema and freshness/Gameweek checks above. If its schema differs or
the data is stale, the run reports NO VERIFIED DATA instead of guessing fields.

No Redis lock, shared queue, cross-task deduplication, event trigger, continuous
price watcher, or separate-chat delivery is claimed. The workflow's GitHub
Actions concurrency group serializes Task 2 runs only; it is not a cross-task
lock.

## Schedule

GitHub Actions cron is UTC. The configured `0 0 * * *` run is 7:00 PM ET in
standard time and 8:00 PM ET during daylight time. GitHub Actions scheduled
workflows do not automatically adjust cron for ET daylight saving time.
This is a daily catch-up check, not a five-minute watcher or exact event-time
publisher.

## Run manually

GitHub → Actions → **02 - FPLVORTEX Price Watch & Projections** → Run workflow.

The JSON report is uploaded as a workflow artifact. No public post is sent.
