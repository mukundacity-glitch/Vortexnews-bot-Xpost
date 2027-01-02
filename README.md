# FPL VORTEX X publishing calendar

## Approved automatic X delivery

Use [the Buffer scheduling workflow](docs/BUFFER_PUBLISHING.md) to review an
existing FPL draft, approve its exact caption/graphic/time and schedule automatic
delivery to @FPLVortexM. Draft generators do not publish. The repository owner
approves each exact packet through the manual GitHub Actions workflow.

This repository's timing authority is the official Fantasy Premier League API.
All post planning must call `fpl_calendar` and use `fpl_deadline_utc`.
Never infer deadlines from kickoff times, memory, or web searches.
The calendar module does not publish; the separate approved-post workflow uses
its validated times and the existing scheduling policy.

## Automation status

The repository contains FPL calendar maintenance, draft previews and a separate
owner-approved Buffer publisher. `approval_mode: true` requires approval of the
specific post before scheduling. The Buffer connection workflow checks the
publisher's actual read contract without uploading or creating a post. The old
transfer-news publisher is not part of the selected FPL workflow.

The calendar workflow installs Python, Pillow and DejaVu fonts before running
the complete tests. The read-only **X bot offline contracts** workflow runs the
same tests on pull requests and pushes, with no Buffer token or posting access.

Run `python -m fpl_calendar refresh`, then `python -m fpl_calendar next`.
Validate changes with `python -m unittest discover -s tests -v` and
`python tools/check_calendar_contract.py`.

Read [calendar documentation](docs/FPL_CALENDAR.md) before adding scheduling logic.

## Post previews
See [verified xPts-driven draft generation](docs/POST_DRAFTS.md) for differential
and captain poll templates and validation. These generators produce unapproved
previews; use the separate approval workflow to schedule a reviewed packet.
