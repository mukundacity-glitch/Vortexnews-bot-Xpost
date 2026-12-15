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
The bot's shared schedule polls every ten minutes, best effort. A durable queue
holds individually deduplicated match events; one fixture batch per submission
can combine goals, assists, full time and a fact to respect the existing
16/day and 4/hour account caps. Immediate news normally has priority; an overdue match batch gets the next fair turn if news was the last confirmed publisher. Routine FDR/XG/Telegram X
mirror stays blocked on matchdays and when fresh live batches are queued.
Shared account-wide reservation/receipt lock, 5-minute live-news spacing and
30-minute routine spacing; 07:00 inclusive–20:00 exclusive America/New_York.
Collect outside the window but never submit outside it. Fresh items may carry
over, labeled by original observation. Expired items remain recorded, not sent.
Ambiguous submissions require reconciliation instead of blind resubmission.
A hard 24h freshness limit and daily cap can make all individual updates
impossible on very busy matchdays; batching improves coverage without bypassing
existing limits. GitHub and X cannot guarantee exact live delivery times.
