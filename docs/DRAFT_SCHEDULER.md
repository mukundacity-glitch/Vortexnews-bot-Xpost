# Read-only draft scheduler

This workflow replaces separate automatic press and daily Task 2 schedules. It has no X client or X credentials. Generation is serial and all pre-deadline graphics are prepared as soon as due, without artificially delaying generation by the eventual 20-minute publishing gap.

- Official FPL deadline is authoritative, not a guessed kickoff or fixed ET time.
- Press: one consolidated official team-news edition at the estimated UK conference-completion window, no later than 2.5 hours before the FPL deadline where Actions runs on time. Complete fresh FPL news coverage can trigger earlier. The API cannot verify conference completion.
- Projected goals and Players to Consider: immediately prepare the drafts after press; independent retries if press fails. Future publication offsets are 20 and 40 minutes.
- Availability: one hour after observed official completion, and eligible 24 hours before the next gameweek's first official kickoff. The pre-kickoff draft waits for all kickoff times in the upcoming gameweek to be known. It is prepared on the first scheduler run after it becomes eligible and expires at the official FPL deadline. Simultaneous editions are coalesced.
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
reserving the protected press sequence. The scheduler records this timestamp after validating a
nonempty official team-news artifact. Before the estimated press slot, the draft must cover every
participating club. From that slot onward, the caption shows how many clubs have fresh reports.
Conference completion itself is still unconfirmed. Drafts without a timestamp
remain on hold. A downstream draft that misses its offset cannot reserve a past slot.
Failed drafts remain eligible for retry until their
official cutoff. Expired retries are recorded separately from successful drafts.

Breaking injury and suspension alerts record the official FPL update identity only after X returns a
post ID. The scheduled roundup uses the latest committed receipts to omit matching updates.
Changed official updates and likely-starter picks remain eligible. Older alerts without update
receipts cannot be matched automatically.

Changes to the scheduler on `main` also run its normal execution path with temporary state.
The verification run uploads artifacts and leaves production state untouched. Scheduled runs use
the tracked draft state and keep the same report eligibility times.

Run the Central FPL draft scheduler manually with **full_preview** to render the implemented
reports together. It uses official player and fixture data, the configured market input, and
the most recently finalized gameweek for the personal review. Price preview checks the baseline
without fabricating previous prices. The run publishes only repository build artifacts.
