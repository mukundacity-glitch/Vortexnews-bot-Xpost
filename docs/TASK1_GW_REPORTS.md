# Task 1 — FPLVORTEX GW Reports

**Purpose:** repository-owned specification for the existing FPLVORTEX Task 1 scheduled report. Do not create a second scheduled task. The ChatGPT Scheduled Task remains the schedule owner unless a separately approved runtime integration is implemented.

**Implementation status:** specification only. This document does not claim that a GitHub Actions workflow, report renderers, publishers, event triggers, durable ledger, cross-task lock, queue, or new-chat delivery have been implemented or connected.

## 1. Deliverables and independent eligibility

Evaluate each report independently on every invocation. Do not force all reports to generate together.

1. **Pre-Gameweek Deep Research** — one comprehensive evidence-led package per upcoming Gameweek, as early as the available pre-deadline research window permits; update only for material verified changes.
2. **Chip Strategy** — target approximately six hours before the first confirmed kickoff. If the target window has passed, label LATE; if too early, NOT DUE.
3. **Press Conference / Team News** — only after an authoritative source explicitly signals readiness/completion; target approximately four hours before first kickoff. If readiness is absent, use PENDING / NOT CONFIRMED, even if the time window has arrived. Label late updates honestly.
4. **Post-Gameweek Review** — start only after every fixture is confirmed complete and at least 29 hours have elapsed from the last confirmed final whistle.

The daily 8:00 AM America/New_York invocation is a catch-up/check, not an exact kickoff-relative trigger. It cannot guarantee T-minus delivery or immediate post-match delivery. At every run, calculate actual time remaining and state the next appropriate check.

When windows overlap, process separately in this order: urgent verified team-news correction, Chip Strategy, Deep Research, Press Conference / Team News, Post-Gameweek Review. Explain any ordering adjustment.

## 2. Live data and source policy

At the start of every run, fetch current official FPL bootstrap-static, fixtures, relevant events, and, where required, event-live data. Resolve current Gameweek, next upcoming Gameweek, deadlines, fixture slate, first future kickoff, final fixture and completion state dynamically. Never hard-code Gameweeks, dates, players, clubs, fixture IDs, deadlines, results or kickoff times. Never present stale cached values as live.

For team news, assess all 20 Premier League clubs using current official club channels and reliable press-conference reporting. Explicitly distinguish:
- direct, verbatim quotes (with speaker, source URL and retrieval/publication timestamp);
- attributed paraphrases;
- official FPL availability/status/chance-of-play fields;
- secondary reporting and model output;
- inference and opinion.

Do not infer press-conference completion from silence, elapsed time or a partial round-up. Require an explicit authoritative readiness signal. Mark each club only as CONFIRMED, DOUBTFUL, UNAVAILABLE, or NO UPDATE where evidence supports that label; silence is not confirmation.

Use xPts only from a named, current, verifiable source/model. Otherwise omit it or show —. Chip recommendations must be conditional on confirmed fixtures, blanks/doubles, verified fixture context and known rules. Never assume the user's squad, team value, bank or available chips.

## 3. Pre-Gameweek Deep Research package

Cover all 20 clubs and the full fixture slate:
- confirmed injuries, suspensions, doubts and explicit no-update states;
- expected minutes and rotation risk, with uncertainty clearly stated;
- official FPL fixture difficulty, form, player data and projections;
- xG/xA and other underlying metrics only from named, reliable sources;
- chip implications, captaincy and differential candidates;
- price, ownership/selection context and relevant transfer trends;
- material uncertainties and what evidence could change the view.

Include a dedicated CONFLICTS section covering stale or conflicting reports, official-versus-secondary disagreement, uncertain minutes/availability, weak model evidence and data gaps.

Include ranked SUGGESTIONS with actionable options, rationale, confidence, downside/risk and the new evidence that would change each recommendation. Separate fact, model output, inference and opinion. Cite sources with retrieval timestamps. Do not assume the user's squad or chip inventory.

## 4. Post-Gameweek Review eligibility and research

At each daily 8:00 AM America/New_York catch-up run:
1. Dynamically identify newly completed Gameweeks using official FPL events, fixtures and event-live data.
2. Require every fixture in the Gameweek to be confirmed complete, including postponed/rescheduled fixtures.
3. Confirm the final whistle time of the last fixture from a reliable match source; do not substitute scheduled kickoff or an estimated match duration.
4. Calculate elapsed time. If less than 29 hours, report NOT DUE and the remaining time. If any fixture is live, postponed, abandoned, suspended, unresolved or not officially complete, report PENDING and identify it.
5. Begin review only when all completion conditions and the 29-hour threshold are satisfied.

Research must include verified results, goals, clean sheets, top/underperforming players and teams, official FPL points, goals, assists, bonus/BPS, minutes, cards, own goals, captaincy outcomes, chip implications, fixture context, and implications for the next Gameweek. Use xG/xA, shots and big chances only where a named reliable source supplies them. Identify role/minutes changes, provisional/corrected data, conflicts and missing statistics.

Include CONFLICTS & CAVEATS and ranked SUGGESTIONS for the next Gameweek, each with rationale, confidence, downside/risk and what evidence would change the view. Distinguish official FPL data from third-party models. Never assume the user's squad, budget, bank or chips.

## 5. Graphic and brand requirements

Use the user's exact supplied FPLVORTEX reference layout for each report type. Approved Library backgrounds:
- /FPLVORTEX/Brand Assets/FPLVORTEX-Vertical-Template.png — 864×1536, vertical cover/video.
- /FPLVORTEX/Brand Assets/FPLVORTEX-Landscape-Purple-Template.png — 1536×864, standard landscape reports.
- /FPLVORTEX/Brand Assets/FPLVORTEX-Landscape-Green-Template.png — 1536×864, emerald/green landscape treatment.

Preserve the original lion/header, Premier League mark, stadium, lighting and footer artwork exactly: native proportions and pixels; no redraw, retype, recolour, stretch, crop, cover or alteration. Place report-specific information only in the clear content area with safe margins, readable type and adequate contrast.

Use authentic official player photos and correct club crests only where displayed. Validate every player photo against the current FPL player photo ID and team code; validate crests against the correct current club. No placeholders, generic icons, guessed badges or synthetic demo figures. Check identity, mapping, resolution, nonblank pixels, source/time labels, fixture/Gameweek labels, text legibility, contrast, safe margins, overflow and full fixture coverage.

Retry a missing/invalid mandatory asset twice after the initial attempt. If it remains unavailable or unverified, withhold the graphic and report the exact failure. If the Library template cannot be retrieved, say BRAND TEMPLATE UNAVAILABLE; do not claim it was used.

Each actual post must have its own dedicated, post-specific downloadable PNG and descriptive filename. Never reuse a generic graphic or attach an unchanged blank template as a finished report. Match each graphic to its own source record, as-of timestamp and caption. Status-only results receive no fabricated graphic or caption.

## 6. Caption and platform copy standard

For every actual post, create a distinct natural, elite-quality British-English caption:
- exactly six non-empty caption lines;
- followed by exactly three relevant SEO hashtags on their own final line;
- all seven lines inside one fenced code block;
- strong opening, useful verified analysis, clear takeaway and appropriate caveat/source context;
- no filler, repeated wording or unsupported hype.

Keep additional platform-specific copy separate and clearly labelled. The Press Conference / Team News deliverable also requires a separate three-line X post outside the six-line caption block. Chip Strategy includes concise social copy. A Post-Gameweek Review may include separately labelled YouTube Shorts, TikTok, X and Facebook copy.

Validate that every caption matches its own graphic, Gameweek, fixtures, players, prices/projections and timestamp. Exactly three hashtags: no extra hashtags inside the caption block.

## 7. Video deliverable for Post-Gameweek Review

When the required tools and assets are genuinely available, create:
- finished premium FPLVORTEX vertical MP4, 1080×1920, 30fps;
- energetic, natural British-English voiceover;
- readable timed captions, authentic player/team visuals, suitable background music, clear hook and takeaway;
- separate Gameweek-specific downloadable PNG cover;
- complete script and actual tools, voice and music used.

Never claim a file exists unless it is attached. If rendering, voice, music or brand assets are unavailable, mark VIDEO BLOCKED or GRAPHIC BLOCKED with the precise reason, while still providing verified research and script where possible.

## 8. Report status vocabulary

At the end of every run, list each deliverable separately with one status:
- GENERATED — attach the actual file and matching copy;
- NOT DUE — timing window has not opened;
- PENDING — required authoritative evidence or fixture completion is outstanding;
- NO VERIFIED DATA — no suitable verified data source;
- LATE — target window has passed; state the actual as-of time;
- ALREADY REVIEWED — only when visible history or a genuinely durable ledger proves it;
- BLOCKED — exact production, asset, integration or validation failure.

Include the dynamically identified Gameweek, first kickoff/final fixture as applicable, retrieval timestamps, source links, next check, confidence/risk and practical suggestions. Do not create promotional copy for status-only results.

## 9. Publishing, coordination, history and chat limits

If no authenticated publishing integration returns a post ID, label the copy READY TO POST / NOT PUBLISHED. Never claim publication without a confirmed publisher response and post ID.

Do not claim any of the following unless separately connected and verified:
- shared Redis lock, shared REDIS_URL, atomic cross-task exclusion;
- common queue, durable report ledger or cross-task deduplication;
- continuous worker, event-driven monitor or exact kickoff-relative trigger;
- automatic queue deferral or a guaranteed three-hour gap;
- separate-chat delivery or scheduler thread_mode=new_chat.

Work sequentially inside this task. Check visible prior task outputs for duplicates where possible. If durable history is unavailable, state HISTORY NOT DURABLE and that cross-run deduplication cannot be guaranteed. If coordination is absent, state COORDINATION NOT CONNECTED. If event triggers are absent, state EVENT TRIGGER NOT AVAILABLE. Continue useful research despite an unavailable external lock, without claiming atomic exclusion with Task 2 or Task 3.

The user prefers separate new chats for scheduled reports. Use this only if the scheduler exposes and confirms thread_mode=new_chat; otherwise disclose that separate-chat delivery is not configured.

## 10. Required run summary

Every invocation ends with a compact independent status table for:
1. Pre-Gameweek Deep Research
2. Chip Strategy
3. Press Conference / Team News
4. Post-Gameweek Review

For each, state status, Gameweek, actual as-of/retrieval time, attached filename if generated, blocker/eligibility reason and next appropriate check. Never imply a graphic, video, publication, durable history, event trigger or integration exists when it does not.

## 11. Acceptance checklist

- [ ] Official FPL bootstrap, fixtures and relevant events fetched at run start.
- [ ] Current/next Gameweek and first future kickoff derived dynamically.
- [ ] All 20 clubs and all relevant fixtures considered.
- [ ] Quotes and paraphrases distinguished and attributed.
- [ ] Press-conference readiness explicitly verified.
- [ ] xPts and other models named, current and traceable or omitted.
- [ ] Timing eligibility independently evaluated for every report.
- [ ] Post-Gameweek review waits for all fixtures plus 29 hours after confirmed final whistle.
- [ ] Each actual post has its own validated template-based PNG and matching six-line caption plus exactly three hashtags.
- [ ] Separate three-line X post supplied for Press Conference / Team News.
- [ ] Review MP4/cover/script/tools/voice/music attached or explicitly blocked.
- [ ] No assumed squad/chips/budget and no fabricated facts/assets.
- [ ] Publishing claims backed by a returned post ID.
- [ ] Coordination, history, event-trigger and chat-delivery limitations stated honestly.
- [ ] Four independent end-of-run statuses and next checks provided.
