# FPL VORTEX Xpost rules

All post planning must call `fpl_calendar` and use `fpl_deadline_utc`.
Never infer deadlines from kickoff times, memory, or web searches.
`kickoff_utc` never replaces the fantasy deadline. Only match-day slots use first/last kickoff as context for their local-date schedule via `matchday_post_windows`.
Pre-deadline posts must use `draft_metadata`; match-day posts use `matchday_post_windows`. Include gw,
fpl_deadline_utc, window, scheduled_utc and scheduled_local. Store queued posts as
records in data/scheduled_posts.json and review data/reschedule_required.json
before scheduling. Do not silently reuse a stale or invalid calendar.
Do not add a second FPL timing implementation. Run unit tests and the contract
lint before changing generators, schedules, or calendar logic.
This repo is the writable scope; all other repos are read-only.

## Locked X-caption policy
Every FPL VORTEX X caption must contain 270–280 characters inclusive, counting spaces, line breaks and the hashtags, and exactly three distinct, relevant SEO hashtags. Use natural, useful copy; never pad with meaningless text. Include #FPL and choose two relevant discovery/brand tags for the content (for example #FantasyPremierLeague and #FPLVortex). All drafting, scheduling and publishing code must call `caption_policy.validate_caption()`; reject and revise any nonconforming caption. This is independent of the FPL-calendar timing rule. Keep publishing disabled until the owner authorizes the specific post.

## Canonical FPL projections
All player recommendations and captain candidates must rank the current verified MY-FPL-DATA xPts edition, using the canonical consumer validator, receipt and checksums. Never duplicate or recalculate the forecast, change MY-FPL-DATA, or silently substitute form or third-party projections. Join the official FPL player ID for current price, ownership, availability, photos and fixtures. Reject stale or mismatched editions. The differential filter is official ownership below 10%. Images stay in repository-local data/images/ cache, and generated previews remain unapproved until the owner explicitly approves.

## Match-day posts (slot 1 and 2)
Group official fixtures by local calendar day relative to the fantasy deadline (D+0, D+1, etc.). Slot 1 is the live watchlist at first kickoff minus 60 minutes (30 minutes if needed to stay after the fantasy deadline). Slot 2 is the day review at last kickoff plus two hours. Skip a date with no matches and skip day review unless at least two fixtures actually completed and the final match completed. Never invent results or a manager's mistake or opinion; mark provisional points when appropriate. Use `label_order`, `label_total` and `use_day_names` from config, with label_total blank displaying xx. Read the full current series order from config, including day_review=6, transfer_decision=7, buy_or_roll=8 and recap=9. Only the same approved light template is used. Captions end in exactly #FPL #FantasyPremierLeague #GW[number], 270–280 characters, no links, no more than two emojis. Check the last 30 actual posts and require explicit approval before Buffer.


## D+N day planning
Use `python fpl_calendar.py day-plan --day-offset N` (optional --gw). For a local date use `python fpl_calendar.py day-plan --date YYYY-MM-DD`: group fixtures by their own API event, calculate D+N from each respective fantasy deadline, and report every group separately. Never use is_current or is_next to decide date ownership. For a relative D+N request, disclose the selected GW and fantasy deadline first; explicit --gw selects the named GW, otherwise the latest elapsed fantasy deadline anchors the request. If that event is finished and its requested day has no fixtures, report the next event with fixtures and its deadline for information only; never automatically draft a post for that event. With no matches on the selected local day, log a skip and render nothing. Do not duplicate existing records for the same season/deadline and date. Slot 3 may follow an actually completed slot 2 only, before the next fantasy deadline; the nominal candidate is one hour after slot 2; the conflict planner enforces spacing and suppresses it when appropriate. On the final match date, plan a recap 24 hours after the final match ends; the calendar gives an estimate of last kickoff plus 26 hours, to verify against official match completion before drafting. Optional Buy or Roll requires supplied inputs and an available nonconflicting window. The selected template must exist; do not create a substitute if it is missing. Use the existing light base unchanged and vary only the render background, preserving images and logos. Fixture changes flag relevant pending Buffer posts; do not claim reconciliation until the specific remote post is verified. Approval remains mandatory.




## Scheduling priorities and conflict report
Before any Buffer operation, run `python schedule_policy.py` against a freshly validated calendar and reconcile actual remote queued and already-published original X posts. Maximum three original posts per America/New_York local day and minimum 90 minutes between posts, including across midnight. Preserve higher priority times: T-3h/T-1h; T-24h/T-48h; watchlist; day review; scorecard; transfer decision; buy or roll. Move lower priority to the next legal time before its expiry; skip and report if impossible. Transfer Decision and Buy or Roll are suppressed by a scheduled poll or differentials on their proposed date or the next local date. Transfer Decision also needs its matching completed day review. A scorecard may move at most 12 hours later and must not be silently dropped: if there is no compliant slot before the next deadline, block scheduling and request resolution. All moved captions and graphics must be regenerated for the actual time, never claim an inaccurate countdown. Actual results/news, existing template, approval, queue cap and duplicate checks still apply. The planner is read-only and every proposal needs a reviewed conflict report and explicit approval before publishing or reconciling Buffer.
