# FPL VORTEX X publishing calendar

This repository's timing authority is the official Fantasy Premier League API.
All post planning must call `fpl_calendar` and use `fpl_deadline_utc`.
Never infer deadlines from kickoff times, memory, or web searches.
No publishing or posting workflow is enabled by this calendar module.

## Automation status

The current repository contains FPL calendar maintenance and draft previews.
It has no publisher, and `approval_mode: true` requires approval of the specific
post before Buffer scheduling. The Buffer connection workflow only reads the
account and queue; a successful health check does not create a post. Restoring
the former transfer-news bot is a different workflow from publishing these
approved FPL drafts. Select the intended posting route before adding a publisher.

The calendar workflow installs Python, Pillow and DejaVu fonts before running
the complete tests. The read-only **X bot offline contracts** workflow runs the
same tests on pull requests and pushes, with no Buffer token or posting access.

Run `python -m fpl_calendar refresh`, then `python -m fpl_calendar next`.
Validate changes with `python -m unittest discover -s tests -v` and
`python tools/check_calendar_contract.py`.

Read [calendar documentation](docs/FPL_CALENDAR.md) before adding scheduling logic.

## Post previews
See [verified xPts-driven draft generation](docs/POST_DRAFTS.md) for differential and captain poll templates and validation. No publisher is enabled.
