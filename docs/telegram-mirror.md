# Numbered Telegram editions on X

The existing Telegram/Discord publishing schedule and sender do not change.
After a scheduled Telegram post returns real photo and text receipts, the
Telegram workflow archives its caption and original graphics separately.
This X-only workflow sees the export after the Telegram job archives it and
then checks every 15 minutes. X timing therefore follows Telegram; there is
no second editorial schedule, and no promise of immediate delivery during
GitHub scheduling or provider delays.

Setup: use the already configured `BUFFER_X_API_KEY`. In Vortexnews-bot-Xpost
set the GitHub Actions secret `TELEGRAM_X_ARTIFACT_READER` to a GitHub token
limited to **Actions: Read** on **Telegram-Bot**. This is not a new Telegram,
X, or Buffer API key. GitHub's automatic repository token is scoped to its
own repo and cannot read the other repo's downloads.

Enable the export in Telegram-Bot with the Actions variable
`FPL_X_MIRROR_EXPORT=true`, and set the Actions variable
`X_MIRROR_START_AT` in this repo to the next authorized go-live timestamp
including its timezone. No older editions or manual Telegram sends are
replayed. The worker requires a real X permalink before sending more than one
edition per run. Remove `X_MIRROR_START_AT` to stop X mirroring independently.
If a send has an uncertain outcome with no Buffer ID, reconcile it in Buffer
before touching the stored reservation.

The mirror does not count an accepted Buffer queue entry as publication. If
four or fewer pages were sent, they are attached to one X post. Larger albums
are held for a supported format rather than silently dropping pages.
