---
name: cmem-review
description: Review a pull request adversarially and give it a merge score, by running `cmem-push review`. Use when a PR needs a review, after a new commit on a PR that was reviewed before, or to review every open PR in one go.
---

# cmem-review

```sh
cmem-push review          # the pull request of the current branch
cmem-push review --all    # every open pull request into the base branch (and into production)
```

A reviewer from a different model family than the author tries to break the change. Each blocking
finding is put to a second model, which tries to write a test that fails because of it; a finding
it disproves does not block, and one it cannot settle still does. JEV then answers one question,
"is this safe to merge into staging?", and the probability of yes is the merge score (through
`review.calibration` when that is set). A score of 0.80 or more with no blocking finding left
passes. The result is the `cmem-push/review` status on the head commit and one comment on the PR.
A PR of ours over the size limit is split by `cmem-push pr --split` instead.

Review runs on its own. Every outcome below has a next step, so take it and keep going.

- `--force` reviews a commit that already has a status.
- `--no-publish` scores and records without a status or a comment.
- `--comment` posts the report as one comment when the account can only read the repo.
- `--dismiss ID "why"` marks one finding as dismissed.

## Exit codes

- 0: passed. Go on to `cmem-push stage`.
- 1: not passed. A blocking finding stands, the score stayed low after every round, or the diff
  matched a secret pattern and went to no model. On your own branch run
  `cmem-push resolve --pr N --push`: it fixes the confirmed findings, and the new commit gets a
  new review. A PR that is out of tries gets the label `parked` and one comment
  that says what is open. It holds up only the PRs stacked on it, so go on with the others.
- 2: a wrong flag or a bad `.cmem-push.json`. Correct it and run again.
- 3: blocked. No reviewer or no JEV answered, so no status was set. Go on with the other PRs.
  The next `cmem-push review --all` takes this one again because its head has no status.
  `cmem-push doctor` shows which tool is down.
