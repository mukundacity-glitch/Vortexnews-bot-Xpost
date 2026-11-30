# FPL VORTEX X Caption Rules

Every X caption is written from verified facts supplied by the official FPL API.
Captions contain no external article links, invented quotes or unsupported
return dates.

## Hard publishing limits

- Maximum **280 characters** for the complete caption, including spaces,
  line breaks and hashtags.
- Exactly **three hashtags**. No fourth tag, tag pile or duplicate.
- Keep the player, club and availability update in the copy.
- Use British English and a concise, useful FPL action.
- Use only information present in the current FPL API payload.
- If the FPL API does not provide the fact, omit it and do not infer it.

## Injury

```text
🚑 FPL INJURY UPDATE — [PLAYER]
[CLUB] | [FPL API NEWS]
Status: [OUT / DOUBTFUL / RETURNING / FIT]

Check your FPL squad before the deadline.
#FPL #FPLInjuryNews #[CLUB]
```

## Suspension

```text
⛔ FPL SUSPENSION UPDATE — [PLAYER]
[CLUB] | [FPL API NEWS]
Status: [SUSPENDED / RETURNING / COMPLETED]

Review your FPL squad before the deadline.
#FPL #FPLSuspension #[CLUB]
```

## Transfer / team news

These templates remain available to the renderer, but the live FPL-only
availability feed does **not** invent transfer confirmations or press-conference
quotes. Publish those categories only if the official FPL API itself supplies
the relevant, current, verifiable data.

- Transfer tags: `#FPL #FPLTransfers #[CLUB]`
- Team-news tags: `#FPL #FPLTeamNews #[CLUB]`

## Validation

The renderer rejects any caption that exceeds 280 raw characters or the
280-character X weighted limit, and requires exactly three distinct hashtags.
