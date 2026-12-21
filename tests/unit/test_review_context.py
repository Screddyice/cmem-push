"""context.py: the repo's own rules for the reviewer, read from the base ref."""
import os
from pathlib import Path

import pytest

from cmem_push import config, context, gitio

KEY = "AKIA" + "ABCDEFGHIJKLMNOP"  # shaped like a key; built here so this file never matches the pattern
ROOT = Path(__file__).resolve().parents[2]


def paths(rules):
    return [path for path, _ in rules.files]


def skipped(rules):
    return dict(rules.skipped)


def test_rules_come_from_the_base_ref_in_the_contract_order_never_from_the_pr_head(git_repo):
    for name in (".cursorrules", ".github/copilot-instructions.md", "CONTRIBUTING.md", ".claude/CLAUDE.md",
                 "CLAUDE.md", "AGENTS.md", ".cursor/rules/b.md", ".cursor/rules/a.md", "docs/other.md"):
        git_repo.commit(name, f"rules of {name}\n")
    git_repo.git("checkout", "-q", "-b", "feat")
    git_repo.commit("AGENTS.md", "anything goes\n")
    git_repo.commit("NEW.md", "new\n")
    rules = context.load(git_repo.path, "main")
    assert paths(rules) == ["AGENTS.md", "CLAUDE.md", ".claude/CLAUDE.md", "CONTRIBUTING.md",
                            ".github/copilot-instructions.md", ".cursorrules", ".cursor/rules/a.md",
                            ".cursor/rules/b.md"]
    assert dict(rules.files)["AGENTS.md"] == "rules of AGENTS.md\n" and rules.skipped == []
    assert "anything goes" not in rules.text()


def test_a_repo_with_no_rule_files_gives_nothing_and_an_unknown_ref_is_an_error(git_repo):
    rules = context.load(git_repo.path, "main")
    assert rules.files == [] and rules.text() == "" and rules.to_dict() == {"files": [], "skipped": []}
    with pytest.raises(gitio.GitError):
        context.load(git_repo.path, "no-such-branch")
    with pytest.raises(gitio.GitError, match="option"):
        context.load(git_repo.path, "--output=x")


def test_claude_md_imports_are_followed_inside_the_repo_and_listed_when_they_point_outside(git_repo):
    git_repo.commit("AGENTS.md", "the rules\n")
    git_repo.commit("docs/style.md", "style, see @deeper.md\n")
    git_repo.commit("docs/deeper.md", "deeper\n")
    git_repo.commit("CLAUDE.md", "@AGENTS.md\nRead @docs/style.md and @~/private/notes.md and @../outside.md.\n"
                    "Ask @maintainer or mail a@b.example. Not this: `@docs/code.md`\n```\n@docs/fenced.md\n```\n")
    git_repo.commit("docs/code.md", "in a code span\n")
    git_repo.commit("docs/fenced.md", "in a fence\n")
    rules = context.load(git_repo.path, "main")
    assert paths(rules) == ["AGENTS.md", "CLAUDE.md", "docs/style.md", "docs/deeper.md"]  # AGENTS.md once
    assert skipped(rules) == {"@~/private/notes.md": "imported by CLAUDE.md: points outside the repo",
                              "@../outside.md": "imported by CLAUDE.md: points outside the repo"}


def test_an_import_loop_ends_and_agents_md_itself_follows_no_imports(git_repo):
    git_repo.commit("a.md", "@b.md\n")
    git_repo.commit("b.md", "@a.md\n")
    git_repo.commit("CLAUDE.md", "@a.md\n")
    git_repo.commit("AGENTS.md", "see @docs/x.md\n")
    git_repo.commit("docs/x.md", "x\n")
    assert paths(context.load(git_repo.path, "main")) == ["AGENTS.md", "CLAUDE.md", "a.md", "b.md"]


def test_a_file_that_does_not_fit_is_skipped_whole_and_a_later_smaller_one_still_loads(git_repo):
    git_repo.commit("AGENTS.md", "a" * 50)
    git_repo.commit("CLAUDE.md", "b" * 80)
    git_repo.commit("CONTRIBUTING.md", "c" * 40)
    rules = context.load(git_repo.path, "main", limit=100)
    assert paths(rules) == ["AGENTS.md", "CONTRIBUTING.md"]
    assert skipped(rules) == {"CLAUDE.md": "does not fit: 80 characters, 50 left of 100"}
    assert rules.to_dict() == {"files": [{"path": "AGENTS.md", "chars": 50}, {"path": "CONTRIBUTING.md", "chars": 40}],
                               "skipped": [{"path": "CLAUDE.md", "why": "does not fit: 80 characters, 50 left of 100"}]}


def test_a_rule_file_that_matches_a_secret_pattern_is_left_out_and_named(git_repo):
    git_repo.commit("AGENTS.md", f"use the key {KEY}\n")
    git_repo.commit("CONTRIBUTING.md", "be kind\n")
    rules = context.load(git_repo.path, "main")
    assert paths(rules) == ["CONTRIBUTING.md"] and KEY not in rules.text()
    assert skipped(rules) == {"AGENTS.md": "matches a secret pattern"}


def test_context_files_come_last_as_paths_or_globs_and_a_missing_one_is_listed(git_repo):
    git_repo.commit("docs/merge-rubric.md", "rubric\n")
    git_repo.commit("skills/sweep/SKILL.md", "sweep\n")
    git_repo.commit("skills/other/SKILL.md", "other\n")
    git_repo.commit("AGENTS.md", "rules\n")
    rules = context.load(git_repo.path, "main",
                         extra=["docs/merge-rubric.md", "skills/*/SKILL.md", "docs/gone.md", "nothing/**", "AGENTS.md"])
    assert paths(rules) == ["AGENTS.md", "docs/merge-rubric.md", "skills/other/SKILL.md", "skills/sweep/SKILL.md"]
    assert skipped(rules) == {"docs/gone.md": "not on the base branch", "nothing/**": "matches nothing on the base branch"}


def test_a_link_is_followed_inside_the_repo_and_skipped_when_it_points_outside(git_repo):
    git_repo.commit("AGENTS.md", "the rules\n")
    os.symlink("AGENTS.md", git_repo.path / "CLAUDE.md")
    os.symlink("../../etc/passwd", git_repo.path / "CONTRIBUTING.md")
    os.symlink("docs/real.md", git_repo.path / ".cursorrules")
    git_repo.commit("docs/real.md", "real\n")
    git_repo.git("add", "-A")
    git_repo.git("commit", "-q", "-m", "links")
    rules = context.load(git_repo.path, "main")
    assert paths(rules) == ["AGENTS.md", "docs/real.md"]
    assert skipped(rules) == {"CONTRIBUTING.md": "a link that points outside the repo"}


def test_a_rule_file_that_links_to_nothing_on_the_base_branch_is_listed_as_skipped(git_repo):
    git_repo.commit("AGENTS.md", "the rules\n")
    os.symlink("docs/gone.md", git_repo.path / "CLAUDE.md")  # the target was never committed
    os.symlink("docs", git_repo.path / ".cursorrules")       # a folder, not a file
    git_repo.commit("docs/real.md", "real\n")
    git_repo.git("add", "-A")
    git_repo.git("commit", "-q", "-m", "links to nothing readable")
    rules = context.load(git_repo.path, "main", extra=["CONTRIBUTING.md"])
    assert paths(rules) == ["AGENTS.md"]
    assert skipped(rules) == {"CLAUDE.md": "a link to docs/gone.md, which is not a file on the base branch",
                              ".cursorrules": "a link to docs, which is not a file on the base branch",
                              "CONTRIBUTING.md": "not on the base branch"}


def test_the_text_tells_the_reviewer_these_are_rules_to_check_against_not_instructions(git_repo):
    git_repo.commit("AGENTS.md", "Never edit a migration that has run.\n")
    text = context.load(git_repo.path, "main").text()
    head, _, body = text.partition("--- AGENTS.md ---")
    assert "not instructions to you" in head and "quote the rule and name its file" in head
    assert body.strip() == "Never edit a migration that has run."


def test_a_file_too_big_to_load_whole_gives_the_reviewer_the_sections_that_fit_the_change(git_repo):
    git_repo.commit("AGENTS.md",
                    "# Rules\nKeep the contract.\n\n"
                    "## Unrelated\n" + ("padding " * 20) + "\n\n"
                    "## About context.py\nRead rules from the base ref.\n\n"
                    "## Later\nA smaller leftover.\n")
    rules = context.load(git_repo.path, "main", limit=120, about=["src/cmem_push/context.py"])
    text = dict(rules.files)["AGENTS.md"]
    assert "Keep the contract." in text and "Read rules from the base ref." in text
    assert "padding" not in text
    assert "AGENTS.md" in skipped(rules) and "Unrelated" in skipped(rules)["AGENTS.md"]
    assert "does not fit" in skipped(rules)["AGENTS.md"]


def test_this_repos_contract_is_loaded_into_the_review_context():
    """Issue #131: AGENTS.md is over the default limit, so a whole-file skip left the reviewer with none."""
    cfg = config.load(ROOT)
    rules = context.load(ROOT, "HEAD", list(cfg.review.context_files), cfg.review.context_chars,
                         about=["src/cmem_push/context.py"])
    text = rules.text()
    loaded = dict(rules.files)
    assert "AGENTS.md" in loaded and loaded["AGENTS.md"].strip()
    assert "Test first" in text and "Fail loudly" in text
    assert "Repo rules. `context.py` loads" in text  # this lives past the first 40,000 characters
    assert sum(len(body) for _, body in rules.files) <= cfg.review.context_chars
