---
name: cmem-doctor
description: Check that the tools cmem-push needs are present and signed in, by running `cmem-push doctor`. Use first on a new machine, and whenever another cmem-push command exits 3 (blocked).
---

# cmem-doctor

```sh
cmem-push doctor
cmem-push doctor --json    # the same as one JSON object
```

It checks `git` and the GitHub CLI, which every command needs, and that `gh` is signed in. It
also reports the tools only some commands need: the Devin CLI, the JEV launcher, the LLM Jury
module and the interpreter that can import it. It does not check the model router
(`CMEM_PUSH_ROUTER`) that `resolve` uses. It works outside a repo and changes nothing.

Each line says whether the tool was found and what it answered. A missing optional tool is
reported and does not fail the check, but `review`, `triage`, `resolve` and `eval` need JEV and
at least one reviewer.

## Exit codes

- 0: git and gh are present and gh is signed in.
- 1: not used by this command.
- 2: a wrong flag. Correct it and run again.
- 3: blocked. A required tool is missing or signed out, or a command's code cannot load.
  Install it or sign in (`gh auth login`), then run `cmem-push doctor` again before any other
  command.
