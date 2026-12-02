# Task 2 — FPLVORTEX Price Watch, Five Picks & Projected Goals

The central scheduler owns the daily **Confirmed Price Changes** draft. The
manual Task 2 workflow reports diagnostics with a separate observation history.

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
- Prints three diagnostic status lines on every run and saves a JSON report.
- Persists the manual diagnostic observation in `data/task2_state.json` after a
  valid bootstrap and intact prior history.

## Current deliberate limitations

The Solio endpoint is accepted only if its live response matches the explicit
canonical schema and freshness/Gameweek checks above. If its schema differs or
the data is stale, the run reports NO VERIFIED DATA instead of guessing fields.

## Schedule

The central scheduler targets **7:30 PM Eastern**, with a 20-minute window
for delayed Actions starts. The Eastern calendar date determines the draft
receipt and the applicable EST or EDT offset. The first valid observation
establishes a baseline. Updates with identical official prices refresh the
baseline without producing a draft. Drafts include the former price, current
price and confirmed change, with up to ten players per direction.

## Run manually

GitHub → Actions → **02 - FPLVORTEX Manual Price Diagnostics** → Run workflow.

The JSON report is uploaded as a workflow artifact. No public post is sent.
