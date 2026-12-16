"""install, second part: a link to every skill in each agent config folder, and never over someone's own file."""
import json
import os
from pathlib import Path

import pytest

from cmem_push import cli
from fakes.install_fakes import SKILL, land, only_sandbox_agents, tool_repo  # noqa: F401

SKILLS = ("cmem-pr", "cmem-review")


def install(capsys, *args):
    capsys.readouterr()
    code = cli.main(["install", "--channel", "staging", *map(str, args), "--json"])
    return code, json.loads(capsys.readouterr().out)


def channel(name="staging") -> Path:
    return Path(os.environ["CMEM_PUSH_HOME"]) / "channels" / name


def links(out):
    return {a["path"]: a["target"] for a in out["actions"] if a["action"] == "link"}


@pytest.fixture
def agents(sandbox):
    """Two agents on the machine: ~/.claude and ~/.codex. No ~/.cursor."""
    for name in (".claude", ".codex"):
        (sandbox / name).mkdir()
    return sandbox


def test_every_skill_is_linked_into_each_agent_folder_that_exists(tool_repo, agents, capsys):
    code, out = install(capsys, "--source", tool_repo.url)
    assert code == 0 and out["agents"] == [str(agents / ".claude"), str(agents / ".codex")]
    for agent in (".claude", ".codex"):
        for skill in SKILLS:
            link = agents / agent / "skills" / skill
            assert link.is_symlink() and os.readlink(link) == str(channel() / "skills" / skill)
            assert f"name: {skill}" in (link / "SKILL.md").read_text()
    assert len(links(out)) == 4 and out["kept"] == []
    assert not (agents / ".cursor").exists(), "an agent that is not on the machine gets no folder"


def test_a_claude_config_dir_somewhere_else_gets_the_links_too(tool_repo, agents, capsys, tmp_path, monkeypatch):
    team = tmp_path / "team-context"
    team.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(team))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "no-such-codex"))
    monkeypatch.setenv("CMEM_PUSH_AGENT_DIRS", os.pathsep.join([str(agents / ".claude"), str(tmp_path / "more")]))
    (tmp_path / "more").mkdir()
    code, out = install(capsys, "--source", tool_repo.url)
    assert code == 0 and (team / "skills" / "cmem-pr" / "SKILL.md").is_file()
    assert out["agents"] == [str(team), str(agents / ".claude"), str(tmp_path / "more"), str(agents / ".codex")]
    assert out["notes"][0] == f"CODEX_HOME names {tmp_path / 'no-such-codex'}, which is not a folder: skipped"


def test_two_agents_that_share_one_skills_folder_get_one_set_of_links(tool_repo, agents, capsys):
    (agents / ".claude" / "skills").mkdir()
    (agents / ".codex" / "skills").symlink_to(agents / ".claude" / "skills")
    code, out = install(capsys, "--source", tool_repo.url)
    assert code == 0 and out["agents"] == [str(agents / ".claude")] and len(links(out)) == 2


def test_a_file_or_link_someone_else_made_is_never_replaced(tool_repo, agents, capsys):
    theirs = agents / ".claude" / "skills" / "cmem-pr"
    theirs.mkdir(parents=True)
    (theirs / "SKILL.md").write_text("my own skill\n")
    elsewhere = agents / "elsewhere"
    elsewhere.mkdir()
    (agents / ".claude" / "skills" / "cmem-review").symlink_to(elsewhere)
    code, out = install(capsys, "--source", tool_repo.url)
    assert code == 0, "the other folders were still linked"
    assert (theirs / "SKILL.md").read_text() == "my own skill\n" and not theirs.is_symlink()
    assert os.readlink(agents / ".claude" / "skills" / "cmem-review") == str(elsewhere)
    assert [k["path"] for k in out["kept"]] == [str(theirs), str(agents / ".claude" / "skills" / "cmem-review")]
    assert set(links(out)) == {str(agents / ".codex" / "skills" / skill) for skill in SKILLS}
    code, again = install(capsys)  # and it stays theirs on every later run
    assert len(again["kept"]) == 2 and (theirs / "SKILL.md").read_text() == "my own skill\n"


def test_a_second_run_changes_nothing_and_the_list_of_what_was_made_is_kept(tool_repo, agents, capsys):
    install(capsys, "--source", tool_repo.url)
    made = json.loads((Path(os.environ["CMEM_PUSH_HOME"]) / "install.json").read_text())["made"]
    assert made[str(agents / ".claude" / "skills" / "cmem-pr")] == {
        "kind": "link", "channel": "staging", "target": str(channel() / "skills" / "cmem-pr")}
    code, out = install(capsys)
    assert code == 0 and out["actions"] == []


def test_installing_another_channel_points_our_own_links_at_it(tool_repo, agents, capsys):
    install(capsys, "--source", tool_repo.url)
    capsys.readouterr()
    assert cli.main(["install", "--channel", "production", "--source", tool_repo.url]) == 0
    link = agents / ".codex" / "skills" / "cmem-review"
    assert os.readlink(link) == str(channel("production") / "skills" / "cmem-review")


def test_a_folder_found_through_a_variable_is_kept_up_to_date_without_it(tool_repo, agents, capsys, tmp_path,
                                                                            monkeypatch):
    team = tmp_path / "team-context"
    team.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(team))
    install(capsys, "--source", tool_repo.url)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")  # a later run from a shell that does not set it
    capsys.readouterr()
    assert cli.main(["install", "--channel", "production", "--source", tool_repo.url, "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert os.readlink(team / "skills" / "cmem-pr") == str(channel("production") / "skills" / "cmem-pr")
    assert str(team) not in out["agents"] and len(links(out)) == 6


def test_a_skill_that_left_the_channel_loses_its_link_but_a_replaced_link_is_left(tool_repo, agents, capsys):
    install(capsys, "--source", tool_repo.url)
    replaced = agents / ".codex" / "skills" / "cmem-review"
    replaced.unlink()
    replaced.symlink_to(agents)  # the user pointed it somewhere of their own
    tool_repo.git("rm", "-q", "-r", "skills/cmem-review")
    tool_repo.git("commit", "-q", "-m", "drop a skill")
    tool_repo.git("push", "-q", "origin", "HEAD:staging")
    code, out = install(capsys)
    gone = agents / ".claude" / "skills" / "cmem-review"
    assert code == 0 and not gone.is_symlink() and not gone.exists()
    assert [a["path"] for a in out["actions"] if a["action"] == "unlink"] == [str(gone)]
    assert os.readlink(replaced) == str(agents), "it is no longer ours, so it stays"
    assert (agents / ".claude" / "skills" / "cmem-pr").is_symlink()


def test_a_link_the_user_deleted_is_made_again(tool_repo, agents, capsys):
    install(capsys, "--source", tool_repo.url)
    (agents / ".claude" / "skills" / "cmem-pr").unlink()
    code, out = install(capsys)
    assert code == 0 and list(links(out)) == [str(agents / ".claude" / "skills" / "cmem-pr")]


def test_a_dry_run_lists_the_links_and_makes_none(tool_repo, agents, capsys):
    code, out = install(capsys, "--source", tool_repo.url, "--dry-run")
    assert code == 0 and not (agents / ".claude" / "skills").exists()
    assert links(out) == {str(agents / agent / "skills" / "*"): str(channel() / "skills" / "*")
                          for agent in (".claude", ".codex")}, "before the clone the skills are not known by name"
    assert not (Path(os.environ["CMEM_PUSH_HOME"]) / "install.json").exists()
    install(capsys, "--source", tool_repo.url)
    (agents / ".cursor").mkdir()
    code, out = install(capsys, "--dry-run")
    assert set(links(out)) == {str(agents / ".cursor" / "skills" / skill) for skill in SKILLS}
    assert not (agents / ".cursor" / "skills").exists()
    (channel() / "skills" / "cmem-review" / "SKILL.md").unlink()  # a skill that is no longer in the checkout
    code, out = install(capsys, "--dry-run")
    assert {a["path"] for a in out["actions"] if a["action"] == "unlink"} == {
        str(agents / agent / "skills" / "cmem-review") for agent in (".claude", ".codex")}
    assert (agents / ".claude" / "skills" / "cmem-review").is_symlink(), "a dry run removes nothing"
    assert "cmem-review" in (Path(os.environ["CMEM_PUSH_HOME"]) / "install.json").read_text()


def test_a_damaged_list_of_what_was_made_stops_the_install(tool_repo, agents, capsys):
    record = Path(os.environ["CMEM_PUSH_HOME"]) / "install.json"
    record.parent.mkdir(parents=True)
    record.write_text("{not json")
    code, out = install(capsys, "--source", tool_repo.url)
    assert code == 3 and "install.json" in out["error"]
    assert not channel().exists() and not (agents / ".claude" / "skills").exists()


def test_text_output_counts_links_per_agent_folder(tool_repo, agents, capsys):
    assert cli.main(["install", "--channel", "staging", "--source", tool_repo.url]) == 0
    said = capsys.readouterr().out
    assert f"linked 2 skills into {agents / '.claude' / 'skills'}" in said


def test_the_launcher_and_a_skill_of_the_same_name_can_share_a_folder(tool_repo, agents, capsys, monkeypatch):
    land(tool_repo, "staging", "skills/cmem-push/SKILL.md", SKILL.format(name="cmem-push", command="status"))
    skills = agents / ".claude" / "skills"
    shared = skills / "cmem-push"
    monkeypatch.setenv("CMEM_PUSH_BIN", str(skills))
    code, out = install(capsys, "--source", tool_repo.url)
    assert code == 0 and shared.is_file() and not shared.is_symlink(), "the launcher is there, not the link"
    assert [k["path"] for k in out["kept"]] == [str(shared)] and "launcher" in out["kept"][0]["why"]
    assert str(shared) not in links(out), "a link that is not there is not reported as made"
    text = shared.read_text()
    code, out = install(capsys)
    assert code == 0 and out["actions"] == [] and shared.read_text() == text
    monkeypatch.delenv("CMEM_PUSH_BIN")  # the launcher goes somewhere else now, and the old one is still install's
    code, out = install(capsys)
    assert code == 0 and shared.read_text() == text and [k["path"] for k in out["kept"]] == [str(shared)]
    code, out = install(capsys, "--uninstall")
    assert code == 0 and out["kept"] == [] and list(skills.iterdir()) == []


def test_an_agent_folder_that_is_a_link_to_another_goes_through_install_twice_and_uninstall(tool_repo, agents,
                                                                                            capsys):
    (agents / ".codex").rmdir()
    (agents / ".codex").symlink_to(agents / ".claude")
    code, out = install(capsys, "--source", tool_repo.url)
    assert code == 0 and out["agents"] == [str(agents / ".claude")] and len(links(out)) == 2 and out["kept"] == []
    code, out = install(capsys)
    assert code == 0 and out["actions"] == [] and out["kept"] == []
    code, out = install(capsys, "--uninstall")
    assert code == 0 and out["kept"] == [] and list((agents / ".claude" / "skills").iterdir()) == []
    assert (agents / ".codex").is_symlink(), "the folders themselves are the user's"


def test_links_made_under_another_name_of_the_same_folder_stay(tool_repo, agents, capsys, monkeypatch):
    (agents / "team").symlink_to(agents / ".claude")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(agents / "team"))
    install(capsys, "--source", tool_repo.url)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")  # the same folder is found as ~/.claude now
    code, out = install(capsys)
    assert code == 0 and out["actions"] == [] and out["kept"] == []
    assert all((agents / ".claude" / "skills" / skill / "SKILL.md").is_file() for skill in SKILLS)
    code, out = install(capsys, "--uninstall")
    assert code == 0 and out["kept"] == [] and list((agents / ".claude" / "skills").iterdir()) == []


def test_an_agent_folder_that_became_a_link_to_another_keeps_the_links(tool_repo, agents, capsys):
    install(capsys, "--source", tool_repo.url)
    for skill in SKILLS:
        (agents / ".codex" / "skills" / skill).unlink()
    (agents / ".codex" / "skills").rmdir()
    (agents / ".codex" / "skills").symlink_to(agents / ".claude" / "skills")
    for _ in range(2):
        code, out = install(capsys)
        assert code == 0 and out["actions"] == [] and out["kept"] == []
        assert all((agents / ".claude" / "skills" / skill / "SKILL.md").is_file() for skill in SKILLS)
