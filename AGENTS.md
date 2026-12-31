# FPL VORTEX Xpost rules

All post planning must call `fpl_calendar` and use `fpl_deadline_utc`.
Never infer deadlines from kickoff times, memory, or web searches.
`kickoff_utc` is context for live match replies only.
Every scheduled or drafted post must use `draft_metadata`, including gw,
fpl_deadline_utc, window, scheduled_utc and scheduled_local. Store queued posts as
records in data/scheduled_posts.json and review data/reschedule_required.json
before scheduling. Do not silently reuse a stale or invalid calendar.
Do not add a second FPL timing implementation. Run unit tests and the contract
lint before changing generators, schedules, or calendar logic.
This repo is the writable scope; all other repos are read-only.
