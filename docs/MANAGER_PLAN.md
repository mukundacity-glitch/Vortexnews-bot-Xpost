# Authenticated My Gameweek Plan (baseline draft)

The Day 3 notebook uses a richer multi-week transfer/chip model. This preview is a conservative one-week, no-hit, maximum-one-transfer alternative, not a replacement for that model. It reads the live authenticated squad, selling prices, free-transfer allowance and bank, checks manager identity, and will not use publicly visible old picks or manual defaults for private current fields. It never submits a transfer or an X post.

Configure repository variable FPL_MANAGER_ID (default existing 145784) and secret FPL_SESSION_COOKIE with a valid official FPL browser session cookie header value. Do not paste the session into chat, source, or workflow inputs. The secret is sent only to the official FPL API for same-origin GET requests; expired or wrong-account sessions fail closed. Run Authenticated My Gameweek Plan preview on main, only if comfortable with the resulting artifact being accessible in this public repository. The raw authenticated response is never written to artifacts.

Default forecast: official FPL ep_next. The optional local --model-dir accepts a separately supplied, authorised MY-FPL-DATA Phase 12 package (manifest.json and player_gameweek_forecast.json), requires correct player identities, gameweek, deadline, release-ready flag and timestamp within 45 minutes. It fails rather than mixing stale forecasts. The workflow does not yet retrieve private Drive/model packages automatically. No private source data copied into this public repository.

The scheduled Day 3-calculation integration, verified advance press schedule and post-press revision are still separate work. Public FPL does not supply confirmed press-conference schedules. Do not label an estimated slot as confirmed.
