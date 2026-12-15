# X publisher production rollout

The confirmed one-post Buffer canary has completed. A legacy `BUFFER_X_MODE=canary`
is promoted to live only when the tracked ledger contains its matching X permalink.
`BUFFER_X_MODE=off`, `ENABLE_AUTOPOST=false`, `BOT_PAUSED=true`, and `DRY_RUN=true`
remain explicit operator controls. Unconfirmed canaries remain manual-only.
Code pushes run the separate Python test workflow, not the publisher; PR checks have an isolated concurrency group. Scheduled and manual production runs use the newest main.

The existing twenty-minute bot tick is the sole automatic X publishing worker.
It checks due FDR editions first, then collects news; a validated FDR edition may
reserve the next 30-minute shared posting gap. A failed FDR source does not block
news collection or new sends unless an unresolved receipt or confirmed posting gap
exists. No expired news or expired board editions are replayed as fresh.
FDR's own workflow remains a manual nonpublishing preview. Telegram's X mirror
remains manual-only and uses the same worker concurrency group. The Telegram
and Discord source repositories are unchanged. Draft-only generation has its
own concurrency group and cannot displace a scheduled X publishing run.

GitHub Actions schedules are best-effort. Reconstructed FDR obligations and
fresh official state re-polling recover eligible work; external outages,
superseded states, platform quotas and uncertain submissions cannot be guaranteed
delivery. The source artifact token must still be verified by an actual Actions run.
