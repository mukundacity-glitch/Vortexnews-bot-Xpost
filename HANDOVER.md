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

## Required posting decision

An asynchronous clarification is pending: add posting for approved FPL drafts,
keeping approval mode, or restore the old automatic transfer-news bot. The
repository reset and its specific-post approval rules make that choice material.
Finish independent calendar/CI repairs while waiting; do not restore an old
publisher, disable approval, fabricate a post or publish a test to guess intent.
The prior automatic-plugin upgrade in the other workspace was interrupted and
was not published by this task.
