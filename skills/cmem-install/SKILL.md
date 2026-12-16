---
name: cmem-install
description: Install, update or remove cmem-push for this user by running `cmem-push install`. Use to set the tool up on a machine, to switch between the staging and production channels, or to pick up a new version.
---

# cmem-install

```sh
cmem-push install --dry-run             # say what would change and change nothing
cmem-push install                       # the production channel, the default
cmem-push install --channel staging
cmem-push install --channel staging --uninstall
cmem-push install --schedule            # review this repo's open PRs every hour
cmem-push install --unschedule          # turn that off
```

It keeps a checkout of the channel's branch in `~/.cmem-push/channels/<channel>` and moves it only
by fast-forward. It links every skill into each agent config folder on the machine, writes a
`cmem-push` launcher into `~/.local/bin`, and builds that channel's ledger. On a first install
from a checkout, run it as `PYTHONPATH=src python3 -m cmem_push install`.

It never replaces a file or link it did not make. A skill of your own with the same name stays
and is reported as kept. `--uninstall` turns that channel's schedules off, removes only what
install made, and keeps the ledger.

`--schedule` is only for when hourly reviews were asked for: each run can spend model credits. With
`--dry-run` it says whether the schedule is on. `--repo PATH` names another repo. `--unschedule`
also stops a run that is going.

- `--source URL-or-path` names where to clone from. The default is where this code came from.
- `CMEM_PUSH_BIN` names another folder for the launcher.
- `CMEM_PUSH_AGENT_DIRS` names more agent config folders, separated like `PATH`.

## Exit codes

- 0: installed, updated, already up to date, or uninstalled. Anything kept is listed.
- 1: an uninstall kept the checkout because it holds work that is not at its source. Push or
  move that work, then run `cmem-push install --uninstall` again.
- 2: a wrong flag, or a source that is not this tool. Correct `--source` and run again.
- 3: blocked. Something of yours is in the way (a file where the launcher goes, a folder where
  the checkout goes, commits of your own in the checkout) or git failed. Nothing was
  overwritten. Move it away, or set `CMEM_PUSH_BIN`, and run again. A schedule needs macOS or
  Linux and write access to the repo.
