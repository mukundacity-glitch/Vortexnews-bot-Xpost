# Authenticated My Gameweek Plan (baseline draft)

The Day 3 notebook uses a richer multi-week transfer/chip model. This preview is a conservative one-week, no-hit, maximum-one-transfer alternative, not a replacement for that model. It reads the live authenticated squad, selling prices, free-transfer allowance and bank, checks manager identity, and will not use publicly visible old picks or manual defaults for private current fields. It never submits a transfer or an X post.

Configure repository variable `FPL_MANAGER_ID` (default 145784) and secret `FPL_SESSION_COOKIE` with a valid official FPL browser session cookie header value. Do not paste the session into chat, source or workflow inputs. The secret is sent only to the official FPL API for same-origin GET requests. Expired or wrong-account sessions fail closed. Run Authenticated My Gameweek Plan preview on main to verify privately. Leave `share_preview` off unless you want to expose the proposed squad and budget through the public repository artifact.

Default forecast: official FPL ep_next. The optional local --model-dir accepts a separately supplied, authorised MY-FPL-DATA Phase 12 package (manifest.json and player_gameweek_forecast.json), requires correct player identities, gameweek, deadline, release-ready flag and timestamp within 45 minutes. It fails rather than mixing stale forecasts. The workflow does not yet retrieve private Drive/model packages automatically. No private source data copied into this public repository.

For the original Day 3 decisions, supply the notebook's own `phase11_latest_decision_package.json` from an approved private run. The package must match the official deadline, authenticated squad, selling prices, bank and free transfers. Its projections must be released, and its timestamp must be within 45 minutes. The output includes the original lineup, captain and vice-captain, validated transfer alternatives and available chip scenarios. Verification can run without persisting anything.

```sh
python -m src.manager_plan --day3-package /private/phase11_latest_decision_package.json --verify-only
python -m src.manager_plan --day3-package /private/phase11_latest_decision_package.json --output-dir /private/preview
```

The Day 3 mode reads an existing model export. Automatic production of that export and scheduled pre- and post-press previews require private model delivery and verified press times. Public FPL does not supply confirmed press-conference schedules.
