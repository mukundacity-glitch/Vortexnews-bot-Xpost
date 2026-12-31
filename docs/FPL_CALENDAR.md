# FPL calendar

## Run
Python 3.11+ with IANA time zone data; no API keys or third-party dependencies.
```sh
python -m fpl_calendar refresh
python -m fpl_calendar next
python -m fpl_calendar windows --gw <gameweek>
python -m unittest discover -s tests -v
python tools/check_calendar_contract.py
```
Set the `timezone` key in config.yaml (default America/New_York) and refresh.
Never offset the clock manually. All time arithmetic is in UTC, then converted
with zoneinfo to local time, including across DST.

## Authority
Official bootstrap-static events supply every gameweek ID and official deadline;
fixtures supply secondary kickoff timestamps and match teams. No fixed season
or gameweek count. Every refresh fetches both endpoints and validates the pair
before replacing the calendar. Main output: data/fpl_calendar.json:
- `fetched_at_utc`, `timezone`, `sources`, `warnings`: freshness and provenance.
- `gameweeks[]`: `gw`, `name`, `fpl_deadline_utc`, offset-aware
  `fpl_deadline_local`, official boolean flags `is_current`, `is_next`, `finished`.
- `matches[]`: `kickoff_utc`, `kickoff_local`, home and away names.
  Null kickoff = not confirmed; it never defines a deadline or live window.
- `next_deadline()` returns the next unfinished future deadline's full row
  (or None), not the currently playing gameweek; `hours_until_deadline()`
  computes the UTC difference. No future deadline is a valid off-season state.

## Posting windows and queue contract
`posting_windows(gw)` defines T-48h (opinion/differentials), T-24h (captain
poll), T-3h (final team/captain), T-1h (last-minute news) and T+0–24h
(post-deadline recap). Use `draft_metadata(gw, window)` to validate and stamp
every planned post. No expired slots or finished-gameweek drafts are accepted.
For a recap you may choose a time in its 24-hour window. Match kickoff is NOT
accepted as a post scheduling input. `match_day_windows` provides only live reply
context. There is no publisher in this repository yet.

Future schedulers must persist their scheduled items in data/scheduled_posts.json
(an array with unique id, status, gw, fpl_deadline_utc, window and scheduled_local,
plus scheduled_utc) so refresh can detect affected posts. Do not send anything
flagged in data/reschedule_required.json until re-planned and acknowledged.
Each changed official deadline is appended to data/changes.log (JSON lines);
season rollover flags all outstanding posts. The flags are retained until reviewed.

## Refresh and safety
The refresh-only GitHub workflow checks hourly and fetches every six hours
normally, hourly inside 72 hours of the next deadline, and daily when all
gameweeks finish. Manual dispatch forces a refresh. GitHub cron can be delayed;
a stale calendar fails closed instead of being used to plan posts. The official
API's new GW1/unfinished season is detected without edits or hardcoded year.

Raw endpoint JSON is cached atomically at data/raw/ during local runs; these
large, high-churn files are intentionally gitignored, and hosted-runner raw
scratch cache expires with its job. The workflow persists the compact normalized
calendar and change/flag records via commits, without Actions artifacts or cache
storage. It generates no social posts, uses no publishing secrets, and does not
touch other repositories. Private GitHub Actions runners count toward your
account's existing free minutes allowance.

Missing deadlines, nonmonotonic deadlines, first-kickoff violations, invalid
teams, duplicate IDs and malformed payloads raise errors and preserve the prior
calendar. Postponed or unassigned fixtures and overlapping fixture periods warn
rather than invent data. No hardcoded dates/times in production source; test
fixtures and generated data are the only exceptions.
