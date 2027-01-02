# X bot posting recovery — 2 January 2027

The owner asked why the X bot is not posting and requested a fix.

## Confirmed causes and current access

- Current main is a fresh FPL calendar/draft repository, rooted at `d3e6897`
  (31 December, "Start fresh for replacement X posts"). It contains only
  calendar refresh and read-only Buffer health workflows. There is no current
  posting implementation. Historical publishing run IDs do not prove a
  publisher still exists on main.
- `config.yaml` enables approval mode. AGENTS.md requires specific-post approval,
  current official calendar, recent actual post-history checks and a conflict
  report before Buffer. No post was approved or queued during this recovery.
- Historical Buffer check `53072735636` failed with HTTP429, window30d. A fresh
  read-only check `53242522081` succeeded on 2 January at03:32 UTC, verified
  @FPLVortexM, and found zero scheduled posts (cap10). Existing saved credentials
  work; do not replace them or repeatedly probe the API.
- Calendar run `53224812931` failed before refresh because its complete test
  discovery imported Pillow-dependent chip rendering without installing Pillow.

## Prepared repair

- Branch: `codex/xbot-posting-recovery`. Calendar workflow now installs Python3.11,
  the existing requirements-posts.txt and DejaVu fonts before its full suite.
  Existing calendar timing, commit behavior, caption/model policies and posting
  approvals are unchanged.
- Added read-only PR/push CI with complete tests, calendar/caption contract lint
  and syntax checks. It receives no Buffer credentials and cannot publish posts.
- All53 tests pass locally. The native macOS run exposed the renderer's Linux
  font path; the local harness resolved that path to the matching actual
  Matplotlib-bundled DejaVu files without changing render code or test assertions.
  Linux CI is the authority for the unmodified production font-path behavior.
  Calendar authority lint, actionlint and diff checks pass. Linux CI run
  53242890290 passed all53 tests using native production font paths, plus the
  contract and syntax checks. Draft PR135 contains this independent repair:
  https://github.com/mukundacity-glitch/Vortexnews-bot-Xpost/pull/135
  It is not merged and does not restore posting; the route decision below is
  still required. Check the final PR head for any later CI result.

## Selected route and implemented publisher

The owner explicitly selected “Schedule approved FPL drafts through Buffer”.
The same recovery PR now includes the exact-packet approval workflow, image
upload, calendar/canonical forecast checks, actual remote queue/history conflict
planning and a durable reservation before any remote write. See
`docs/BUFFER_PUBLISHING.md` for preparation, approval, scheduling and recovery.
The workflow runs only on main for the repository owner's manual dispatch;
Buffer delivers each approved post automatically at its specified time.

Publishing is not enabled inside preview generators and no specific post has
been approved in this task. No synthetic test post was queued. The new client
has a read-only inspection command exercised by the existing health workflow;
offline tests cover uploads, exact scheduling, failed verification and ambiguous
timeouts. Live write scopes are verified on the first real approved schedule.

Forecast freshness is checked at publication time. The current canonical reader
must supply the same GW/run/hash; a post-deadline watchlist is held when the
upstream current edition has moved to another GW. Do not bypass that constraint.
Repository secret inventory is inaccessible to this GitHub integration (HTTP403);
successful read-only runs establish only the capabilities actually exercised.

Final live readiness check 53299149199 passed the new Buffer target/queue/history
queries (zero pending/error, 158 retained sent records, cap ten) and the existing
FPL_DATA_READ_TOKEN's canonical Contents/Actions read access. Linux CI
53299149097 passed all 69 tests. A fresh official calendar refresh/load in an
isolated scratch root validated all 38 gameweeks. No live media/create request
was used as a synthetic test.
