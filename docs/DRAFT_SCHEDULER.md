# Read-only draft scheduler

This workflow replaces separate automatic press and daily Task 2 schedules. It has no X client or X credentials. Generation is serial and all pre-deadline graphics are prepared as soon as due, without artificially delaying generation by the eventual 20-minute publishing gap.

- Official FPL deadline is authoritative, not a guessed kickoff or fixed ET time.
- Press: one consolidated official team-news edition at the estimated UK conference-completion window, no later than 2.5 hours before the FPL deadline where Actions runs on time. Complete fresh FPL news coverage can trigger earlier. The API cannot verify conference completion.
- Projected goals and Players to Consider: immediately prepare the drafts after press; independent retries if press fails. Future publication offsets are 20 and 40 minutes.
- Availability: one hour after observed official completion, and 28 hours before next FPL deadline, coalescing simultaneous editions.
- Projected goals after gameweek: four hours after observed official completion.
- Confirmed Price Changes: daily at 7:30 PM Eastern. The first verified run records a baseline. Later runs draft only confirmed differences in official prices.
- My Gameweek Review: when all assigned fixtures are finished and FPL verifies the official results. The review compares the configured entry’s finalized picks and ranks across official FPL endpoints.
- Wildcard Fixture Intelligence: 36 hours after observed official fixture completion, before the next deadline. The static WC-FH roadmap uses official FPL estimates for the next round and fixture-adjusted estimates for the rest of the six-week horizon.
- Player Radar: 11:30 AM Eastern, Saturday through Thursday, with verified five-gameweek data and a rolling six-day player exclusion.
- Six Differentials: Wednesday at 2:45 PM Eastern, with the official deadline and existing reservations taking priority.
- Official match archive, price observations and successful draft receipts persist in Git. Historical X ledger is not changed.
- Same GitHub concurrency group as the existing availability monitor prevents overlapping scheduled runners. GitHub scheduling is best effort: delayed or unavailable runners can still miss a deadline, and unavailable source data blocks only the affected report. No X posting is attempted.
- Expert Consensus requires an authorized actual expert dataset, which official FPL does not contain. No invented expert votes. This is a remaining data blocker.
- Solio is fallback only for missing market inputs; fallback graphic publication remains blocked until reuse permission and complete fixture-level fields are verified.

The old Task 2 workflow and press preview remain manual diagnostics, not scheduled competing generation routes.


Scheduled receipts reserve up to seven draft release slots per Eastern date. Reservations must be
at least 20 minutes apart across midnight and daylight-saving changes. Identical availability
and projected-goal facts share a release slot even when they are rendered on different runs.
Conflicts are recorded on the draft receipt. A confirmed press-report timestamp is required before
reserving the protected press sequence. Failed drafts remain eligible for retry until their
official cutoff. Expired retries are recorded separately from successful drafts.

Each run also writes a provisional Eastern-day lineup in `daily-lineup.json`.
The lineup fills available time slots with text drafts from official FPL data,
targeting seven total entries. Existing verified draft reservations keep their
times. Flexible text drafts yield to those reservations and are recalculated on
each run. If Price Changes has no draft, the 7:30 PM position can use an
editorial alternative. The lineup may be short if official evidence is missing.
`draft_key` entries refer to existing generated graphics and captions.
This lineup makes no release commitments and does not publish to X.

Run the Central FPL draft scheduler manually with **full_preview** to render the implemented
reports together. It uses official player and fixture data, the configured market input, and
the most recently finalized gameweek for the personal review. Price preview checks the baseline
without fabricating previous prices. The run publishes only repository build artifacts.
