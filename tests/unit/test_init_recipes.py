"""init --recipe: start from a ready config for one kind of repo, and the list of recipes that fit a repo."""
import json
import shutil

import pytest

from cmem_push import assets, cli, config
from fakes.install_fakes import only_sandbox_agents  # noqa: F401

READY = '{\n  "production": "main",\n  "merge": {"method": "squash"},\n  "gates": {"readme": false}\n}\n'


def init(capsys, repo, *args):
    capsys.readouterr()
    code = cli.main(["init", "--repo", str(repo.path), *args, "--json"])
    return code, json.loads(capsys.readouterr().out)


def files(repo) -> set[str]:
    return set(repo.git("status", "--porcelain", "--untracked-files=all").replace("?? ", "").split())


class Shelf:
    """A throwaway copy of the tool's recipes folder."""

    def __init__(self, root):
        self.root = root

    def add(self, name, config_text=READY, raw=None, **recipe):
        folder = self.root / "recipes" / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / config.FILE).write_text(config_text)
        (folder / "recipe.json").write_text(raw if raw is not None else json.dumps(recipe))
        return folder


@pytest.fixture
def shelf(tmp_path, monkeypatch):
    """Two recipes: widget fits acme/widget once it has a Makefile; other fits nothing here."""
    shutil.copytree(assets.ROOT / "templates", tmp_path / "templates")
    monkeypatch.setattr(assets, "ROOT", tmp_path)
    shelf = Shelf(tmp_path)
    shelf.add("widget", about="Widgets that build with make.", match={"origin": ["ACME/wid*"], "files": ["Makefile"]})
    shelf.add("other", about="Someone else's repo.", match={"origin": ["elsewhere/*"]})
    (tmp_path / "recipes" / "README.md").write_text("not a recipe\n")
    return shelf


def test_a_recipe_is_copied_as_it_is_and_the_tool_accepts_it(git_repo, shelf, capsys):
    code, out = init(capsys, git_repo, "--recipe", "widget", "--no-workflows")
    assert code == 0 and out["recipe"] == "widget" and out["written"] == [".cmem-push.json"]
    assert (git_repo.path / ".cmem-push.json").read_text() == READY, "byte for byte, comments in the JSON's layout kept"
    assert out["config"] == json.loads(READY) and out["recipes"] == []
    assert config.load(git_repo.path).merge.method == "squash"
    (git_repo.path / ".cmem-push.json").unlink()
    assert cli.main(["init", "--repo", str(git_repo.path), "--recipe", "widget", "--no-workflows"]) == 0
    said = capsys.readouterr().out
    assert "started from the widget recipe" in said and str(shelf.root / "recipes" / "widget" / "README.md") in said


def test_a_recipe_comes_with_the_workflows_unless_told_otherwise(git_repo, shelf, capsys):
    code, out = init(capsys, git_repo, "--recipe", "widget", "--tool-repo", "acme/cmem-push", "--tool-ref", "main")
    assert code == 0 and len(out["written"]) == 4 and ".github/workflows/to-staging.yml" in out["written"]


def test_a_recipe_never_replaces_a_config_that_is_already_there(git_repo, shelf, capsys):
    (git_repo.path / ".cmem-push.json").write_text('{"production": "main"}\n')
    code, out = init(capsys, git_repo, "--recipe", "widget", "--tool-repo", "acme/cmem-push", "--tool-ref", "main")
    assert code == 2 and "already has" in out["error"] and "widget" in out["error"]
    assert (git_repo.path / ".cmem-push.json").read_text() == '{"production": "main"}\n'
    assert files(git_repo) == {".cmem-push.json"}, "and nothing else was written for a recipe that was not applied"


def test_a_repo_that_already_holds_the_recipe_is_left_as_it_is(git_repo, shelf, capsys):
    (git_repo.path / ".cmem-push.json").write_text(READY)
    code, out = init(capsys, git_repo, "--recipe", "widget", "--no-workflows")
    assert code == 0 and out["written"] == [] and out["kept"][0]["path"] == ".cmem-push.json" and out["recipe"] == "widget"


def test_an_unknown_recipe_is_a_usage_error_that_names_the_ones_there_are(git_repo, shelf, capsys):
    code, out = init(capsys, git_repo, "--recipe", "wigdet")
    assert code == 2 and "other, widget" in out["error"] and files(git_repo) == set()


def test_init_alone_lists_only_the_recipes_whose_match_fits(git_repo, shelf, capsys):
    code, out = init(capsys, git_repo, "--no-workflows")
    assert code == 0 and out["recipes"] == [], "the origin fits widget, but the repo has no Makefile yet"
    (git_repo.path / ".cmem-push.json").unlink()
    git_repo.commit("Makefile", "test:\n\ttrue\n", "a makefile")
    code, out = init(capsys, git_repo, "--no-workflows")
    assert code == 0 and out["recipes"] == [{"name": "widget", "about": "Widgets that build with make."}]
    assert out["recipe"] is None and out["config"]["commands"] == {"test": "make test"}, "it still writes what it detected"
    capsys.readouterr()
    assert cli.main(["init", "--repo", str(git_repo.path), "--no-workflows"]) == 0
    assert "cmem-push init --recipe widget" in capsys.readouterr().out


@pytest.mark.parametrize("match", ({}, {"origin": []}, {"files": []}))
def test_a_recipe_with_an_empty_match_fits_nothing(match, git_repo, shelf, capsys):
    shelf.add("anything", about="No match block.", match=match)
    code, out = init(capsys, git_repo, "--no-workflows")
    assert code == 0 and out["recipes"] == []
    code, out = init(capsys, git_repo, "--recipe", "anything", "--no-workflows")
    assert code == 2, "the detected config is there now; and before that the recipe could still be asked for by name"


@pytest.mark.parametrize("raw", ('{"match": {"origin": "acme/*"}}', '{"match": {"branch": ["main"]}}', "{not json",
                                 '{"match": {"files": ["../outside"]}}', '{"match": {"files": ["/etc/passwd"]}}',
                                 '{"match": ["acme/*"]}', '["a list"]'))
def test_a_broken_recipe_blocks_the_run_and_is_named(raw, git_repo, shelf, capsys):
    shelf.add("bent", raw=raw)
    code, out = init(capsys, git_repo, "--no-workflows")
    assert code == 3 and "bent" in out["error"] and files(git_repo) == set()


def test_a_recipe_folder_without_a_config_is_broken_too(git_repo, shelf, capsys):
    (shelf.add("empty", match={"origin": ["acme/*"]}) / config.FILE).unlink()
    code, out = init(capsys, git_repo, "--recipe", "widget", "--no-workflows")
    assert code == 3 and "empty" in out["error"] and files(git_repo) == set()


def test_a_recipe_this_version_does_not_accept_is_taken_back_out(git_repo, shelf, capsys):
    shelf.add("stale", config_text='{"review": {"threshold": 7}}\n', match={"origin": ["acme/*"]})
    code, out = init(capsys, git_repo, "--recipe", "stale", "--tool-repo", "acme/cmem-push", "--tool-ref", "main")
    assert code == 3 and "review.threshold" in out["error"] and "stale" in out["error"]
    assert files(git_repo) == set(), "the file it wrote is removed again, and no workflow was written"
