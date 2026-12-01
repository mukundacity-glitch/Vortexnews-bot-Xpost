# FPL VORTEX — approved content lanes (draft)
 
The approved content scope is:
1. Price Rise / Price Change
2. Press Conference
3. Projected Goals & Clean Sheet Odds (Live Market Odds only with verified market data)
4. Daily Players to Consider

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

## Press Conference Update (draft)

The central dry-run command re-fetches official FPL events and fixtures on every
run, groups current/next unfinished events by Eastern matchday, and applies
`POST_OFFSET_HOURS` (default 1.5) to the first deadline or later first kickoff.
See `config/press_schedule.json`. The saved schedule includes discrepancy flags,
cutoffs, daytime adjustments and per-club readiness. FPL Tilt public pre-match
reports are used only for reported completion; public Fantasy Football Scout RSS discovery attaches explicit scheduled starts
for uniquely matched same-day managers (UK time converted to UTC). Actual start
and independently verified injury summaries are not supplied by these adapters. Unknowns stay
awaiting confirmation. No fixed gameweek or fixture is used by runtime code.

Run `python -m tools.three_post_dryrun`. It writes the shared snapshot and
provisional schedule under `queue/dryrun/`. Historical review JSON is not used
as runtime data. CI renders the existing press template with labelled fixtures.
A durable cross-run ledger, verified news/crest
pipeline and final data-driven graphic remain prerequisites for live publishing.
No live publishing enabled; the other two post adapters are unchanged.

The dry-run renderer reuses the original master graphic, fonts and artwork. It requires official club crests and recent official FPL availability flags for a reported completed conference; absent facts or crests block the preview. The quotes panel explicitly awaits independently verified quotes. The public-data CI job is credential-free and uploads either previews or a skip report.

## Projected Goals & Clean Sheet Odds (draft)

The central dry-run retrieves Sideline Quant market-derived estimates (CC BY 4.0, credit and link required) and compares matched Solio ranked rows for validation only. Solio redistribution is not enabled. Optional free raw bookmaker access requires `VORTEX_ENABLE_FREE_ODDS=true` and `ODDS_API_KEY`; no key is used by CI. Free plan quota and terms must be confirmed before opt-in. Fresh 1X2 and 2.5-goal totals are normalized per bookmaker to remove overround, then an independent Poisson model fits total goals and home-win probability; inconsistent draws are rejected. These are derived estimates rather than quoted clean-sheet bets. Raw market rows get Live Market Odds; validated market-based feed rows get Market-Based Projections. Movement is comparison of successive same-source snapshots, not raw odds movement for model feeds.

The separate injury sensitivity uses season minutes relative to the highest team minutes: consider GK/DEF with weight >= 0.5, risk = 1 for unavailable or 1 - official chance/100 when provided, then penalty = min(0.35, 0.12 * sum(weight*risk)). Adjusted CS = base CS * exp(-penalty). Adjusted values are diagnostic only, not substituted for raw-market probabilities. Do not double count injuries in a model feed. Formula is heuristic, not calibrated. No unverified manager facts are inferred.

Post A: confirmed first press receipt + max(20 minutes, global gap); before deadline minus 10-minute safety buffer. Dry-run may propose a slot from a planned press time but cannot treat it as delivery. Post B: four hours after the last observed false-to-true fixture finished transition; shift to preferred 09:00 Eastern when outside daytime, before next first press slot minus global gap, else skip. Previously finished fixtures without a transition record are not backdated. Price observation proposals derive from consecutive official price snapshots; the existing price renderer remains pending. Both A/B keys include season and target gameweek. One existing central planner and file lock are used; local state only survives on persistent storage, not independent GitHub Actions runners. No live publication or durable distributed ledger is authorized. The fixture review JSON is not runtime data. All new stored scheduling fields use offset-aware Eastern time, while inherited UTC source fields remain available for audit.

The new renderer uses existing 4K artwork, club crest resolver and fonts; displays paired rows per fixture and paginates after ten. The owner subsequently supplied the fixture-card reference. The renderer now uses two columns of paired-team fixture cards, goals, CS, actual ET kickoff, three independent-Poisson scorelines and comparable snapshot deltas. Missing movement displays a dash; no fixed 24-hour claim is made. It is a visual adaptation of the reference, retaining existing master artwork. Run `python -m tools.three_post_dryrun`; output PNGs and schedule under queue/dryrun. No paid AI or animation dependency. Final graphic review and production state persistence are still required.

Event completion is recorded on an observed all-finished transition for an unchanged fixture set, even when earlier games had already finished at the initial observation. A changed fixture set invalidates that completion timestamp. Missing transition history blocks B rather than guessing. A significant matched Solio disagreement (over 0.5 goals or 15 percentage points in CS) blocks the projection lane.

## Daily Players to Consider (dry-run)

Fourth approved content lane, stacked on the three prior draft PRs. Uses the same official bootstrap and fixtures snapshot, existing file lock, state and central planner. Priority: Press Conference > Projected Goals > Players to Consider > Price Change; minimum 20-minute gap. One daily ET key. Config `config/players_to_consider.json`: 09:00 preferred target, earlier of that and next deadline minus `weekly_POST_TIME` (9 hours); clamp to configured daytime opening and log if earlier, skip when no slot before noon/deadline. No static dates. Prior-day official event-counter differences provide observed transfer counts; first run or event reset uses explicitly labelled GW totals for preview only, not a daily candidate. Cross-run production state still requires durable storage.

Scoring: weighted sum of clipped normalized metrics: ep_next/10 (35%), (5-mean FDR)/4 (20%), form/10 (15%), xGI per 90/1.2 (12%), season minutes/team max minutes (10%), ep_next/price/1.5 (5%), 1-ownership/100 (3%). Search top 25 positive transfer-in/out candidates per position, exclude unavailable targets (status a and >=75% chance if reported), require score edge >=0.04 and better xPts or FDR or unavailable comparison. Prefer one pair per position, backfill distinct supported pairs; skip if fewer than four pairs. Look ahead up to five fixtures across five gameweeks; blanks/doubles explicitly shown, no invented future xPts. FPL ep_next is a next-GW estimate, not guaranteed points. Prices, team IDs and eligibility checked against same snapshot. Fixture cards reuse master art and official image cache; missing photos/crests use labelled placeholders. 4 target cards on left, 4 comparison cards on right, two by two within each half. Output `queue/dryrun/04_players_to_consider.png` and caption. Dry-run only, no publication or production cron changes. Review image before enabling live posting. Existing live delivery and durable ledger remain incomplete, including price renderer.

Comparison relevance: the sold player must have at least 25% of the team's maximum season minutes, or be unavailable with at least 5% ownership. Price gaps are capped by position (configurable), and combined transfer rank is preferred before score edge; this prevents easy comparisons against unused, cheap reserves. If four supported pairs cannot be found, skip instead of weakening the standards.

## Weekly Experts Transfer Consensus (draft)

Fifth approved lane, one per season/gameweek before the first press slot (40-minute target, 20-minute minimum). If that slot is missed or collides with an existing higher-priority post, skip. No independent workflow or publishing path. The light 4K renderer uses official FPL identity, price and net transfer counts, existing logo, cached photos and club badges, and date-only heading metadata. Expert numbers must come from a complete licensed feed, not FPL transfers, model scores or incomplete public excerpts. CrowdFPL public page is the identified matching source; no documented complete permitted automated endpoint verified. FPL Core and Premier League Scout are manual reference checks; FPL Team terms prohibit automated extraction without permission. Config expert_consensus.json defaults disabled. Once permission is recorded, configure approved_feed_url (HTTPS JSON) with gameweek, deadline_time, updated_at, expert_count, complete=true, rows of player_id/team_id/position/buy/sell/hold/avoid counts. Do not treat omitted counts as zero. Attribution in caption when required. Public date only on image. Fixture tests use invented data explicitly marked test-only. No merge/live delivery; existing production blockers unchanged.

## Post-gameweek xGI review (draft)

Sixth lane. Season-to-date top 20 by official FPL expected_goal_involvements, actual GI = goals_scored + assists (FPL assists), gap = GI − xGI. Bootstrap totals must be read before any later match starts; no historical reconstruction from mixed totals. Native 4K scatter with real cached official photos, labelled placeholders if missing, exact anchors and leader lines, numbered player key, green above equality/red below. Headshot diameter grows with absolute gap (capped for legibility). Gap is descriptive, not a forecast. Config xgi_review.json: observed all-finished transition + 5 hours, shift to 09:00 ET if at night, shared planner gap and receipts, cutoff at next deadline. Previously completed GW may be previewed without inventing finish time. Missing expert feed is a pending status retried on each manual dry run; no fabricated counts or bypass of permission. No production scheduler or publication enabled. Existing local-state limitations remain.
