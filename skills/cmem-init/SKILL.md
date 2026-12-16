---
name: cmem-init
description: Set a repo up for cmem-push by running `cmem-push init`. Use in a repo that has no `.cmem-push.json` yet, to add the workflow files, to start from a recipe, or to see which branch model the repo is in.
---

# cmem-init

Run it in the repo you want to set up:

```sh
cmem-push init                   # detected config, the workflow files, and the recipes that fit
cmem-push init --recipe NAME     # start from a ready config, for example claude-mem
cmem-push init --branches        # one branch or two, and the command that adds staging
```

It writes a `.cmem-push.json` with what it detected (base and production branch, the lint, test
and e2e commands) and copies three workflow files into `.github/workflows/`: `to-staging.yml`,
`staging-to-production.yml` and `pr-check.yml`. It never overwrites a file. One that is already
there is left alone and reported. It never creates a branch and never commits. Read what it wrote,
then commit it through a PR with `cmem-push pr`.

Scheduled workflows run from the default branch, so the two schedules start once the files reach
it.

## Exit codes

- 0: the files were written, or they were already there and left alone.
- 1: not used by this command.
- 2: an unknown recipe name, a wrong flag, or a `.cmem-push.json` that is already there and is
  not valid. Correct it and run again.
- 3: blocked. The folder is not a git repo, or this install has no templates or recipes. Run
  `cmem-push install` again, then init.
