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

## Locked X-caption policy
Every FPL VORTEX X caption must contain 270–280 characters inclusive, counting spaces, line breaks and the hashtags, and exactly three distinct, relevant SEO hashtags. Use natural, useful copy; never pad with meaningless text. Include #FPL and choose two relevant discovery/brand tags for the content (for example #FantasyPremierLeague and #FPLVortex). All drafting, scheduling and publishing code must call `caption_policy.validate_caption()`; reject and revise any nonconforming caption. This is independent of the FPL-calendar timing rule. Keep publishing disabled until the owner authorizes the specific post.
