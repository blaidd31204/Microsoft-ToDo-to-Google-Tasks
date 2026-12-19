# Security policy

## Supported version

The current public release candidate is v1.0.0-rc.1. No long-term support or response-time commitment is implied. Use the latest reviewed release and verify the migration yourself.

## Authorization and data boundaries

- Microsoft export uses Graph Explorer and delegated `Tasks.Read`. The CLI makes To Do endpoint GET requests only; it does not write to Microsoft tasks or access OneDrive files. Graph Explorer itself can use whatever other permissions you grant. Stop if unwanted or broader permissions are present.
- Google desktop OAuth requests only `https://www.googleapis.com/auth/tasks`. That scope permits managing Google Tasks, beyond the program's intended actions. The importer creates new lists/tasks, checks journaled data and stops on unexpected destination changes. Optional cleanup sends notes-only PATCH requests to eligible imported records; the program does not delete or move task records.
- Access/refresh tokens are not deliberately persisted by the migration scripts. Use the hidden prompt for Graph tokens; never share OAuth URLs, clipboard contents, credentials or screenshots containing secrets.
- Private source exports, separately downloaded attachments, journals, snapshots, config and reports stay in a dedicated local run directory outside the repository. The directory guard is not proof against independent backup or syncing software.
- Hashes verify specific local file bytes, not account identity, the completeness of the service's source data, or the absence of third-party file changes.
- Keep independent backups and review any attachment size warning, order/status exception, authorization prompt, and uncertain write. No rollback across the cloud services is guaranteed.

## Reporting issues

For a suspected security vulnerability, use the repository's **Security → Report a vulnerability** private reporting route if enabled. If it is unavailable, open a minimal public issue asking the maintainers for a private contact method; do not include exploit details or secrets in the public issue.

For an ordinary bug, use the Issues tab with synthetic reproduction data, the version, operating system, Python version, and redacted command mode/error. Never upload real task records, OAuth tokens, credential JSON, attachments, IDs, inventory or cleanup snapshots.

If a credential was exposed, stop the migration, revoke or rotate the affected credential/authorization and review account activity. Removing a file from the current Git tree does not remove it from history, forks or other copies. See [GitHub secret scanning](https://docs.github.com/en/code-security/concepts/secret-security/secret-scanning).

## Maintainer recommendations

Enable private vulnerability reporting, dependency alerts and secret scanning/push protection where available. Review dependency and Actions updates before merging. Keep the test workflow credential-free; do not run live migrations in CI. Do not request that users post account data or tokens.
