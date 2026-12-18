# Changelog

Changes are grouped by tagged release. The public package starts at a release candidate so hosted Windows tests and a new live pilot can be reviewed before a stable tag is published.

## [1.0.0-rc.1] — 2026-12-18

### Initial public release candidate

- Unified the previously staged export, import, diagnostic, recovery and notes-cleanup tools into one reusable Windows utility.
- Included API-visible Microsoft lists, active and completed tasks, checklist items, linked resource metadata and attachment archives with hash verification.
- Configured the source archive and cleanup exclusions dynamically; removed personal defaults and historical task counts from public examples and test fixtures.
- Required explicit acceptance for attachment size discrepancies and reported compatibility differences.
- Added pilot/full import modes, conservative request pacing, append-only journaling and complete independent verification.
- Documented and retained reconciliation for uncertain task creates and controlled recovery of one confirmed missing imported list.
- Added opt-in handling for Google completed-parent subtask normalization and sibling ordering differences without automated moves.
- Retained separately verified notes-only cleanup with whole-list exclusions, comparison snapshots and resumable progress.
- Added local manual review for properties that do not map directly.
- Added the README, consolidated authorization/operating guide, MIT license, security policy, ignore rules, consistent line endings and GitHub Actions offline CI workflow.
- Ran the 87 synthetic tests locally; see [test results](docs/TEST_RESULTS.txt). Hosted CI and live Windows validation remain pending.

### Known limitations

- One-time copy to an empty Google Tasks account only; no sync or merge.
- Attachment files, recurrence settings, reminders, sharing membership and some other fields remain local or require manual reconstruction.
- No automated rollback. Uncertain list creation, external edits and other unexpected mismatches require manual review.
- The public release is not intended to resume a migration journal from an older edition.
