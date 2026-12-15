# FPL Vortex — Verified Premier League News Bot

The live news bot accepts two sources only: **official FPL API** for injuries and suspensions, and **FotMob Confirmed** for completed Premier League transfers. The separate draft scheduler does not publish to X.

## Live data policy

- **Official FPL availability:** structured player news and status from `bootstrap-static`. An unavailable player isn't called injured without explicit injury evidence.
- **FotMob Confirmed transfers:** structured rows on the [Premier League Confirmed list](https://www.fotmob.com/leagues/47/transfers/premier-league/players). Confirmed permanent, free and loan moves are eligible when at least one club is in the league. No second source, confidence score or waiting period is used to confirm the transfer. Rumours, stale rows, duplicates and malformed rows are excluded; missing fees or terms aren't guessed.
- No RSS, Google News, club feeds, journalist feeds or social searches authorize live posts. The old verification registry remains for historical records and manual previews, not live source discovery.

Captions use British English, no more than **280 characters**, and exactly
**three relevant SEO hashtags**. Player portraits, club badges and fallback
kits are resolved from official FPL/Premier League assets only.

### Renderer status

The renderer uses the owner's uploaded landscape purple and green templates
from `assets/branding/` as the actual post backgrounds. The lion mark, Premier
League mark and social footer remain part of the supplied artwork; dynamic
verified content is drawn only in the open centre area. The vertical template is retained for future vertical video/cover rendering; current live X cards use the landscape templates. Player portraits, team badges and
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

The scheduled GitHub workflow uses dedicated combined digests, FDR and XG report publishers, Manchester United match coverage and the full gameweek recap. Official FPL availability and confirmed FotMob transfers/loans/extensions are independent. The separate pre-deadline press report uses source-linked editorial state with an official FPL fallback. No qualifying change means no news digest. A delivery is recorded only after a confirmed X permalink. The historical individual-news runner is not invoked on clean scheduled ticks; it is retained for manual diagnostics and unresolved legacy receipts. See [the production rollout](docs/unified-x-publisher.md) and [conditional digests](docs/CONDITIONAL_DIGESTS.md).

The existing duplicate ledger, posting caps, account cooldowns and recovery controls remain in place. If GitHub reports that recovery mode is active, the run intentionally creates previews only; neither news source can post while recovery mode is active.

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
publication authority. Live availability still needs an intact official FPL decision; live transfers must match a fresh FotMob Confirmed row fetched during the same run.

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

## Task 2 — Price Watch, Five Picks & Projected Goals

The central draft scheduler checks **Confirmed Price Changes** daily at
**7:30 PM America/New_York**. The first verified check saves a baseline.
Later checks produce a draft only when official FPL prices differ from the
previous verified observation. Task 2's manual workflow keeps a separate
diagnostic history.

See [Task 2 operational scope and current limitations](docs/TASK2_PRICE_WATCH.md).
