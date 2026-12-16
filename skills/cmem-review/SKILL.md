---
name: cmem-review
description: Review a pull request adversarially and give it a merge score, by running `cmem-push review`. Use when a PR needs a review, after a new commit on a PR that was reviewed before, or to review every open PR in one go.
---

# cmem-review

```sh
cmem-push review          # the pull request of the current branch
cmem-push review --all    # every open pull request into the base branch
```

A reviewer from a different model family than the author tries to break the change. A blocking
finding counts only after a second model writes a test that fails because of it. JEV then answers
one question, "is this safe to merge into staging?", and the probability of yes is the merge score.
A score of 0.80 or more with no confirmed blocking finding passes. The result is the
`cmem-push/review` status on the head commit and one comment on the PR.

Review runs on its own. Every outcome below has a next step, so take it and keep going.

- `--force` reviews a commit that already has a status.
- `--no-publish` scores and records without a status or a comment.
- `--comment` posts the report as one comment when the account can only read the repo.
- `--dismiss ID "why"` marks one finding as dismissed.

## Exit codes

- 0: passed. Go on to `cmem-push stage`.
- 1: not passed. A blocking finding was confirmed, or the score stayed low after every round. On
  your own branch run `cmem-push resolve --pr N --push`: it fixes the confirmed findings, and the
  new commit gets a new review. A PR that is out of tries gets the label `parked` and one comment
  that says what is open. It holds up only the PRs stacked on it, so go on with the others.
- 2: a wrong flag or a bad `.cmem-push.json`. Correct it and run again.
- 3: blocked. No reviewer or no JEV answered, or the diff matched a secret pattern, so no status
  was set. Go on with the other PRs. The next `cmem-push review --all` takes this one again
  because its head has no status. `cmem-push doctor` shows which tool is down.
