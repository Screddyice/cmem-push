# Recipes

A recipe is a ready `.cmem-push.json` for one kind of repo. `cmem-push init --recipe NAME` copies
it into a repo that has no config yet, and `cmem-push init` on its own lists the recipes that fit
the repo it is run in.

Each recipe is a folder here:

| File | What it is |
|---|---|
| `.cmem-push.json` | The config, copied as it is. |
| `README.md` | What the recipe assumes about the repo, and what to check after copying it. |
| `recipe.json` | One line about the recipe, and the `match` block that says which repos it fits. |

```json
{
  "about": "One line a person reads in the list.",
  "match": {
    "origin": ["*/widget"],
    "files": ["Makefile", "docs/rules.md"]
  }
}
```

- `origin` is a list of globs on the repo's `owner/name` on GitHub. One of them has to match.
  Capital letters do not matter.
- `files` is a list of paths inside the repo. All of them have to exist.
- A recipe fits when everything its `match` gives holds. A `match` with nothing in it fits no
  repo, and the recipe can still be asked for by name.

A recipe never replaces a config. In a repo that already has a different `.cmem-push.json`,
`init --recipe` stops with exit 2 and writes nothing. After copying, `init` loads the config the
way every command does. If this version of the tool does not accept it, the file is removed again
and the run exits 3.

`tests/unit/test_init_recipes.py` covers the rules above. Every recipe that ships here also has a
test that loads its config.
