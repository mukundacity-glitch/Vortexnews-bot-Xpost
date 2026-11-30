# Official Premier League crest assets

This folder contains a manifest and downloader for the 20 official Premier League club badge SVGs used in the 2026/27 season.

## Download

From the repository root:

```bash
python tools/fetch_official_crests.py
```

The SVGs are written to `assets/crests/official/`. Download one or more clubs with `--team arsenal --team chelsea`.

## Source and identifiers

The URLs point to the Premier League's own badge asset host:
`https://resources.premierleague.com/premierleague25/badges-alt/{club_id}.svg`

The numeric IDs are Premier League club-profile IDs, not FPL player IDs or team indexes. The official club profile pages expose these badge URLs. The `manifest.json` records each source URL and local filename.

## Validation

The downloader checks HTTP success, confirms the response contains SVG markup, parses the XML, retries transient failures, and exits non-zero if any crest cannot be fetched. It uses only the Python standard library.

## Important

This prepares official club crest assets only. It does not create player portraits, generate the ten match graphics, or publish social posts. Check the Premier League's current brand and asset usage terms before public or commercial reuse.
