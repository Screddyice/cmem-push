"""The Claude Mem recipe: valid JSON, a config this version accepts, and rules that say what its README says."""
import json
import re
import string

import pytest

from cmem_push import assets, cli, config, paths, recipes
from fakes.install_fakes import only_sandbox_agents  # noqa: F401

FOLDER = assets.ROOT / "recipes" / "claude-mem"
RULES = (".claude/skills/community-sweep/SKILL.md", "docs/merge-rubric.md")  # what makes a repo look like Claude Mem


def raw() -> dict:
    return json.loads((FOLDER / config.FILE).read_text(encoding="utf-8"))


@pytest.fixture
def claude_mem(git_repo):
    """A throwaway repo shaped like Claude Mem: one long-lived branch and its two rule files."""
    git_repo.git("push", "-q", "origin", ":staging")
    git_repo.git("fetch", "-q", "--prune", "origin")
    for name in RULES:
        git_repo.commit(name, "rules\n", f"add {name}")
    return git_repo


@pytest.fixture
def loaded(claude_mem):
    (claude_mem.path / config.FILE).write_text((FOLDER / config.FILE).read_text(encoding="utf-8"))
    return config.load(claude_mem.path)


@pytest.mark.parametrize("recipe", recipes.available(), ids=lambda recipe: recipe.name)
def test_every_recipe_that_ships_has_its_three_files_and_valid_json(recipe):
    assert isinstance(json.loads(recipe.config.read_text(encoding="utf-8")), dict)
    assert len(recipe.about) > 20 and (recipe.match.get("origin") or recipe.match.get("files"))
    readme = (recipe.folder / "README.md").read_text(encoding="utf-8")
    assert readme.startswith("# ") and "assumes" in readme


def test_the_recipe_ships_and_fits_only_a_repo_that_looks_like_claude_mem(claude_mem, tmp_path):
    recipe = recipes.get("claude-mem")
    assert recipes.fits(recipe, claude_mem.path, "someone/claude-mem")
    assert recipes.fits(recipe, claude_mem.path, "Someone/Claude-Mem"), "a fork under any owner"
    assert not recipes.fits(recipe, claude_mem.path, "acme/widget")
    assert not recipes.fits(recipe, tmp_path, "someone/claude-mem"), "the name alone is not enough"


def test_init_copies_it_and_every_command_can_load_it(claude_mem, capsys):
    assert cli.main(["init", "--repo", str(claude_mem.path), "--recipe", "claude-mem", "--no-workflows", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["written"] == [config.FILE] and out["branches"]["model"] == "one"
    assert (claude_mem.path / config.FILE).read_text() == (FOLDER / config.FILE).read_text()
    assert cli.main(["status", "--repo", str(claude_mem.path), "--json"]) == 0


def test_one_branch_squash_merges_no_readme_gate_and_no_promotion_tag(loaded):
    assert loaded.base == loaded.production == "main" and "base" not in raw(), "the base stays detected"
    assert loaded.merge.method == "squash" and loaded.gates.readme is False and loaded.promote.tag == ""
    fields = {name for _, name, _, _ in string.Formatter().parse(loaded.merge.subject) if name}
    assert fields == {"title", "number"} and loaded.merge.subject.endswith("(#{number})")
    assert "release" in loaded.promote.after, "a reminder that the repo's own release skill comes next"


def test_generated_bundles_and_the_changelog_never_land_and_hand_written_files_can(loaded):
    generated = loaded.paths.generated
    for built in ("plugin/scripts/worker-service.cjs", "plugin/scripts/worker-service.cjs.map", "docs/CHANGELOG.md",
                  "plugin/scripts/embedding-host.cjs", "plugin/ui/viewer-bundle.js", "plugin/ui/work-view/a/b.js",
                  "plugin/sqlite/SessionStore.js", "plugin/package.json", "plugin/hooks/hooks-module.js"):
        assert paths.matches(built, generated), built
    for written in ("plugin/scripts/qoder-hook-launcher.cjs", "plugin/scripts/bun-runner.js", "plugin/hooks/hooks.json",
                    "plugin/scripts/version-check.js", "src/services/worker/x.ts", "docs/public/usage.mdx", "package.json"):
        assert not paths.matches(written, generated), written


def test_the_onboarding_silo_is_protected_and_the_hosted_boundary_is_flagged(loaded):
    changed = ["src/npx-cli/install/steps/provider.ts", "src/npx-cli/commands/install.ts", "src/ui/i18n/setup-en.ts",
               "src/services/sync/client/push.ts", "src/shared/cmem-gateway.ts", "src/services/sqlite/SessionStore.ts"]
    found = paths.groups(changed, loaded.paths.generated, loaded.paths.forbidden, loaded.paths.protected, loaded.paths.flagged)
    assert {hit["path"] for hit in found["protected"]} == set(changed[:3])
    assert all(hit["owners"] and "onboarding" in hit["why"] for hit in found["protected"])
    assert {hit["path"] for hit in found["flagged"]} == {changed[1], changed[3], changed[4]}
    assert all("hosted" in hit["why"] for hit in found["flagged"])
    assert loaded.triage.protected_verdict == "SILOED" and loaded.triage.verdicts.SILOED.next == "hold"


def test_the_ten_sweep_verdicts_each_lead_somewhere(loaded):
    verdicts = loaded.triage.verdicts
    assert list(verdicts) == ["MERGE", "MERGE+POSTPLAN", "REWORK", "TRIM", "CONSOLIDATE", "SUPERSEDED", "SILOED",
                              "BOUNDARY", "DECLINE", "SPAM"]
    assert {name: verdict.next for name, verdict in verdicts.items()} == {
        "MERGE": "land", "MERGE+POSTPLAN": "land", "REWORK": "finish", "TRIM": "finish", "CONSOLIDATE": "finish",
        "SUPERSEDED": "close", "SILOED": "hold", "BOUNDARY": "finish", "DECLINE": "close", "SPAM": "close"}
    assert loaded.own_verdicts and loaded.triage["import"] == ".scratch/community/ledger.tsv"
    assert loaded.review.context_files == ["docs/merge-rubric.md", ".claude/skills/community-sweep/SKILL.md"]


def test_the_commands_take_a_baseline_and_the_failure_pattern_reads_buns_output(loaded):
    commands = loaded.commands
    assert "npm run typecheck" in commands.typecheck and "test-lanes.ts fast" in commands.test
    assert "npm run build" in commands.test, "the fast lane loads built bundles, so the build comes first"
    assert commands.baseline is True and commands.lint == commands.e2e == ""
    output = ("(pass) worker > starts [1.20ms]\n(fail) worker > stops cleanly [12.34ms]\n"
              "(fail) search > ranks by date\n  (fail) not at the line start\n 3 fail\n")
    assert [hit[1] for hit in re.compile(commands.failures, re.M).finditer(output)] == [
        "worker > stops cleanly", "search > ranks by date"], "the timing is dropped so two runs compare line for line"
    for part in ("npm run typecheck", "npm run build", "test-lanes.ts fast"):
        assert part in loaded.gate.after_stage


def test_a_dated_claude_model_id_is_caught_where_the_policy_applies(loaded):
    (rule,) = loaded.gates.patterns
    diff = "\n".join(f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n@@ -1 +1,2 @@\n old\n+{line}"
                     for name, line in (("src/npx-cli/commands/setup.ts", "const model = 'claude-haiku-4-5-20251001';"),
                                        ("docs/public/usage.mdx", "Use claude-sonnet-4-5-20250929 here."),
                                        ("src/npx-cli/commands/other.ts", "const model = 'haiku';"),
                                        ("src/services/worker/observer-model-prices.ts", "'claude-haiku-4-5-20251001': 1,"),
                                        ("tests/model.test.ts", "expect(id).not.toBe('claude-haiku-4-5-20251001')")))
    hits = paths.pattern_hits(diff + "\n", loaded.gates.patterns)
    assert [hit["path"] for hit in hits] == ["src/npx-cli/commands/setup.ts", "docs/public/usage.mdx"]
    assert not re.search(rule.pattern, "claude-haiku-4-5") and not re.search(rule.pattern, "claude-mem-2026")


def test_the_database_is_rehearsed_with_the_apps_own_code(loaded):
    database = loaded.database
    assert database.engine == "app" and "CMEM_PUSH_DB" in database.rehearse.open and database.rehearse.setup
    assert database.snapshot == "", "no real database is named: a person sets that on their own machine"
    assert paths.matches("src/services/sqlite/migrations/x.ts", database.watch)
    found = re.search(database.version.pattern, "export const LATEST_SCHEMA_VERSION = 81;\n")
    assert database.version.file == "src/services/sqlite/connection.ts" and found.group(1) == "81"


def test_the_readme_says_what_the_recipe_assumes():
    readme = (FOLDER / "README.md").read_text(encoding="utf-8")
    for said in ("advisory", "squash", "docs/CHANGELOG.md", "onboarding", "hosted", "baseline", "release",
                 "read-only", "never rebased", "`main`"):
        assert said in readme, f"the README does not mention {said}"
    for key in raw():
        assert f"`{key}" in readme, f"the README does not explain the {key} settings"
