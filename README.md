# FPL VORTEX X publishing calendar

This repository's timing authority is the official Fantasy Premier League API.
All post planning must call `fpl_calendar` and use `fpl_deadline_utc`.
Never infer deadlines from kickoff times, memory, or web searches.
No publishing or posting workflow is enabled by this calendar module.

Run `python -m fpl_calendar refresh`, then `python -m fpl_calendar next`.
Validate changes with `python -m unittest discover -s tests -v` and
`python tools/check_calendar_contract.py`.

Read [calendar documentation](docs/FPL_CALENDAR.md) before adding scheduling logic.

## Post previews
See [verified xPts-driven draft generation](docs/POST_DRAFTS.md) for differential and captain poll templates and validation. No publisher is enabled.
