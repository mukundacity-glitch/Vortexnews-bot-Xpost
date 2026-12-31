# X draft generation (no publishing)

Generate T-48h differentials and T-24h captain polls from the official FPL
calendar and the current verified MY-FPL-DATA edition. No secondary math
model or external projections are used. The highest fresh xPts among
available, complete-coverage players with a confirmed GW fixture wins the
ranking; differentials additionally require official ownership below 10%.

Use the canonical consumer from a reviewed MY-FPL-DATA checkout, located
outside this repository. Its current reader downloads and validates the
latest successful main artifact using the existing read-only
`FPL_DATA_READ_TOKEN`. Never print the token. Refresh and revalidate a new
edition every time; do not use stale or mismatched forecasts. The canonically
verified edition is for owner review only, not an automatic release.

Install the optional renderer dependency from requirements-posts.txt.
Run `python /path/to/MY-FPL-DATA/consumer/current.py --output /path/to/new-edition`.
Then run:

```sh
python post_drafts.py t48 --edition /path/to/new-edition --consumer /path/to/MY-FPL-DATA/consumer --inputs templates/t48_differentials/inputs.example.json
python post_drafts.py t24 --edition /path/to/new-edition --consumer /path/to/MY-FPL-DATA/consumer --inputs templates/t24_captain_poll/inputs.example.json
```

Replace the example inputs with the owner's approved opinion, reasons and
reply instruction if supplied. A manual caption override must pass the
shared caption policy: 270–280 characters and exactly three distinct SEO
hashtags, no links, at most two emojis. Prefix the name of the relevant GW
dynamically; never claim the deadline is 24 hours away for a late preview.

Both layouts reference the original root PNG directly instead of duplicating
or modifying it. The artwork is 1440 × 1800; the safe text zones are adjusted
to preserve the existing logo and footer. The optional photo and badge
download is restricted to the official Premier League URLs derived from
official player photo and team code fields. It is cached only in the ignored
`data/images/` directory. If unavailable, the player row uses text without a
placeholder. Set `use_player_images: false` in config.yaml to disable images.

Draft outputs and their evidence JSON are written in out/. Both generators
default to preview mode. Passing --validate-window additionally refuses an
expired time; it does not publish. Publishing is always disabled in these
scripts. Do not send to Buffer without the owner's explicit approval.
