# Microsoft To Do → Google Tasks

**A one-time, archive-first Python migration utility for Windows.**

Copy Microsoft To Do lists, active and completed tasks, and checklist items to an empty Google Tasks account. Keep a verified local copy of the Microsoft API data and attachments so information that cannot be represented natively in Google Tasks remains available.

[Full setup and migration guide](docs/ToDoMigration_Complete_Guide.md) · [Known limitations](#supported-properties-and-limitations) · [Security](SECURITY.md) · [MIT license](LICENSE)

> [!IMPORTANT]
> **Release candidate v1.0.0-rc.1.** Earlier versions completed a live one-way migration. I have tested this generalized edition and it has passed offline tests; its live Windows/Python 3.13 and GitHub Actions validation is still pending. Use a fresh working folder and an empty receiving Google Tasks account. Run a pilot and verify the results before proceeding with a full migration. This is not a sync service or a tool for merging into an existing task collection.

## How it works

```mermaid
flowchart TD
    MS["Microsoft To Do"]
    A["Local archive<br/>API-visible records &amp; attachment bytes"]
    P["Offline preview<br/>Counts &amp; compatibility"]
    I["Pilot import"]
    G["Google Tasks"]
    V["Independent verification"]
    C["Optional notes cleanup"]
    MS -->|Graph GET only| A
    A --> P
    P --> I
    I -->|Review pilot| G
    A -->|Approved remaining records| G
    G --> V
    V -->|Optional, after success| C
    C -->|Final readback| G
```

This utility never alters the Microsoft source. During import, it only creates new Google lists and tasks; it does not delete, move, or update existing tasks. The optional final cleanup changes only the notes of eligible imported tasks. The OAuth scopes themselves are broader than these program-level restrictions.

### Features

- Personal Microsoft account authorization via Graph Explorer with delegated `Tasks.Read`.
- Google desktop OAuth limited to the Tasks write scope.
- API pagination, completed tasks, empty lists and checklist items.
- A read-only source archive with SHA-256 integrity checks and an optional attachment diagnostic.
- Offline preview, pilot, paced full import and independent verification.
- An append-only migration journal with controlled handling of uncertain task creates and a narrowly scoped missing-list recovery procedure.
- Explicit, reportable compatibility options for completed-parent subtask status and sibling ordering differences.
- Optional notes cleanup with configurable whole-list exclusions.
- Local reports for properties that need manual review.

## Supported properties and limitations

| Microsoft To Do property | Google Tasks result |
| --- | --- |
| Lists | New personal lists; existing empty baseline lists are untouched. Name collisions receive a suffix. |
| Active and completed tasks | Copied; status checked after import. Microsoft statuses other than completed map to active. |
| Checklist items | Copied as subtasks. Google may mark unchecked subtasks complete under completed parents; opt in to this exception only after review. |
| Title and description | Text copied, with HTML converted to text; service length limits may truncate. |
| Due date | Date only; original time and timezone retained locally. |
| Completion time | Representable timestamps copied and checked, subject to API precision. |
| Sibling order | Attempted and verified. An explicit compatibility option can report, rather than reject, differences; no moves are performed. |
| Recurrence, reminder, start time, categories, importance | Archived for manual review; not recreated as native Google properties. |
| Linked resources | API-visible metadata archived. No original Outlook email content or linkage recreated. |
| Attachments | Stored locally with hashes and metadata; not uploaded to Google Tasks. Size mismatches require review. |
| Shared lists | Accessible records copied as personal lists; sharing and membership are not recreated. |
| Other API-visible properties | Retained in the local archive. Temporary import identifiers and properties can be removed from Google notes after verification. |

The utility cannot preserve information the source API does not expose or guarantee that Google supports every Microsoft property. It is not an atomic cross-service snapshot. Do not edit either collection during migration or verification.

## Requirements

- Windows 10/11 with an interactive Command Prompt and Python 3.13.
- A personal Microsoft account with Microsoft To Do and access to [Graph Explorer](https://developer.microsoft.com/en-us/graph/graph-explorer).
- A personal Google account with an empty Google Tasks collection, plus a Google Cloud project with the Tasks API and desktop OAuth client configured.
- Internet access for authorization, dependency installation and cloud operations.
- A dedicated local working folder outside known OneDrive roots. Confirm that other backup/sync software is not copying private migration data unexpectedly.

Organization-managed accounts, other operating systems, and general two-way synchronization are outside the supported scope of this release.

## Get started

1. Obtain the distribution ZIP from the repository's **Releases** section (or build/stage the files from this repository).
2. Create a unique run directory, directly under `%LOCALAPPDATA%`. Use a normal **CMD** window.

   ```bat
   py -3.13 --version
   mkdir "%LOCALAPPDATA%\ToDoMigrationRun-Example01"
   cd /d "%LOCALAPPDATA%\ToDoMigrationRun-Example01"
   ```

3. Extract the release files directly into that folder. Do not put real task archives or credentials in a Git working tree. Initialize configuration and dependencies:

   ```bat
   copy migration_config.example.json migration_config.json
   py -3.13 -m venv .venv
   .venv\Scripts\python.exe -m pip --isolated --require-virtualenv install --no-cache-dir --index-url https://pypi.org/simple -r requirements.txt
   py -3.13 -B -m unittest -v test_inventory test_graph_inventory test_migrate_google test_cleanup_google_notes test_reusable
   ```

4. Follow the [complete authorization and migration guide](docs/ToDoMigration_Complete_Guide.md) to set up Graph Explorer and Google desktop OAuth. Do not publish credentials, tokens, live reports or task data. Make a source inventory and configure its directory name before previewing:

   ```bat
   py -3.13 -B graph_inventory.py
   py -3.13 -B verify_attachments.py
   py -3.13 -B migrate_google.py preview
   ```

5. After reviewing the inventory, configuring the Google client and ensuring the destination is empty, run the pilot and inspect it. The default is strict validation:

   ```bat
   .venv\Scripts\python.exe -B migrate_google.py pilot
   ```

   If the service normalizes unchecked children of completed parents or returns a different sibling order, read the guide and consciously decide whether to use `--allow-completed-parent-subtasks` and/or `--allow-order-differences`. Do not force past unexpected mismatches.

6. After the pilot passes and is reviewed, use the same accepted compatibility options, if any, for `full` and `verify`:

   ```bat
   .venv\Scripts\python.exe -B migrate_google.py full
   .venv\Scripts\python.exe -B migrate_google.py verify
   ```

7. If desired, run the optional notes cleanup **only after independent verification** and after setting the verification report filename in `migration_config.json`. The example exclusion list is empty; list titles can be specified to protect every note in those lists. See the guide before invoking cleanup.

   ```bat
   .venv\Scripts\python.exe -B cleanup_google_notes.py preview
   .venv\Scripts\python.exe -B cleanup_google_notes.py pilot
   .venv\Scripts\python.exe -B cleanup_google_notes.py full
   .venv\Scripts\python.exe -B cleanup_google_notes.py verify
   ```

If the process stops unexpectedly, retain the archive and journal. **Do not rerun blind writes, discard the journal or manually edit imported tasks.** Follow the recovery steps in the guide.

## Test and verify

The standard-library test suite uses synthetic fixtures and mock APIs, does not require real OAuth credentials, and is designed not to read or modify any actual accounts. Run it from this repository or the extracted distribution:

```bat
python -B -m unittest -v test_inventory test_graph_inventory test_migrate_google test_cleanup_google_notes test_reusable
```

See [local offline test results](docs/TEST_RESULTS.txt). A GitHub Actions workflow is included for Python 3.13 on Windows and Ubuntu, with read-only repository permissions and no migration credentials. Its hosted runs will be available after publication. A passing CI run does not replace a reviewed pilot or live readback.

The distribution includes `SHA256SUMS.txt`, a packaging-time manifest for the distributed files. It is separate from the private source inventory manifest. If you modify source or docs, regenerate the distribution manifest; keep the source archive manifest unchanged. LF line endings are maintained by `.gitattributes` because the Graph inventory wrapper checks the exact helper bytes.

## Repository map

| File | Role |
| --- | --- |
| `graph_inventory.py` / `inventory.py` | Interactive Microsoft GET-only export and inventory helper. |
| `verify_attachments.py` | Offline attachment checks; optional live Graph comparison. |
| `migrate_google.py` | Preview, pilot, full import, verify, audit and controlled recovery. |
| `cleanup_google_notes.py` | Notes-only cleanup, exclusion handling and verification. |
| `manual_review.py` | Offline report of original properties for manual attention. |
| `migration_config.example.json` | Public, non-secret example settings; copy locally. |
| `requirements.txt` | Version-pinned OAuth dependency. |
| `test_*.py` | Offline automated tests. |
| [Full guide](docs/ToDoMigration_Complete_Guide.md) | Setup, permissions, operations and recovery. |
| [Change log](CHANGELOG.md) | Release history. |
| [Security policy](SECURITY.md) | Safe data handling and vulnerability reporting. |

## Support and contributions

Open an issue for a reproducible defect or a feature request. Include the release version, Python version, OS, command mode (not secrets) and a redacted error description. Demonstrate problems with synthetic test accounts and fixtures, never actual task data. For security concerns use the private reporting instructions in [SECURITY.md](SECURITY.md). Contributions should retain the read-only Microsoft boundary and explicit Google write preconditions, and include tests.

## License and disclaimer

This project is distributed under the [MIT license](LICENSE). It is an independent community utility and is not affiliated with or endorsed by Microsoft or Google. The software is provided as-is; review the code and permissions, keep independent backups, and verify your migration. APIs and service behavior may change.
