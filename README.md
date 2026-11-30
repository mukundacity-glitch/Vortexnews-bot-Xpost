# FPL Vortex — Verified Premier League News Bot

This repository reads player availability news from the **official Fantasy Premier League API** and publishes only records that pass **Verification Engine V2**.

## Live data policy

The live publisher uses **only** the official FPL `bootstrap-static` API,
specifically each player's current `news`, `news_added`, `status` and
availability fields. RSS, Google News, club feeds, social posts, X searches,
third-party sports feeds and external article enrichment are not used for live
discovery.

Only FPL API injury and suspension updates are eligible for this live feed.
FPL's public API is not a complete transfer-news or manager press-conference
service, so the bot must not invent transfer confirmations, quotes, return
dates or other missing facts. Unavailable/not-in-squad statuses are not labelled
as injuries unless the FPL news text contains an explicit medical/fitness cue.
Stale, undated, ambiguous or unsupported records fail closed.

Captions use British English, no more than **280 characters**, and exactly
**three relevant SEO hashtags**. Player portraits, club badges and fallback
kits are resolved from official FPL/Premier League assets only.

### Renderer status

The renderer uses the owner's uploaded landscape purple and green templates
from `assets/branding/` as the actual post backgrounds. The lion mark, Premier
League mark and social footer remain part of the supplied artwork; dynamic
verified content is drawn only in the open centre area. The vertical template
is reserved for vertical video/cover outputs. Player portraits, team badges and
kits use official FPL/Premier League assets only; if an asset cannot be
verified, the image slot is left empty rather than filled with a third-party
photo.

### Injury/suspension classification: ambiguous trigger phrases require corroboration

Some event trigger phrases are ambiguous out of context — "ruled out" fires
identically on a disallowed VAR goal ("Meunier then had a goal ruled out...")
and on a genuine injury. `config/verification.json`'s
`classification.corroboration_patterns` lists real medical/disciplinary
evidence terms (hamstring, scan, surgery, red card, ban, ...) that must also
appear in the document before INJURY/SUSPENSION classification is accepted;
otherwise classification fails closed to UNKNOWN instead of guessing. This
check is generic and config-driven, not keyed to any player, club, or match.

## Emergency stop

Set this GitHub Actions repository variable:

```text
BOT_PAUSED=true
```

You can also disable the `FPL Vortex Bot` workflow in the Actions UI.

## Production behavior

The scheduled GitHub workflow checks the official FPL API every 20 minutes.
Only fresh, dated injury/suspension news from FPL player records can enter the
live publisher. A poll with no qualifying change creates no post.

- The source of live news is `https://fantasy.premierleague.com/api/bootstrap-static/`.
- Only FPL API injury/suspension facts are eligible; transfer and press-conference
  stories are not invented from unrelated sources.
- Captions are British English, maximum 280 characters, with exactly three
  relevant hashtags: FPL, the news category and the affected club.
- Every post graphic uses one of the uploaded landscape FPL VORTEX templates.
- Real player portraits, kits and club badges come only from official FPL/PL
  asset endpoints; missing assets are omitted.
- The existing verification gates, duplicate ledger, daily/hourly caps and X
  safety cooldowns remain mandatory.
- X delivery must be confirmed with a real post ID before a post is reported
  as published. Authentication failures still require refreshed X cookies.

### FPL deadline press-conference round-up

The former external press-conference round-up is not part of the live FPL-only
publisher. The public FPL API does not provide complete manager press-conference
quotes, so no press-conference post is created unless that data becomes available
from the official FPL API itself:

- source = the verified PremierLeague.com combined press-conference article only
- content = one 3840×2160 reference-template graphic with latest news, key
  quotes, manager notes and **every extracted manager update** (up to all 20
  Premier League clubs); there is no Top-5 filter or hidden “more updates” row
- the normal 20-minute news workflow cannot publish press conferences early;
  this deadline workflow is the sole live owner of the combined round-up
- normal verification, source-domain checks, duplicate suppression, daily/hourly
  limits and X cooldowns remain mandatory
- manual dispatch can bypass the time window with `force=true`, but it cannot
  bypass verification or duplicate protection

Required GitHub Actions secrets for X posting:

```text
X_POST_AUTH_TOKEN
X_POST_CT0_TOKEN
```

If you prefer maintaining only one X cookie pair, the bot will fall back to:

```text
X_AUTH_TOKEN
X_CT0_TOKEN
```

when the `X_POST_*` secrets are absent.

## Architecture

- `src/verification/documents.py` — immutable source documents and configured feeds
- `src/verification/source_registry.py` — actual publisher/domain/handle provenance
- `src/verification/entities.py` — dynamic FPL player and active-club registry
- `src/verification/extractor.py` — grounded entity/event/status/fact extraction
- `src/verification/consensus.py` — fact agreement and conflict detection
- `src/verification/reliability.py` — dynamic source outcomes and reliability
- `src/verification/repository.py` — SQLite documents, claims, stories, decisions,
  source outcomes, and publications
- `src/verification/engine.py` — mandatory noncompensatory publication gates
- `src/verification/renderer.py` — verified-facts-only text templates
- `src/verification/card.py` — strict authorization boundary for image rendering
- `src/rendering/engine.py` — reusable 4K master broadcast compositor
- `src/rendering/layout.py` — calculated layout, icons, fitting and wrapping
- `src/rendering/assets.py` — identity-safe player/crest resolution
- `src/renderer.py` — legacy compatibility stubs and image-blank safety only

The legacy regex parser in `main.py` supplies candidate hints only. It has no live
publication authority; `post_item()` rejects every item without a serialized V2
decision whose critical gates all remain `PASS`.

## Configuration

All V2 policy, thresholds, weights, status ontology, and rollout controls live in:

```text
config/verification.json
```

Source domains, handles, official scope, publisher independence groups, and
reliability priors live in:

```text
config/sources.json
```

Feeds and declared sport metadata live in:

```text
config/feeds.json
```

Current Premier League players/clubs are loaded dynamically from the official FPL
API. Non-PL club references are data in `data/clubs_extended.json`, not executable
player-specific logic.

## Tests

```bash
python -m pip install -r requirements.txt
python -m pytest -q
```

The GitHub bot workflow runs the complete suite before it can run the bot.
Historical regression tests include the Ben Duckett cricket/Leeds false post and
the `France World Cup` entity failure.

## Shadow report

After one or more shadow runs:

```bash
python tools/v2_report.py
```

V2 stores structured state in `data/verification.sqlite3`; GitHub Actions persists it
through `actions/cache` rather than committing a changing binary on every run. A
corrupt or mismatched database disables publication rather than silently starting
with empty dedup data. If an Actions cache is lost after initialization, restore it;
only an audited reset may temporarily set
`VERIFICATION_V2_ALLOW_DB_REBUILD=I_ACCEPT_HISTORY_RESET`.

See [`VERIFICATION_V2.md`](VERIFICATION_V2.md) for decision rules, migration, and
operational details.
