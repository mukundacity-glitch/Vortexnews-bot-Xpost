# Buffer publishing for @FPLVORTEXM

This workflow writes only to the approved X channel in the existing Buffer workspace. Its FPL and FotMob intake, public caption and card stay unchanged. Buffer uploads the card directly from the runner; no third-party file host or paid X developer API is needed.

1. In Buffer **Settings → API**, make an account key that can read the account/channels and posts, write posts, and upload assets. Save it under GitHub Actions secrets as `BUFFER_X_API_KEY` in this repository only.
2. Set the repository variable `BUFFER_X_MODE` to `canary`. Manually run **01 - Official FPL Availability Bot** once from main. No scheduled workflow can create a post in canary mode. A prior confirmed canary prevents another canary submission, and nothing from the rejected Dec 7–8 batch is eligible.
3. Check the run summary for an X permalink. A Buffer queue entry alone is not a sent post. If there is no new story, wait for one and use one more manually initiated canary rather than replaying old news. If Buffer is still publishing, inspect the existing entry or run verification again; don't manually recreate it. The ledger holds the pending Buffer ID. If submission is uncertain and has no Buffer ID, resolve it in the approved Buffer channel before clearing the hold.
4. Once the canary X permalink is confirmed, set `BUFFER_X_MODE=live` to restore normal automatic checks. Remove the variable to return to draft-only mode. Neither operation changes any other Buffer channel or repo.

[Buffer media API](https://developers.buffer.com/guides/hosting-media.html) · [Buffer posting API](https://developers.buffer.com/reference.html)
