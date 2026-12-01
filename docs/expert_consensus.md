# Expert Consensus (draft-only)
Disabled by default. Official FPL does not publish expert votes. Do not substitute transfer counts, model picks, or sample votes. The official FPL source verifies player, club, position, price, gameweek and deadline.
When an actual expert dataset and reuse permission are supplied and approved, record the approval and source in config/expert_consensus.json, enable it, and supply the complete current gameweek JSON locally:
`python -m tools.expert_consensus_preview --feed /path/to/approved-feed.json --output-dir queue/dryrun/expert`
Required feed fields: complete=true, gameweek, deadline_time, updated_at, expert_count, rows. Every row must contain player_id, team_id, position, and integer buy/sell/hold/avoid counts bounded by the expert sample size.
No fetching or X publication is enabled. The integrated scheduler intentionally reports blocked until a genuine approved dataset is available. Tests use explicitly labeled synthetic fixtures, not real expert votes.
