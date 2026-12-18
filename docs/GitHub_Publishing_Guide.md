# Publishing the Microsoft To Do → Google Tasks utility on GitHub

**Suggested first public tag: v1.0.0-rc.1 (pre-release).** This public edition contains source code, generic documentation, synthetic tests, example settings and repository scaffolding. Keep personal migration archives separate.

## 1. Choose the correct ZIP

| File | Purpose |
| --- | --- |
| Microsoft-ToDo-to-Google-Tasks_v1.0.0-rc.1_GitHub.zip | Extract into a fresh Git repository folder. Includes the README, MIT license, CI workflow, issue templates, ignore rules, docs, scripts and tests. |
| ToDoMigration_v1.0.0-rc.1.zip | Standalone end-user distribution. Attach to the GitHub Release; do not commit the ZIP itself into Git source. |

End users extract the distribution directly into a new local run directory, such as `%LOCALAPPDATA%\ToDoMigrationRun-Example01`. The source repository is not a migration working directory.

## 2. Create the repository

1. Sign into [GitHub](https://github.com/) and open [New repository](https://github.com/new).
2. Set repository name to `Microsoft-ToDo-to-Google-Tasks`.
3. Suggested description:

   > A one-time Python utility for migrating Microsoft To Do lists, active and completed tasks, and subtasks to Google Tasks, with local archival, pilot import and verification.

4. Start with **Private** so you can review its contents before publication.
5. Do **not** initialize the empty repository with a README, license or .gitignore: the prepared source package already contains them.
6. Click **Create repository**.

The MIT license uses the generic attribution "Microsoft-ToDo-to-Google-Tasks contributors" to avoid publishing personal identity. Review the copyright line; adjust it to your preferred appropriate copyright holder if desired.

## 3. Upload the source

### Recommended: Git command line

Use Git for Windows and a fresh staging folder, separate from any migration directory. Extract the **GitHub source ZIP** directly into the staging folder. Open CMD there:

```bat
dir /a
git init -b main
git add .
git status --short
git diff --cached --stat
```

Inspect the staged list. It should include .github/workflows/tests.yml, issue templates, .gitignore, .gitattributes, scripts, tests and docs. There must be **no personal credentials, source archives or generated migration reports**. Stop and unstage any inappropriate file. Do not add your original migration working folder.

Git tracks commit author information. Choose the name and email you intend to publish; see [setting a commit email address](https://docs.github.com/en/account-and-profile/how-tos/email-preferences/setting-your-commit-email-address) for the GitHub no-reply address option.

Create and push the first commit:

```bat
git commit -m "Prepare public migration utility release candidate"
git remote add origin https://github.com/YOUR_USERNAME/Microsoft-ToDo-to-Google-Tasks.git
git push -u origin main
```

Replace YOUR_USERNAME and the repository URL with the real repository details. Authenticate using Git/GitHub's supported sign-in mechanism. Never commit a token. If the repository already has commits or the remote is not empty, stop and inspect rather than force pushing.

### Alternative: GitHub web upload

In the empty repository use the upload option and upload the extracted source files, preserving the nested directories. Verify .gitignore, .gitattributes and the .github directory are present; a web upload may omit dotfiles or restructure folders. If uploading folders is difficult, use the Git command-line method. Do not upload the source ZIP instead of its contents.

## 4. Review the project page

- Confirm GitHub renders the README and Mermaid migration flowchart, relative links work, and the MIT license is detected.
- Review the limitations and license attribution, and edit the About description if desired.
- Suggested topics: python, microsoft-to-do, google-tasks, microsoft-graph, google-tasks-api, task-migration, data-migration, oauth2, windows, productivity.
- Keep Issues enabled if you wish to accept feedback. Issue templates request only synthetic or redacted data.
- Check the packaging manifest. If source or docs are edited, regenerate the relevant packaging checksums and release asset. Never modify the original Microsoft archive manifest.
- Enable available security settings such as secret scanning, push protection, dependency graph, Dependabot alerts and private vulnerability reporting.

## 5. Run GitHub Actions tests

1. Open the **Actions** tab. Enable workflows if prompted.
2. Find **Offline Python tests**. The workflow runs on push/pull request to main and can also be started manually.
3. Inspect results for Windows and Ubuntu, both Python 3.13. Expect 87 passing tests in each job.
4. Investigate failures. Local testing was performed on Linux with Python 3.13 and 3.12; hosted Windows execution is still pending.

The workflow uses GitHub's official checkout and setup-python actions pinned to specific commit SHAs, with read-only repository permissions and no real migration credentials. Its tests don't require the live OAuth library or accounts. Review action dependency updates before merging. A green CI check does not replace a live pilot.

## 6. Pre-publication review

- [ ] No real passwords, credentials, OAuth URLs/tokens, account IDs, migration outputs, task data or attachment images are present in the files or Git history.
- [ ] Personal list names and original migration counts are removed; the example cleanup exclusions array is empty.
- [ ] No migration run folder is tracked; .gitignore and .gitattributes are present.
- [ ] README, authorization guide, MIT license and security policy reviewed.
- [ ] Hosted Windows and Ubuntu tests reviewed.
- [ ] The distribution asset corresponds to the source version to be tagged.

If you want a public project, change the repository visibility through Settings after the review. Review and confirm the change. Otherwise, keep it private.

## 7. Publish the release candidate

1. Open **Releases** → **Draft a new release**.
2. Create tag `v1.0.0-rc.1`, targeting the reviewed main commit.
3. Title: **Microsoft To Do to Google Tasks — v1.0.0-rc.1**.
4. Suggested release notes:

   > Initial public release candidate of a one-time Microsoft To Do to Google Tasks migration utility. Includes Graph Explorer inventory, local archive integrity checks, attachment diagnostics, import preview and pilot, resumable journal-based import, explicit compatibility reporting, independent verification, and optional notes-only cleanup with configurable exclusions.
   >
   > Includes the complete authorization and operating guide, MIT license, and offline tests. Local tests passed on Linux with Python 3.13 and 3.12. This public build has not completed a new live Windows migration. Always use an empty receiving Google Tasks account, separate local working directory and verified pilot.
   >
   > Attachments, native recurrence/reminders, sharing and other unsupported properties require local archival or manual handling.

5. Attach **ToDoMigration_v1.0.0-rc.1.zip** as the end-user asset. GitHub separately generates source archives from the tag. Do not attach any personal working archives or the GitHub staging ZIP.
6. Mark **This is a pre-release**, check the tag, notes and asset, and publish when ready.

When hosted tests and representative live Windows validation are satisfactory, publish a reviewed stable release with a fresh tag v1.0.0 and matching distribution. Do not silently replace a tagged version with different code.

## 8. Maintain the repository

Use the changelog and new version tags for updates. Preserve source archive and journal safety guarantees; add tests for behavior changes. Review API and dependency updates. Never request OAuth credentials or real task data in public issues.

Official GitHub references:
- [Repository README](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-readmes)
- [Managing releases](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)
- [Security reporting](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately)
- [Secret scanning](https://docs.github.com/en/code-security/concepts/secret-security/secret-scanning)
