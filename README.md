# FPL VORTEX — three-post cleanup (draft)
 
The approved content scope is exactly:
1. Price Rise / Price Change
2. Press Conference
3. Projected Goals & Clean Sheet Odds (Live Market Odds only with verified market data)

The sole workflow on this branch for content generation is manual-only and dry-run.
It runs `python -m tools.three_post_dryrun`, which does not access X credentials or
publish. Tests and security scans are separate. Existing historical records and
owner artwork are preserved. The main branch is unaffected until a separately
approved merge.

The recovery tag `backup/pre-three-post-cleanup-20261201` points to the original
main commit. Tactical and mini-league publishers, their dedicated renderers and
tests, and Five Picks logic have been removed. Shared legacy verification modules
and their historical regression tests remain where still imported; no standalone
legacy news or press command is enabled. Full dependency refactoring, production
durable state, verified source integration and final previews remain incomplete.

See [cleanup status](docs/THREE_POST_CLEANUP.md) and [price and projections](docs/TASK2_PRICE_WATCH.md).
