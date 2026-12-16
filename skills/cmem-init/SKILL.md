---
name: cmem-init
description: Set a repo up for cmem-push by running `cmem-push init`. Use in a repo that has no `.cmem-push.json` yet, to add the workflow files, to start from a recipe, or to see which branch model the repo is in.
---

# cmem-init

Run it in the repo you want to set up:

```sh
cmem-push init                   # detected config, the workflow files, and the recipes that fit
cmem-push init --recipe NAME     # start from a ready config, for example claude-mem
cmem-push init --no-workflows    # the config only
cmem-push init --branches        # one branch or two, and the command that adds staging
```

It writes a `.cmem-push.json` with what it detected (the production branch and the lint, test and
e2e commands; the base is left out so it stays detected) and copies three workflow files into
`.github/workflows/`: `to-staging.yml`, `staging-to-production.yml` and `pr-check.yml`. With the
workflows it sets `stage.ci_account`, so the staging, preflight and size statuses CI sets are
trusted (a review status from CI never is). It never overwrites a file. One that is already there
is left alone and reported. It never creates a branch and never commits. Read what it wrote, then
commit it through a PR with `cmem-push pr`.

Scheduled workflows run from the default branch, so the two schedules start once the files reach
it.

## Exit codes

- 0: the files were written, or they were already there and left alone.
- 1: not used by this command.
- 2: the folder is not a git repo, the recipe name is unknown, a flag is wrong, or the
  `.cmem-push.json` that is already there is not valid. When it cannot tell which repo the
  workflows should fetch the tool from, pass `--tool-repo OWNER/NAME` and `--tool-ref REF`.
- 3: blocked. This install has no templates or recipes, a recipe is not one this version
  accepts (it is removed again), or a file could not be written. Run `cmem-push install` again,
  then init.
