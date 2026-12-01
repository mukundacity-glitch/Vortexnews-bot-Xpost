# Retained Task 2 logic

The existing PR #59 price observation and Solio schema-validation code is retained.
Five Picks has been removed. Confirmed price changes compare official FPL now_cost
against an intact saved baseline. Potential changes require a validated forecasting
provider; Solio model data is not automatically market odds. Missing or stale inputs
must block publication. Use the central dry-run entry point; no standalone task is
scheduled or authorized to publish.