# Weekly XG8 production integration
Exact user Drive file FINAL_XG-8 POST.ipynb stored under notebooks; SHA256 is pinned.
The wrapper executes definition cells unchanged, only the selected report entrypoint,
without Colab's manual driver, Telegram notifications or publishing credentials.
Eight report obligations per seven-day cycle (each report at most once per rolling
seven days), staggered across the first four days with reproducible varied times.
The separate generation workflow regenerates missing or expired artifacts and
uses at most two isolated render jobs; only the common publisher submits to Buffer.
No routine submissions on any official Premier League fixture date in New York,
or outside 07:00 inclusive to 20:00 exclusive Eastern time (DST-aware). Breaking
news only on matchdays, also within the daily window. News ingestion continues
outside the window. Fixture-feed failures block routine sends, not news.
XG obligations persist until verified delivery, without expiry. Expired generated
artifacts are rebuilt, never posted stale. FDR editions retain their existing
daily/weekly validity and are superseded by the next edition if stale.
30-minute routine/account separation, existing hourly/daily caps, receipt reservation
before submit, confirmed X permalink, and no automatic replay of ambiguous sends.
A finite posting window plus matchday blocks can make eight posts/week impossible;
deferred reports carry forward rather than violating the policy. This cannot
guarantee external provider availability, GitHub cron delivery, or timely Buffer/X
acceptance. Old confirmed news expires after 24 hours, including queued FotMob.
Manual generation preview uses nonpublishable preview slot identifiers.
