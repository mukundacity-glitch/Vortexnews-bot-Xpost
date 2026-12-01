# Three-post cleanup — draft, not ready for merge

Approved scope: Price Rise / Price Change; Press Conference; Projected Goals and
Clean Sheet Odds (Live Market Odds only with a validated market feed).

Backup branch: backup/pre-three-post-cleanup-20261201. A tag has NOT been
created because the connected GitHub API does not offer tag creation.
No legacy files are deleted in this phase. The existing Task 2 source and tests
are carried over from PR #59 without rebuilding them. Its independent workflow
is not imported. Five Picks remains in the dormant original Task 2 script and
must be removed with its tests after the backup tag is created.

This branch replaces the legacy automatic workflow with manual-only dry-run
data reporting, with no X credentials, no publishing route, and no state push.
The scheduler module handles candidate collisions, eligibility windows, actual
receipt gaps and duplicate/unresolved keys. The dry-run runner intentionally
does not submit incomplete candidates. Its local state/lock is not a distributed
production lock. It does not write price observation history or publication
history. Existing independent CLI publishers still exist and must not be run.

Outstanding before merge:
- Create actual backup tag; remove legacy code after dependency checks.
- Durable cross-run storage and transactional reservation/reconciliation.
- Reconnect validated press readiness and market odds providers.
- Connect retained approved templates/portrait; generate and inspect three PNGs.
- Wire valid candidates into the central scheduler and implement event polling.
- Verify tests and lint; baseline evidence is prior main CI, not a fresh local run.
- Separately approve any live publishing. Do not merge this draft as production-ready.

## Follow-up
The initial CI suite returned 504 passed, 4 failed. The four failures asserted obsolete workflow behavior (automatic legacy polling and direct main pushes); assertions are replaced by dry-run safety checks, while other historical regression tests remain. CI now runs targeted lint and generates a clearly marked offline press-template fixture preview using existing artwork. This is not a verified news graphic. Other final graphics remain blocked by missing approved renderers and source data. The dry-run fetcher uses bounded retries.

## Backup tag follow-up
A narrowly scoped CI job requests the exact authorized backup tag from the verified backup branch. It cannot rewrite an existing tag, and it does not update main. Actual success must be verified before deleting files.

## Confirmed backup and cleanup
The actual backup tag was verified at the original main SHA before deletion. Removed tactical and mini-league modules, exclusive configuration and tests, and Five Picks logic. Legacy direct CLI entry points are disabled. Shared transfer/availability verification and rendering functions remain where required by shared imports and historical regression tests; further dependency refactoring is pending. No historical data or artwork deleted. The one-time tag job has been removed from CI.
