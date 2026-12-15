# Matchday live publishing
Official FPL fixtures and bootstrap are the fixture, season, gameweek, score, goal,
FPL assist, card and save source of truth. All started fixtures are observed, not
a list of 10 matchups. A double/blank gameweek uses its actual fixture count.
FPL assists can differ from conventional assists. Match-specific minutes and
additional possession, shots, corners, fouls, passing and saving counts come
from an optional authorized PitchAPI key. Its documented free current-season
live/stat endpoints and terms: https://pitchapi.dev/docs/live,
https://pitchapi.dev/openapi.json, https://pitchapi.dev/terms.
Configure an existing free key as Actions secret PITCHAPI_API_KEY (aliases
PITCH_API_KEY and PITCHAPI_KEY supported). No paid subscription is needed for
the documented polling endpoints. Credentials are never stored in the repo.
Provider match binding requires unique ordered team identities and kickoff.
No enrichment for stale, mismatched or ambiguous payloads; missing values are
unavailable, not zero, and FPL news is independent. No exact event minute
is invented from a fixture snapshot.
The dynamic fact engine compares observed counts and two-sided imbalances to
earlier completed fixtures in the same season. It compares team streak lengths
(wins, unbeaten, winless, scoring, conceding, clean sheets) to empirical
historical team-match states. A live fact requires at least 10 prior
observations, an empirical rank of at least .95 and sufficient elapsed time.
At full time, the strongest available measured fact may be labeled standout
rather than rare. One initial fact per fixture and an optional genuinely
stronger final milestone; unchanged states never repeat. Rich-stat baselines
grow with collected final matches; on cold start, FPL metrics are available.
The summary includes every finished fixture, result and available stat pair,
goal/assist leaders, total goals and clean sheets, plus current official point leaders, clearly labeled provisional until data checked. One per season/GW, after queued fixture batches. Provisional
full-time scores may receive corrections.
Editorial policy: standalone live coverage is exclusive to Manchester United
Premier League fixtures (home or away, dynamically resolved from FPL teams).
All other fixtures remain in league-wide observations, historical comparisons,
and the complete GW recap; they never create standalone live posts.
Up to two goal/assist/correction batches before full time, plus one final
match board, at most three original posts per fixture. Fact-only live updates
do not consume a separate slot. The final board includes all current official
goals and FPL assists, including those already covered or held by the cap,
plus verified match stats and standout facts. The cap does not override
account-wide restrictions. Very late official corrections can be held or
expire; delivery of every individual alert is not guaranteed.
The shared schedule polls every ten minutes, best effort. All submissions
respect the shared 45-minute gap, six per Eastern day/rolling 24h, 35 per
rolling seven days, and 07:00 inclusive–20:00 exclusive America/New_York.
The same receipt ledger prevents duplicate and ambiguous submissions.
Routine matchday restrictions and the independent full-GW summary remain.
Freshness is limited to 24h; capped/expired items are not replayed as new.
