"""The settings version 2 of the contract adds: defaults, shapes and the values that are refused."""
import json

import pytest

from cmem_push import config


def load(git_repo, data):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps(data))
    return config.load(git_repo.path)


def test_every_version_2_key_has_the_contract_default(git_repo):
    cfg = config.load(git_repo.path)
    assert cfg.merge == {"method": "merge", "subject": ""}
    assert (cfg.commands.typecheck, cfg.commands.baseline, cfg.commands.failures) == ("", False, "")
    assert (cfg.limits.exclude, cfg.limits.piece_bytes, cfg.limits.diff_bytes) == ([], 28000, 35000)
    assert cfg.split == {"pairs": []} and cfg.gates == {"readme": True, "patterns": []}
    assert cfg.paths == {"generated": [], "forbidden": [], "protected": [], "flagged": []}
    assert cfg.gate.after_stage == "" and cfg.stage.retarget is True
    assert cfg.stage.test_parts == 1 and cfg.commands.test_split == ""
    assert (cfg.review.context_files, cfg.review.context_chars, cfg.review.max_heads) == ([], 40000, 4)
    assert (cfg.triage.protected_verdict, cfg.triage["import"]) == ("HOLD", "")
    assert cfg.resolve == {"host": "claude", "max_attempts": 2}
    assert cfg.promote == {"tag": "prod-%Y%m%d-%H%M%S", "after": "", "overlap_ignore": ["README.md"], "hold_on": "any"}
    assert cfg.policy == {"min_cases": 16, "false_alarm_weight": 1.0, "seconds_weight": 0.1,
                          "max_unsafe_pass": 0.1, "max_clean_blocked": 0.25, "max_error_rate": 0.3}
    assert cfg.bench.escape_days == 7
    assert cfg.database.rehearse == {"setup": "", "open": "", "seed": ""}
    assert (cfg.database.snapshot, cfg.database.watch) == ("", [])
    assert cfg.database.version == {"file": "", "pattern": ""}
    assert json.dumps(cfg)


def test_the_five_default_verdicts_apply_when_the_repo_names_none(git_repo):
    cfg = config.load(git_repo.path)
    assert {name: verdict.next for name, verdict in cfg.triage.verdicts.items()} == {
        "MERGE": "land", "REWORK": "finish", "SUPERSEDED": "close", "DECLINE": "close", "HOLD": "hold"}
    assert all(verdict.means for verdict in cfg.triage.verdicts.values())
    assert cfg.own_verdicts is False  # stage gates on triage only when the repo set its own list
    cfg.triage.verdicts.MERGE["next"] = "close"
    assert config.load(git_repo.path).triage.verdicts.MERGE.next == "land"


def test_a_repo_replaces_the_verdict_list(git_repo):
    cfg = load(git_repo, {"triage": {"protected_verdict": "ASK", "verdicts": {
        "SHIP": {"means": "ready", "next": "land"}, "ASK": {"means": "owner decides", "next": "hold"},
        "STOP": {"means": "unsafe", "next": "block"}}}})
    assert list(cfg.triage.verdicts) == ["SHIP", "ASK", "STOP"] and cfg.triage.verdicts.STOP.next == "block"
    assert cfg.own_verdicts is True and cfg.triage.protected_verdict == "ASK"


def test_paths_gates_and_pairs_keep_their_shapes(git_repo):
    cfg = load(git_repo, {
        "paths": {"generated": ["dist/**"], "forbidden": [{"glob": "docs/CHANGELOG.md", "why": "written at release"}],
                  "protected": [{"glob": "onboarding/**", "why": "owner only", "owners": ["octo"]},
                                {"glob": "billing/**", "why": "needs approval", "owners": []}],
                  "flagged": [{"glob": "src/hosted/**", "why": "hosted boundary"}]},
        "gates": {"readme": False, "patterns": [{"name": "dated model id", "pattern": r"model-\d{8}"},
                                                {"name": "todo", "pattern": "TODO", "paths": ["src/**"]}]},
        "split": {"pairs": [{"source": "src/*.ts", "tests": "tests/*.test.ts"}]},
        "limits": {"exclude": ["*.lock"]}})
    assert cfg.paths.generated == ["dist/**"] and cfg.paths.forbidden[0].why == "written at release"
    assert [entry.owners for entry in cfg.paths.protected] == [["octo"], []]
    assert cfg.paths.flagged[0].glob == "src/hosted/**" and cfg.gates.readme is False
    assert [(p.name, p.paths) for p in cfg.gates.patterns] == [("dated model id", []), ("todo", ["src/**"])]
    assert cfg.split.pairs[0].tests == "tests/*.test.ts" and cfg.limits.exclude == ["*.lock"]


def test_the_app_engine_and_the_baseline_load_when_complete(git_repo):
    cfg = load(git_repo, {
        "commands": {"test": "npm test", "baseline": True, "failures": r"^FAIL (\S+)", "typecheck": "tsc --noEmit"},
        "merge": {"method": "squash", "subject": "{title} (#{number})"}, "promote": {"tag": ""},
        "database": {"engine": "app", "rehearse": {"open": "node open.js"}, "snapshot": "~/data/app.db",
                     "version": {"file": "src/db.ts", "pattern": r"SCHEMA_VERSION = (\d+)"}, "watch": ["src/db/**"]}})
    assert (cfg.database.engine, cfg.database.rehearse.open, cfg.database.rehearse.seed) == ("app", "node open.js", "")
    assert (cfg.merge.method, cfg.promote.tag, cfg.commands.baseline) == ("squash", "", True)
    assert load(git_repo, {"database": {"engine": "postgres"}}).database.engine == "postgres"


def test_only_lint_test_and_e2e_are_detected(git_repo):
    """A Makefile target named baseline or typecheck must not become a setting by accident."""
    (git_repo.path / "Makefile").write_text("test:\n\tpytest\ntypecheck:\n\tmypy\nbaseline:\n\ttrue\nfailures:\n\ttrue\n")
    commands = config.load(git_repo.path).commands
    assert (commands.test, commands.typecheck, commands.baseline, commands.failures) == ("make test", "", False, "")

def test_a_generated_or_forbidden_entry_may_be_a_plain_glob(git_repo):
    """The contract: "An entry of paths.generated or paths.forbidden may also be a plain glob string"."""
    cfg = load(git_repo, {"paths": {"generated": ["dist/**", {"glob": "build/**", "why": "built by CI"}],
                                    "forbidden": ["docs/CHANGELOG.md", {"glob": "LICENSE", "why": "legal"}]}})
    assert cfg.paths.generated[0] == "dist/**" and cfg.paths.generated[1].glob == "build/**"
    assert cfg.paths.forbidden[0] == "docs/CHANGELOG.md" and cfg.paths.forbidden[1].why == "legal"

def test_the_failures_pattern_is_kept_as_written_and_only_spaces_is_not_one(git_repo):
    cfg = load(git_repo, {"commands": {"test": " pytest ", "failures": "^FAIL (\\S+) "}})
    assert (cfg.commands.test, cfg.commands.failures) == ("pytest", "^FAIL (\\S+) ")  # a pattern is not trimmed
    assert load(git_repo, {"commands": {"failures": "   "}}).commands.failures == ""
    with pytest.raises(config.ConfigError) as caught:
        load(git_repo, {"commands": {"baseline": True, "failures": "   "}})
    assert '"commands.failures" must be set when "commands.baseline" is true' in str(caught.value)


PATTERN = {"name": "n", "pattern": "x"}


@pytest.mark.parametrize("data, named", [
    ({"merge": {"method": "fast-forward"}}, '"merge.method" must be one of merge, squash, rebase'),
    ({"promote": {"hold_on": "minor"}}, '"promote.hold_on" must be one of any, serious'),
    ({"merge": {"method": 3}}, '"merge.method" must be a string'),
    ({"commands": {"baseline": True}}, '"commands.failures" must be set when "commands.baseline" is true'),
    ({"commands": {"baseline": "yes"}}, '"commands.baseline" must be true or false'),
    ({"commands": {"failures": "FAIL ("}}, '"commands.failures" is not a regular expression'),
    ({"commands": {"failures": "x*"}}, '"commands.failures" must not match an empty line'),
    ({"commands": {"proof": "pytest -q"}}, '"commands.proof" must hold {files}'),
    ({"commands": {"proof": ["pytest"]}}, '"commands.proof" must be a string'),
    ({"limits": {"piece_bytes": 0}}, '"limits.piece_bytes" must be 1 or more'),
    ({"limits": {"exclude": "*.lock"}}, '"limits.exclude" must be a list'),
    ({"split": {"pairs": [["a", "b"]]}}, '"split.pairs[0]" must be an object'),
    ({"split": {"pairs": [{"source": "src/*"}]}}, '"split.pairs[0].tests" must be a string'),
    ({"gates": {"readme": "no"}}, '"gates.readme" must be true or false'),
    ({"gates": {"patterns": [PATTERN, {"name": "bad", "pattern": "("}]}}, '"gates.patterns[1].pattern" is not a regular expression'),
    ({"gates": {"patterns": [{"name": "any", "pattern": "a*"}]}}, '"gates.patterns[0].pattern" must not match an empty line'),
    ({"gates": {"patterns": [{"pattern": "x"}]}}, '"gates.patterns[0].name" must be a string'),
    ({"gates": {"patterns": [{"name": "", "pattern": "x"}]}}, '"gates.patterns[0].name" must not be empty'),
    ({"gates": {"patterns": [{**PATTERN, "paths": "src"}]}}, '"gates.patterns[0].paths" must be a list'),
    ({"gates": {"patterns": [{**PATTERN, "paths": [""]}]}}, '"gates.patterns[0].paths" must be a list of names'),
    ({"gates": {"patterns": {"name": "n"}}}, '"gates.patterns" must be a list'),
    ({"paths": {"generated": [{"why": "built"}]}}, '"paths.generated[0].glob" must be a string'),
    ({"paths": {"generated": ["dist/**", ""]}}, '"paths.generated[1]" must not be empty'),
    ({"paths": {"forbidden": [7]}}, '"paths.forbidden[0]" must be a glob or an object'),
    ({"paths": {"forbidden": ["  "]}}, '"paths.forbidden[0]" must not be empty'),
    ({"paths": {"flagged": ["src/**"]}}, '"paths.flagged[0]" must be an object'),
    ({"paths": {"forbidden": [{"glob": "x"}]}}, '"paths.forbidden[0].why" must be a string'),
    ({"paths": {"flagged": [{"glob": "", "why": "w"}]}}, '"paths.flagged[0].glob" must not be empty'),
    ({"paths": {"protected": [{"glob": "x", "why": "w"}]}}, '"paths.protected[0].owners" must be a list'),
    ({"paths": {"protected": [{"glob": "x", "why": "w", "owners": [""]}]}}, '"paths.protected[0].owners" must be a list of names'),
    ({"review": {"context_chars": -1}}, '"review.context_chars" must be 0 or more'),
    ({"review": {"max_heads": 0}}, '"review.max_heads" must be 1 or more'),
    ({"review": {"max_heads": "4"}}, '"review.max_heads" must be a whole number'),
    ({"review": {"context_files": [3]}}, '"review.context_files" must be a list of names'),
    ({"triage": {"verdicts": {"SHIP": "land"}}}, '"triage.verdicts.SHIP" must be an object'),
    ({"triage": {"verdicts": {"SHIP": {"means": "ok", "next": "merge"}, "HOLD": {"means": "h", "next": "hold"}}}},
     '"triage.verdicts.SHIP.next" must be one of land, finish, close, hold, block'),
    ({"triage": {"verdicts": {"HOLD": {"next": "hold"}}}}, '"triage.verdicts.HOLD.means" must be a string'),
    ({"triage": {"verdicts": {"SHIP": {"means": "ok", "next": "land"}}}}, '"triage.protected_verdict" must be one of SHIP'),
    ({"triage": {"protected_verdict": "WAIT"}}, '"triage.protected_verdict" must be one of MERGE, REWORK'),
    ({"resolve": {"host": "--read-only"}}, '"resolve.host" must be a plain name'),
    ({"resolve": {"max_attempts": 0}}, '"resolve.max_attempts" must be 1 or more'),
    ({"promote": {"tag": "prod %Y"}}, '"promote.tag" must give a tag name git accepts'),
    ({"promote": {"tag": "-d"}}, '"promote.tag" must give a tag name git accepts'),
    ({"promote": {"overlap_ignore": ["./"]}}, '"promote.overlap_ignore" \'./\' is not a glob that names a file'),
    ({"promote": {"overlap_ignore": "README.md"}}, '"promote.overlap_ignore" must be a list'),
    ({"stage": {"retarget": 1}}, '"stage.retarget" must be true or false'),
    ({"stage": {"test_parts": 0}}, '"stage.test_parts" must be 1 or more'),
    ({"stage": {"test_parts": 4}}, '"commands.test_split" must hold {part} and {parts} when "stage.test_parts" is more than 1'),
    ({"stage": {"test_parts": 4}, "commands": {"test_split": "python3 split.py {part}"}},
     '"commands.test_split" must hold {part} and {parts} when "stage.test_parts" is more than 1'),
    ({"policy": {"min_cases": 0}}, '"policy.min_cases" must be 1 or more'),
    ({"policy": {"false_alarm_weight": -0.1}}, '"policy.false_alarm_weight" must be 0 or more'),
    ({"policy": {"max_unsafe_pass": 1.5}}, '"policy.max_unsafe_pass" must be between 0 and 1'),
    ({"policy": {"max_clean_blocked": -1}}, '"policy.max_clean_blocked" must be between 0 and 1'),
    ({"policy": {"max_error_rate": "low"}}, '"policy.max_error_rate" must be a number'),
    ({"bench": {"escape_days": 0}}, '"bench.escape_days" must be 1 or more'),
    ({"database": {"engine": "mysql"}}, '"database.engine" must be one of sqlite, postgres, app'),
    ({"database": {"engine": "app"}}, '"database.rehearse.open" must be set when "database.engine" is app'),
    ({"database": {"rehearse": {"open": ["node"]}}}, '"database.rehearse.open" must be a string'),
    ({"database": {"version": {"file": "v.txt"}}}, '"database.version" needs both "file" and "pattern"'),
    ({"database": {"version": {"file": "v.txt", "pattern": r"v\d+"}}}, '"database.version.pattern" must have one group'),
    ({"database": {"version": {"file": "v.txt", "pattern": "v(\\d+"}}}, '"database.version.pattern" is not a regular expression'),
    ({"database": {"watch": "src/db"}}, '"database.watch" must be a list'),
])
def test_a_bad_version_2_value_is_a_config_error_naming_the_key(git_repo, data, named):
    with pytest.raises(config.ConfigError) as caught:
        load(git_repo, data)
    assert caught.value.exit_code == 2
    assert ".cmem-push.json" in str(caught.value) and named in str(caught.value)


@pytest.mark.parametrize("key", ["false_alarm_weight", "seconds_weight", "max_unsafe_pass", "max_clean_blocked",
                                 "max_error_rate"])
@pytest.mark.parametrize("number", ["NaN", "Infinity"])
def test_a_policy_number_that_is_not_a_real_number_is_refused(git_repo, key, number):
    (git_repo.path / ".cmem-push.json").write_text('{"policy": {"%s": %s}}' % (key, number))
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert f"policy.{key}" in str(caught.value)


def test_the_edges_of_each_range_are_accepted(git_repo):
    cfg = load(git_repo, {"policy": {"min_cases": 1, "false_alarm_weight": 0, "seconds_weight": 0, "max_unsafe_pass": 0,
                                     "max_clean_blocked": 1, "max_error_rate": 1},
                          "limits": {"piece_bytes": 1}, "review": {"context_chars": 0}, "resolve": {"max_attempts": 1},
                          "bench": {"escape_days": 1}, "promote": {"tag": "release/%Y.%m.%d"}})
    assert (cfg.policy.max_clean_blocked, cfg.review.context_chars, cfg.promote.tag) == (1, 0, "release/%Y.%m.%d")


def test_one_load_cannot_change_the_version_2_defaults_of_the_next(git_repo):
    first = config.load(git_repo.path)
    first.paths.forbidden.append({"glob": "x", "why": "y"})
    first.gates.patterns.append({"name": "n", "pattern": "p"})
    first.triage.verdicts["EXTRA"] = {"means": "m", "next": "land"}
    again = config.load(git_repo.path)
    assert again.paths.forbidden == [] and again.gates.patterns == [] and "EXTRA" not in again.triage.verdicts
    data = {"gates": {"patterns": [PATTERN, {"name": "m", "pattern": "y"}]}}
    cfg = load(git_repo, data)
    cfg.gates.patterns[0].paths.append("src/**")
    assert cfg.gates.patterns[1].paths == [] and load(git_repo, data).gates.patterns[0].paths == []
