# X publisher production rollout

The ten-minute scheduled bot is the sole automatic X publishing worker. It serializes confirmed transfer/loan/contract, price-watch, deadline team-news, availability, FDR, XG and match-event/roundup lanes. The XG generation workflow is nonpublishing and the central draft scheduler remains draft-only. Telegram mirroring is manual only. All other repositories are read-only.

The approved Buffer canary is promoted only with its matching X permalink in the retained ledger. Off, pause, dry-run, auto-post-disabled and explicit verification recovery controls remain intact. Shared publication receipts, six posts/day, 35 per rolling week, 45-minute minimum gap and the 07:00–20:00 Eastern window apply. Routine content waits on matchdays; deadline-critical news and Manchester United match coverage follow their dedicated rules. A full gameweek summary includes the league's completed fixtures. No stale replay.

On an ordinary scheduled run, the superseded individual-news runner and its V2 database restoration are skipped. They remain available for unresolved legacy Buffer receipts, explicit recovery and manual diagnostics. Do not delete historical receipts or regression fixtures. The direct publishers each maintain their own durable state and use the shared account ledger. No historical database reset is authorized.

GitHub schedules are best-effort. A passing regression suite does not prove an actual live send. External outages, quotas, superseded states, uncertain receipts and delayed execution can prevent publication. Inspect Actions and actual X permalinks before declaring end-to-end production verified.
