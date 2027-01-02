# Schedule an approved FPL draft to X

The publisher uploads the exact approved PNG to Buffer and schedules it for the
approved calendar time. Buffer automatically publishes it to **@FPLVortexM**.
It never uses “post now” or Buffer's next-free-slot mode. Draft generators remain
preview-only. There is no cron job that approves or invents content.

## Prepare and review

1. Generate the normal JSON/PNG preview using the existing verified data path.
   Review the graphic, caption, UTC/local time and source receipt. Supply real
   manager opinions/results; never use example inputs as approval.
2. Prepare a separate, unapproved public-content packet:

   ```sh
   python buffer_publish.py prepare --id gwN-captain \
     --draft out/YOUR_PREVIEW.json --image out/YOUR_PREVIEW.png
   ```

   This writes `data/drafts/gwN-captain/post.json` and `graphic.png`, prints the
   payload SHA256, and strips unrelated private input fields. It does **not**
   approve, commit, upload or schedule anything. A changed caption, time,
   metadata or image invalidates the approval digest. Use a new ID to revise.
3. Review what will become public, then commit only that packet directory to
   `main` using the normal repository review process. Do not commit raw private
   MY-FPL-DATA editions, tokens, manager entry IDs or unreviewed inputs. The
   repository is public; preparation is not permission to publish private data.
4. In GitHub Actions, open **Schedule approved FPL draft to X**, choose **review**,
   and enter the packet path. This performs read-only preflight and retains the
   conflict report as an Actions artifact. Review the entire conflict proposal,
   including other protected slots. A blocked report can be available as
   `buffer-conflicts.json`; failures before conflict planning have no proposal.
5. Check actual X history and scheduled originals, including anything posted
   outside Buffer. The automated history check covers Buffer's retained posts,
   not an independent X timeline. **Only proceed when all recent and scheduled
   original X posts are represented in Buffer.** Otherwise reconcile/import
   that history first; do not tick the confirmation to bypass missing coverage.
6. Once the owner approves this exact post and reviewed conflict report, the
   repository owner dispatches **schedule**, supplies the printed SHA256, and
   confirms complete history coverage. The workflow restricts execution to
   `main` and the repository owner's GitHub actor. Approval applies to one
   packet and attempt. It is never inferred from a passing review or a merge.

GitHub Actions dispatch is manual approval of a specific post; **delivery at the
approved time is automatic in Buffer**. Once queued, GitHub runners need not run
at that exact minute. Check Buffer/X after delivery; “scheduled” is not “sent”.

## Existing credentials and gates

The workflow reads secrets only from GitHub Actions:

- `BUFFER_X_API_KEY`: existing Buffer key. Reads need organization/channel/post
  access; publication needs `posts:write` and the media upload's `assets:write`
  scope. A successful read-only health check does not prove write scopes. Do
  not rotate a working key unless an actual permission failure requires it.
- `FPL_DATA_READ_TOKEN`: read-only **MY-FPL-DATA Contents and Actions** access.
  The workflow checks out only the canonical consumer at reviewed commit
  `e68988a763c2a0c7ee0e56494fc4aaf0b130082e`, without persisting credentials.
  The consumer fetches the latest successful main edition and verifies its
  provenance/checksums; no upstream repository or model is changed.
- `FPL_ENTRY_ID`: needed for a day review to recheck real official manager
  returns. Do not include it in the public packet. Errors omit the entry URL.

Every attempt refreshes the official calendar through `fpl_calendar`, rejects
unresolved reschedule flags, runs the existing caption validator, checks the
unchanged approved light base, and reruns `schedule_policy` against the actual
remote queue/history. Maximum three originals per New York local day, minimum
90-minute spacing (also across midnight), channel capacity at most ten, and
last-30 similarity checks remain enforced. No automatic retiming: regenerate
and approve the actual time if a conflict changes it.

Supported packet windows correspond to existing verified renderers:
T-48h differentials, T-24h captain polls, live watchlist, day review and chip
strategy. Missing renderer/template types are rejected. Day reviews recheck
official completion and manager data; chips require the canonical decision
export and prior gameweek completion. Owner-reported already-published chips
are held for reconciliation.

Forecast posts must match the current verified edition's GW/run/hash; captain
and differential player rows are rechecked against existing canonical rankings
and current official price/ownership/availability. Freshness must hold **at the
scheduled publication time**, not just during review. Regenerate near the slot
instead of queuing an edition past its canonical freshness window. Post-deadline
watchlists are held if the current reader supplies a different GW or no fresh
matching edition; this publisher does not relax that upstream contract or
silently replace the forecast. Results or source changes require a new review.

## Recovery without duplicate posts

The workflow first commits a `submitting` reservation to
`data/scheduled_posts.json` and successfully pushes it before any Buffer write.
It then refreshes/revalidates, uploads the PNG, creates the exact scheduled post,
and reads the actual queue to verify ID, channel, caption, time and asset.
Only then does it record `scheduled` and the remote verification time.

An HTTP429, ambiguous timeout, interrupted runner, changed source, permission
failure, failed verification or failed outcome push is not retried automatically.
The original reservation remains a duplicate guard, with `uncertain` when a
remote write may have happened. Re-running a workflow cannot silently resubmit.
Another unresolved attempt also blocks new scheduling.

To recover, inspect the retained outcome artifact, committed reservation, and
actual Buffer queue/sent/error records. Verify the specific remote post and
image; if present, record its real ID/status and verification evidence. If a
post was published, preserve it as a verified published record and do not clear
its duplicate history. If no remote post exists, explicitly record that verified
fact before replacing/removing the failed reservation and approving a new
attempt. Do not clear reservations merely because the run failed. Respect the
reported reset time after a quota failure; never blindly rerun a mutation.

If publication is wrong or a fixture changes after scheduling, use Buffer's
actual post controls after owner review, verify the result remotely, and update
the local ledger/flags. This publisher does not automatically edit or delete
already-queued posts.

Local CLI equivalents are available for an authorized operator:
`review`, `reserve --approve-sha256 DIGEST --attempt UNIQUE_ID`, then commit and
push the reservation, then `submit` with the same digest/attempt. Supply
`--packet`, `--consumer` and the same environment secrets; scheduling additionally
requires `BUFFER_HISTORY_CONFIRMED=true` after the real owner history review.
Use the GitHub workflow for the normal serialized execution path.

## Validation and live boundary

```sh
python -m unittest discover -s tests -v
python tools/check_calendar_contract.py
```

Tests exercise mocked upload/scheduling/remote verification and failure paths.
The previous live read-only Buffer run verified the connection and empty queue.
No media upload or create-post request is used as a test without the owner's
approval of the specific real post. The first real approved schedule verifies
live write scopes, upload behavior and delivery separately from offline tests.

API references: [posts and scheduling](https://developers.buffer.com/guides/posts-and-scheduling.html),
[hosting media](https://developers.buffer.com/guides/hosting-media.html),
[image posts](https://developers.buffer.com/examples/create-image-post.html).
