# Microsoft To Do → Google Tasks
## Complete reusable migration and authorization guide
**Release candidate 1.0.0-rc.1 · Windows / Python 3.13 target**

### Read this first

This utility makes a one-time copy from Microsoft To Do to an **empty Google Tasks account**. It is not a synchronization service. It does not delete or update Microsoft tasks, read OneDrive files, or request Google Drive, Calendar or Gmail access. It creates new Google Tasks lists and records, then optionally edits only the imported notes. It never deletes or moves Google records. OAuth permissions are broader than these code-level restrictions: Graph Explorer can use all scopes granted to it, and the Google Tasks write scope allows task management. Keep credentials private.

**A fresh migration requires an empty Google Tasks account and fresh run folder.** This release is not an upgrade or resume tool for older editions with existing journals. Do not overwrite the previous migration folder, journal, reports or archive. Do not delete destination data just to make the check pass. The existing authorized Google client can be reused for another suitable run, but verify the intended destination account each time.

Earlier versions were used in a completed live one-way migration. This generalized public release candidate retains the resulting safeguards. Counts, lists and source assumptions are not hard-coded. See [the test results](TEST_RESULTS.txt) for the offline validation of this edition.

### What the migration preserves

| Information | Treatment |
|---|---|
| Lists, parent tasks, completed tasks, checklist items | Copies as new Google lists, tasks and subtasks, including completed items and empty lists. Source order is attempted. Existing empty baseline lists are left alone; colliding names get a suffix. |
| Titles, task descriptions | Copied as Google text, including HTML-to-plain-text conversion. Length limits can cause truncation; full original is in the local archive. |
| Status and completion date/time | Maps completed vs. needsAction; compares representable completion timestamps, subject to service behavior and precision. Source states/dates that Google cannot represent remain in the archive. |
| Due date | Date only; original time and timezone are archived. |
| Recurrence, reminder settings, priority, categories, original metadata, links | Original API-visible data archived. Not recreated as native Google recurrence/reminder/priority/category features by these scripts. Manual review required. |
| Attachments | Downloaded locally, with hashes and size checks. Not uploaded to Google Tasks; retain separately. |
| Shared lists and flagged emails | Any accessible task records copied as personal lists; no membership, sharing, Outlook linkage, or email content is transferred. |
| Original metadata in Google notes | Used during import for unique reconciliation markers. Optional post-verification cleanup rebuilds notes from the original description and removes added metadata, except excluded lists. Checklist subtask notes become empty. |
| Unsupported information | Preserves the API-returned original data locally, not a guarantee of access to all fields Microsoft may hold or exact equivalence in Google. |

### 1. Prepare a new local Windows folder

Use an ordinary **Command Prompt (CMD)**, not PowerShell, and an interactive local session. Install Python 3.13 if needed. The example folder label below is literal; choose a new, unique label for each migration. Never point this release at a previous run.

```bat
py -3.13 --version
mkdir "%LOCALAPPDATA%\ToDoMigrationRun-Future01"
cd /d "%LOCALAPPDATA%\ToDoMigrationRun-Future01"
```

Download the distribution ZIP from the repository’s Releases page. Extract it **directly into that folder**, not an extra nested folder. Do not run the utility from a shared Git checkout: keep all user files in a separate local run directory. Verify that it contains the scripts and guide:

```bat
dir /b
copy migration_config.example.json migration_config.json
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip --isolated --require-virtualenv install --no-cache-dir --index-url https://pypi.org/simple -r requirements.txt
py -3.13 -B -m unittest -v test_inventory test_graph_inventory test_migrate_google test_cleanup_google_notes test_reusable
```

Expect **87 tests** and **OK** for this release. The tests are offline, use synthetic data, and don't access either account. The dependency installation contacts PyPI and installs into the local virtual environment only. The utility checks the dedicated folder and known OneDrive roots, but cannot prove that third-party backup software is not monitoring it. Confirm your own backups are not syncing this directory if required. No administrative privileges are needed. The -B switch prevents Python bytecode cache creation for these commands.

### 2. Authorize Microsoft Graph Explorer (personal Microsoft account)

1. Open [Microsoft Graph Explorer](https://developer.microsoft.com/en-us/graph/graph-explorer).
2. Sign in to the personal Microsoft account that owns the Microsoft To Do items. Confirm the account under the profile avatar. You do not need to create a personal app in the Microsoft Entra tenant portal; Graph Explorer is the authorization path used by this utility.
3. Select method **GET**, version **v1.0**, and enter:

   ```text
   https://graph.microsoft.com/v1.0/me/todo/lists
   ```

4. Find the **Modify permissions** tab, or use the avatar's **Consent to permissions** menu. Consent to the delegated **Tasks.Read** permission. Basic sign-in/profile permissions may also be present. Check existing permissions; do not grant or proceed with Files, Mail, Calendar, Tasks.ReadWrite or other unrelated scopes. If broader consent is already present, stop and review it separately rather than granting further access.
5. Run the GET query and confirm **HTTP 200** and the expected list names in your actual account, not sample data.
6. In Graph Explorer, open **Access token** and copy the current token only when the command below requests it. Disable clipboard history/cloud clipboard or verify it cannot expose the token. Never paste the token into a chat, file, command line, screenshot, report, or browser address bar.
7. In the local CMD run:

   ```bat
   py -3.13 -B graph_inventory.py
   ```

   Confirm the account and consent with `y`, paste the token into the hidden prompt, then Enter. A blank display while pasting is intentional. Clear the clipboard afterward. No token is saved by the script. Graph Explorer uses short-lived access tokens; keeping the authorization does not eliminate the need to retrieve a fresh token next time.

The inventory makes GET requests only to the Microsoft Graph To Do endpoints, including paginated lists, tasks, checklist items, linked resources and attachment content. It writes a new folder `inventory_YYYYMMDD_HHMMSS_xxxxxxxx`, with JSONL source records, attachments, summary, HTML report and SHA-256 manifest. Do not edit tasks while the export runs; the API inventory is not an atomic snapshot. If the token expires or a request fails, keep the incomplete archive for investigation and run a fresh inventory with a new token; do not import a partial inventory.

Official reference: [Graph Explorer permissions and features](https://learn.microsoft.com/en-us/graph/graph-explorer/graph-explorer-features), [List To Do lists](https://learn.microsoft.com/en-us/graph/api/todo-list-lists?view=graph-rest-1.0), [List To Do tasks](https://learn.microsoft.com/en-us/graph/api/todotasklist-list-tasks?view=graph-rest-1.0).

### 3. Inspect the inventory and configure the source

Open the printed `inventory.html` and `summary.json`. Inspect `errors.jsonl` (empty is normal). Confirm the counts and scope of the export.

Open the new file `migration_config.json` in Notepad. Replace the example `archive_folder` with the exact directory name printed by the inventory, without a full path. Example (replace the invented timestamp and suffix):

```json
{
  "archive_folder": "inventory_20300101_120000_ab12cd34",
  "accept_attachment_size_warnings": false,
  "cleanup_exclude_list_titles": [],
  "verification_report": ""
}
```

Keep valid JSON and save UTF-8. The default is an empty exclusion list. To protect notes in particular lists, supply the exact source list titles, for example `["Reference projects"]` if that list exists in your own archive. It is applied only to notes cleanup; all lists still import. The exclusions are matched unambiguously by source list title, case-insensitively.

Check archived attachments, even if none:

```bat
py -3.13 -B verify_attachments.py
```

If the inventory reports attachment size warnings, investigate before proceeding. An optional live check uses a fresh Graph Explorer access token:

```bat
py -3.13 -B verify_attachments.py --live
```

Compare downloaded size, hashes, fresh raw and decoded Base64 bytes, and independently open/download the original in Microsoft To Do when available. A matching hash proves the archived bytes have not changed; matching API responses or JPEG end markers do **not** prove all original bytes are present. Preserve separately obtained originals in a separate folder; do not replace archive files or regenerate its hashes. Only when the **sole** inventory errors are reviewed and explicitly accepted attachment size discrepancies, change `accept_attachment_size_warnings` to `true`. Any other errors, missing collections or manifest mismatches stop import. For unrelated errors, correct the problem and create a fresh inventory.

Run offline preview and optional private property review:

```bat
py -3.13 -B migrate_google.py preview
py -3.13 -B manual_review.py
```

No cloud connections are made. Review the preview counts, pilot list, compatibility counts and truncation warnings. The HTML manual-review file contains private data; it is for local use. For a very small source, pilot selection may fall back to the smallest available list rather than a particular list name. The preview reports the selected list's size.

### 4. Authorize Google Tasks (personal Gmail account)

If you already have the ToDo Migration project, enabled Tasks API and desktop OAuth client, select that project and confirm the settings below; you may reuse its original private credential JSON. There is no requirement to revoke your existing app connection. Use a newly created project only when needed.

1. Open [Google Cloud Console](https://console.cloud.google.com/). Sign in to the intended Google account. Click **Select a project → New project**. Name it `ToDo Migration` (or a name of your choice), create, then select it. A project name is not created automatically by this Python package. No free trial or payment setup is part of this guide; stop and review if asked for billing.
2. In the selected project open [Google Tasks API](https://console.cloud.google.com/apis/library/tasks.googleapis.com) and click **Enable** (or confirm it is enabled).
3. Open **Google Auth Platform → Get started** if not configured, or open **Branding**. Enter the app name (e.g., ToDo Migration), select your support email, and continue.
4. In **Audience**, select **External** for a personal Gmail account. Leave publishing status in **Testing** for this personal-use utility, enter your contact email, review and accept the applicable Google terms if you agree, and create the configuration. Under **Audience → Test users → Add users**, add the Gmail address that will receive the tasks. If the project already exists, ensure the actual target Gmail is in the test-user list.
5. In **Data Access → Add or remove scopes**, add only this write scope:

   ```text
   https://www.googleapis.com/auth/tasks
   ```

   It allows Google Tasks management. The read-only scope would not allow migration. Do not add Google Drive, Gmail, Calendar or other scopes.
6. In **Clients → Create client**, choose **Desktop app**, name it `ToDo Migration Desktop`, and create it. Do not choose Web application, API key, or service account.
7. Download the desktop OAuth client JSON. Save it under the exact filename `google_credentials.json` in the new local migration folder. If reusing a previously downloaded desktop client file, copy it from your trusted local source to the new folder. Keep it private; never upload it with the archive or send it to anyone.

   ```bat
   dir google_credentials.json
   .venv\Scripts\python.exe -m pip show google-auth-oauthlib
   ```

When each Google-connected command starts, a browser opens Google's OAuth screen. Select and confirm the intended **empty destination for a new import**, the known app, and Tasks-only permissions. An unverified-app warning can appear for a personal Testing app; proceed only if you can verify this is your own configured app and expected scope. Authenticate via the browser. Confirm the CMD prompt with `y` after authorization. Do not share OAuth URLs or access/refresh tokens. The desktop flow returns to a temporary local loopback address (127.0.0.1). The utility does not create a persistent token file; the Google library may refresh the in-memory session as needed. Authorization is requested again for later commands.

Official references: [Google Tasks Python quickstart](https://developers.google.com/workspace/tasks/quickstart/python), [Configure OAuth consent](https://developers.google.com/workspace/guides/configure-oauth-consent), [OAuth desktop apps](https://developers.google.com/identity/protocols/oauth2/native-app), [Tasks OAuth scopes](https://developers.google.com/workspace/tasks/auth), [OAuth token expiration](https://developers.google.com/identity/protocols/oauth2).

### 5. Run the pilot import

Before allowing writes, make sure the receiving Google Tasks account contains **no non-deleted tasks**, including completed or hidden tasks. Existing empty lists need not be removed; the script records their IDs and will not alter them. Do not edit Google Tasks while the process is running.

By default the importer stops on mismatches in status or sibling order. Earlier live testing revealed these service behaviors, which are reported rather than silently accepted:

- Google may mark originally unchecked subtasks complete when migrating a completed parent.
- Google may return a different or indeterminate ordering of siblings, particularly across active and completed subtasks. Original order is retained locally. The importer does not attempt to move tasks to force the order.

If you explicitly accept those limitations, use the compatibility flags shown in the commands below. Otherwise omit the flags and stop if a mismatch occurs. Other verification checks remain mandatory.

```bat
.venv\Scripts\python.exe -B migrate_google.py pilot --allow-completed-parent-subtasks --allow-order-differences
```

After choosing the correct account and reviewing planned writes, type `IMPORT PILOT` exactly. If preflight fails, do not force the import. Look at the pilot in [Google Tasks](https://tasks.google.com/) (or the Tasks view in Google Calendar). Check titles, hierarchy, active/completed items and notes. Do not edit the pilot yet. Expect a completed pilot and a compatibility report. The pilot list is selected from your own archive.

### 6. Import the remaining lists

After visually accepting the pilot:

```bat
.venv\Scripts\python.exe -B migrate_google.py full --allow-completed-parent-subtasks --allow-order-differences
```

Confirm the account, answer `y` when asked whether the pilot is reviewed, and type `IMPORT ALL REMAINING`.

The importer paces POST requests conservatively, at least 2.1 seconds apart, and checks cumulative records after each list. Large imports can take well over an hour. Keep the PC powered and online; do not edit or delete any lists/tasks, switch the destination account, or run a second instance. If an API error occurs, see step 8. Preserve the append-only `google_migration_journal.jsonl`, including unresolved requests, and the original archive. Do not modify them manually.

### 7. Independently verify the import

```bat
.venv\Scripts\python.exe -B migrate_google.py verify --allow-completed-parent-subtasks --allow-order-differences
```

This makes Tasks GETs only (plus OAuth). Confirm the import is complete: imported list and record counts must equal the preview, completion timestamp differences must be zero, and only consciously accepted status/order exceptions should appear. Review the new `google_compatibility_...` JSON report, including actual exception details. Save the exact report filename from this **verify** command (not from pilot/full or audit-order) for notes cleanup. Verification checks imported records, not every native property Microsoft possesses or actual UI display order.

### 8. Recovery if the process stops

Do not discard the journal, regenerate the archive manifest, edit the Google records, repeat POSTs blindly, or create another run folder as a workaround. Save the STOP message. If a hard crash leaves `google_migration.lock`, first confirm no process is still running and obtain help to assess its journal; only after that review should a stale lock be removed. Graceful exits remove the lock automatically.

- **403 on GET:** Check selected Cloud project, Tasks API enabled, desktop OAuth credentials, test user, account, and Tasks-only scope. Resolve the cause before trying again. Keep your journal.
- **403/429/network failure on POST or unresolved task request:** The response may not establish whether a create succeeded. After resolving access/quota problems, use the reconciliation command:

  ```bat
  .venv\Scripts\python.exe -B migrate_google.py reconcile --allow-completed-parent-subtasks --allow-order-differences
  ```

  It reads Google Tasks twice and checks the exact unique archive marker and known records before proposing a local journal update. Inspect the result; type `RECORD EXISTING TASK` or `RECORD ABSENT TASK` only if the result and your review agree. It does not create or delete anything. A pending list creation cannot be reconciled automatically; stop for manual review. If an absent-task retry is appropriate, resume the original pilot/full mode after reconciliation. A readback cannot eliminate all service consistency risks; stop if uncertain.
- **Sibling order mismatch:** Use a read-only order audit:

  ```bat
  .venv\Scripts\python.exe -B migrate_google.py audit-order --allow-completed-parent-subtasks --allow-order-differences
  ```

  Review differences; restart the original mode with order compatibility only if accepted. Do not manually move tasks during migration.
- **Google list set changed:** Stop, verify account, and investigate. If exactly one fully journaled imported list was accidentally deleted, and no other list/task differences exist, the following checks that both the list and task collection return 404 twice and can record the missing list in the journal:

  ```bat
  .venv\Scripts\python.exe -B migrate_google.py recover-list --allow-completed-parent-subtasks --allow-order-differences
  ```

  Confirm it was genuinely lost and type `RECORD MISSING LIST` only if appropriate. This operation makes no cloud writes. Resume full to re-create it; if the pilot was lost, rerun pilot first and review it again. Recovery is permitted only once per source list. Missing baseline lists, unjournaled items, unexpected records, unresolved list creation, or multiple lost lists require manual investigation.
- **Any other mismatch:** Stop and retain the private archive, reports and journal. Do not broaden the accepted exceptions to silence a verification failure. After cleanup begins, do not resume the initial importer.

### 9. Optional: remove migration metadata from imported notes

This is the same two-phase approach used successfully in the original migration. It retains the original task descriptions in Google and removes generated archive identifiers and property blocks from eligible records. The raw metadata remains local. It reconstructs from the original archived body, not a regex applied to live notes.

**Before beginning, review your exclusion list.** Use `[]` (the default) if no exclusions are wanted, or list exact source titles to protect all notes in those lists. If a configured name is absent or ambiguous, the script stops. Never edit the exclusion configuration after a cleanup snapshot has been created.

Update the `verification_report` field in `migration_config.json` with the exact report from step 7 (with filename only). Keep the other keys unchanged except for setting the intended exclusions. Do not edit any tasks yet.

```bat
.venv\Scripts\python.exe -B cleanup_google_notes.py preview
```

This connects to Google with read operations only and creates a private `google_notes_cleanup_snapshot.json` and preview JSON locally. Check total, eligible, excluded, clean/pending, empty/nonempty final notes, original description overflow and known exceptions. The snapshot must be retained unchanged; it includes private old notes and comparison fields. Even an excluded list's notes must remain unchanged until final verification finishes.

```bat
.venv\Scripts\python.exe -B cleanup_google_notes.py pilot
```

Review the proposed pilot, type `CLEAN PILOT NOTES` when requested, then inspect the results in Google Tasks without editing. If the pilot has no changes required, the script says so.

```bat
.venv\Scripts\python.exe -B cleanup_google_notes.py full
```

Confirm you reviewed the cleaned pilot, and type `CLEAN ALL REMAINING NOTES` when requested. The script uses only notes-field PATCH operations on eligible journaled IDs, checks excluded records and other snapshot fields, and verifies after each group. It checks for concurrent edits and stops rather than overwriting unexpected notes. It cannot guarantee atomicity across thousands of independent cloud requests; no automatic rollback is provided. If interrupted, preserve the snapshot/progress/journal and use cleanup verify; resume the same cleanup mode only when the readback is consistent.

```bat
.venv\Scripts\python.exe -B cleanup_google_notes.py verify
```

Look for **Pending records: 0**, all eligible records clean, excluded records unchanged, and all other snapshotted task/list fields unchanged except service-managed ETag/updated timestamps. Review the new cleanup verify JSON report. Once verified, you can edit your Google Tasks normally, including the excluded list. Do not run cleanup again after manual edits; it is not a synchronization or general notes-management utility.

### 10. Finish and archive

- Use the private manual-review HTML and preview/compatibility reports to identify reminders, recurrence, attachment originals, due times, source metadata and other non-native information to review manually. Do not blindly recreate recurring or completed historical tasks. Google Tasks has no attachment-upload operation in the Tasks API; keep images elsewhere and, if desired, add your own appropriate reference or link manually.
- Preserve the original inventory folder and its hashes, the full migration journal, all compatibility and cleanup reports, the cleanup snapshot and progress log, the config and this release ZIP. Keep your individually downloaded originals separate. The snapshot, inventory, and journal may contain sensitive task information; protect them accordingly.
- Keep `google_credentials.json` private and separate from any archive you plan to share. Never archive or distribute access/refresh tokens or live OAuth authorization URLs. Confirm no automatic backup is copying private files to an unintended location.
- You may retain or revoke your Graph Explorer and Google app connections after migration. This is a security tradeoff: retain only needed scopes and review access periodically. Access tokens are time-limited; Google External/Testing refresh tokens for Tasks normally expire after seven days. This release does not save refresh tokens, so its future commands use fresh browser consent. Keeping the consent connection is not a promise of future uninterrupted authentication. Do not revoke OneDrive or any unrelated Microsoft connection. No service, scheduled task, sync process or background utility is installed by these scripts.
- Future migrations: use the intact ZIP, a fresh run directory, an empty destination, a fresh archive and new config. Do not reuse a journal or cleanup snapshot across runs. Recheck current service API instructions and dependency compatibility.

### Package contents and validation

- `graph_inventory.py` and `inventory.py`: Microsoft-only CLI and GET-only inventory helper.
- `verify_attachments.py`: offline attachment integrity and optional live comparison; no writes.
- `migrate_google.py`: offline preview, pilot/full import, verification, order audit, safe reconciliation and missing-list recovery.
- `cleanup_google_notes.py`: optional preview, pilot/full notes-only cleanup and final verification.
- `manual_review.py`: private offline HTML report for manual property review.
- `migration_config.example.json` and `requirements.txt`: reusable settings and isolated Python dependency.
- `test_inventory.py`, `test_graph_inventory.py`, `test_migrate_google.py`, `test_cleanup_google_notes.py`, `test_reusable.py`: offline test suite.
- `docs/TEST_RESULTS.txt`, `SHA256SUMS.txt` and this guide.

Earlier iterations were exercised on a real migration. This public release candidate has been tested with synthetic/mock data; see [TEST_RESULTS.txt](TEST_RESULTS.txt) for interpreter versions and results. It has **not** been tested against live accounts or on Windows in this build. Run the complete test suite locally on Python 3.13 and repeat the pilot/readback on every future migration. APIs, quotas, permission models, dependencies, and UI labels may change. No software can guarantee that a third-party API exposes every original property or that external services perform no internal changes. The code's explicit network routes and local output paths restrict its intended operations; this is not a system-wide file-integrity audit.
