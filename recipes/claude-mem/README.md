# Claude Mem recipe

A ready `.cmem-push.json` for [Claude Mem](https://github.com/thedotmack/claude-mem) and its forks.

```sh
cmem-push init --recipe claude-mem --no-workflows
```

The values were read from Claude Mem's `main` on 2026-12-15 (commit `780b74977`): its
`community-sweep` skill, `docs/merge-rubric.md`, `.claude/CLAUDE.md`, `package.json` and CI
workflow. The rules themselves are not copied here. The commands load them from the repo each time
they run.

## What it assumes

- One long-lived branch, `main`, which marketplace installs follow. The base is left to detection,
  so today a pull request's head plays the part of staging. If the repo gains a `staging` branch,
  the same file works with two branches.
- You may not have write access. Most contributors can read the upstream repo and not write to it.
  Without write access every command runs in advisory mode: it reads, checks, scores and reports,
  and changes nothing on GitHub. That is why the command above leaves the workflow files out.
- Bun and npm are installed. Claude Mem's CI pins Bun 1.4.4, and another version can fail tests
  that CI passes.
- Pull requests are squash-merged. A contributor's branch is never rebased or force-pushed, and
  the contributor stays the author of what lands.
- Releases stay with the repo's own `release`, `version-bump` and `childhood` skills. Nothing here
  bumps a version or publishes a package.

## What it sets

| Setting | Value | Why |
|---|---|---|
| `production` | `main` | The one long-lived branch. |
| `merge.method`, `merge.subject` | squash, `{title} (#{number})` | The repo's squash title is the pull request title with its number. |
| `commands.typecheck`, `commands.test` | `npm run typecheck`; `npm run build`, then the fast test lane | Each starts with `bun install`, because it runs in a clean worktree. The fast lane loads built bundles, so the build comes first. There is no lint or e2e command. |
| `commands.baseline`, `commands.failures` | on; Bun's `(fail)` lines without the timing | A test that also fails on `main` is not the pull request's failure. |
| `gates.readme` | off | Claude Mem does not ask every pull request for a README change. |
| `gates.patterns` | dated Claude model IDs | The repo's model policy: use the `haiku`, `sonnet` and `opus` aliases. Checked in the installer, the docs and the README only. |
| `paths.generated` | the built bundles under `plugin/`, and `docs/CHANGELOG.md` | Built output and the changelog never land from a pull request. |
| `paths.protected` | the onboarding files, owner `thedotmack` | The owner maintains onboarding in-house. A pull request that touches it gets `triage.protected_verdict`, which is `SILOED`. |
| `paths.flagged` | sync, gateway and sign-in files | The hosted-service boundary. The reviewer is told which rule applies. |
| `review.context_files` | the merge rubric and the sweep skill | The repo's own rules, read from the base branch. |
| `triage.verdicts`, `triage.import` | the sweep's ten verdicts; `.scratch/community/ledger.tsv` | One verdict per pull request, each with what happens next. The sweep's ledger is read so nothing that is done is redone. It is never written. |
| `database` | the `app` engine | Migrations are code that runs when the worker opens a database. The rehearsal opens one with `SessionStore` from each checkout. `database.version` reads `LATEST_SCHEMA_VERSION`. |
| `gate.after_stage` | typecheck, build, fast lane | The sweep's end-of-run check. |
| `promote.tag`, `promote.after` | no tag; a reminder | With one branch there is nothing to promote, and tags belong to the release skill. |

## Check it against the real repo

These four are read-only. Run them in a Claude Mem checkout before trusting the recipe there:

```sh
cmem-push triage
cmem-push review --no-publish
cmem-push preflight
cmem-push stage --dry-run
```

## Known limits

- `paths.generated` names each bundle in `plugin/scripts/`, because that folder also holds
  hand-written files such as `qoder-hook-launcher.cjs`. When the build gains a bundle, add it.
- `gate.after_stage` is one command line, so it cannot compare the fast lane with the baseline. A
  test that already fails on `main` fails this gate too.
- The model ID gate leaves out the price table, the settings migration list and the tests, where a
  dated ID is correct.
- `database.snapshot` is empty, so no real database is opened. To rehearse on a copy of your own,
  set it to that file's path on your machine. `database.rehearse.open` relies on `SessionStore`
  running the whole migration chain when it is constructed.
- `SPAM` stands for the sweep's `SPAM` and `EMPTY`.
- The sweep also answers issues, keeps a contributor roster and writes the thank-you comments.
  Those stay with the sweep skill.
