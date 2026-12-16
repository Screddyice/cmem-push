---
name: cmem-resolve
description: Finish a pull request that cannot land as it is, on its own branch, by running `cmem-push resolve`. Use when a PR conflicts with the base, carries generated files, has a `finish` verdict, or failed review with confirmed findings.
---

# cmem-resolve

```sh
cmem-push resolve --pr N            # work in a clean worktree and say what would be pushed
cmem-push resolve --pr N --push     # push the result to the PR's own branch
cmem-push resolve --all --push
cmem-push resolve --all --own      # only branches of this repo, no person's draft
cmem-push resolve --instructions    # agent instruction files that contradict each other
```

It merges the base into the PR head with a merge commit, never a rebase, and restores generated
files from the base. Conflicts and gaps then go through one loop. A model finds the cause. A
model applies the fix and writes the failing test first. A check with no model verifies the
result: no conflict markers, the path gates, and the repo's lint, typecheck and tests. A failed
check runs the loop once more with the failure attached.

`--push` adds commits to the PR's own branch. It never force-pushes and never pushes to the base
or production branch. When maintainers may not edit the branch, the exact changes needed go in
one comment instead. The new head needs CI and a new `cmem-push review`.

## Exit codes

- 0: resolved and verified. With `--push` it is on the PR's branch. Go on to `cmem-push review`.
- 1: the result still failed its checks after every attempt. The PR is recorded `blocked` and
  one comment gives the diagnosis. Nothing broken was pushed. Go on with the other PRs;
  `cmem-push triage` takes this one again when its author pushes or replies.
- 2: a wrong flag or a bad `.cmem-push.json`. Correct it and run again.
- 3: blocked. No model answered, a changed hunk matched a secret pattern, or `--push` ran
  without write access. Nothing was pushed. `cmem-push doctor` shows which tool is down. Go on
  with the other PRs and run resolve again later.
