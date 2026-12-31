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
Group official fixtures by local calendar day relative to the fantasy deadline (D+0, D+1, etc.). Slot 1 is the live watchlist at first kickoff minus 60 minutes (30 minutes if needed to stay after the fantasy deadline). Slot 2 is the day review at last kickoff plus two hours. Skip a date with no matches and skip day review unless at least two fixtures actually completed and the final match completed. Never invent results or a manager's mistake or opinion; mark provisional points when appropriate. Use `label_order`, `label_total` and `use_day_names` from config, with label_total blank displaying xx. Current series order includes day_review=6 and recap=7. Only the same approved light template is used. Captions end in exactly #FPL #FantasyPremierLeague #GW[number], 270–280 characters, no links, no more than two emojis. Check the last 30 actual posts and require explicit approval before Buffer.
