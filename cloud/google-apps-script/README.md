# Independent Google cloud timer

This timer does not depend on GitHub's scheduled-event service. It still uses GitHub-hosted runners to generate and send reports; runner outages can still delay delivery. A 5-minute Google clock trigger is a check interval, not a delivery guarantee.

1. Create a **private** standalone project in https://script.google.com/ using your personal Google account.
2. Copy `Code.gs` and `appsscript.json` from this folder into that project.
3. Create a fine-grained GitHub token limited to **TiffanyX22/football-daily**: **Actions: read/write**, **Contents: read**, with an appropriate expiration. No organization access or repository contents write is needed.
4. Store it as `GITHUB_TOKEN` in the project's **Script Properties**. Never paste the token into source code, a chat, or this public repository.
5. Run `installFootballTimer`, sign in and authorize the requested Google permissions. Confirm one `footballTick` clock trigger exists and inspect Executions for a successful check.

The timer checks the 16:00 Los Angeles cutoff, skips existing/ambiguous email reservations, avoids dispatching while a run is active, and backs off 10 minutes between dispatches. GitHub handles delay notices independently. It also dispatches a lightweight Real Madrid check at most every 10 minutes; ESPN is queried on GitHub because Google egress can be denied by ESPN. Rendering dependencies are installed only when an eligible match exists. DST is handled using America/Los_Angeles.

Do not disable GitHub's fallback schedules until this independent trigger has been installed and verified. This repository folder alone does **not** install a Google trigger.


## Updating an existing timer

Replace `Code.gs` in the private Apps Script project and save it. The existing clock trigger keeps using `footballTick`. Keep the token in Script Properties. A repository change alone cannot update that private copy.

The timer checks daily and Madrid scheduling before translation. It skips curated and cached IDs, rotates batches of up to 100 and retries untranslated names with automatic language detection. It preserves each original English name and ID for the importer. Failed results stay queued. Look for the player ID in Executions and add a reviewed name to `player-names.json` if needed. The next report refresh removes resolved requests.

Run `node --test cloud/google-apps-script/test.cjs` from the repository root to check this logic offline.
