"""End to end: the real CLI installs a channel from a throwaway copy of the tool. Nothing leaves the machine."""
import json
import os
import sqlite3
import subprocess

from cmem_push import ledger
from fakes.install_fakes import land, only_sandbox_agents, tool_repo  # noqa: F401


def test_install_update_and_dry_run_through_the_real_cli(run_cli, tool_repo, sandbox):
    home, skills = sandbox / ".cmem-push", sandbox / ".claude" / "skills"
    skills.parent.mkdir()
    code, out, err = run_cli("install", "--channel", "staging", "--source", tool_repo.url, "--dry-run")
    assert code == 0 and "would clone" in out and not (home / "channels").exists() and not skills.exists()

    code, out, err = run_cli("install", "--channel", "staging", "--source", tool_repo.url, "--json")
    answer = json.loads(out)
    assert code == 0, err
    assert answer["ok"] and answer["branch"] == "staging" and "cloned" in err
    assert (skills / "cmem-pr").resolve() == (home / "channels" / "staging" / "skills" / "cmem-pr").resolve()
    assert (skills / "cmem-review" / "SKILL.md").is_file() and "linked 2 skills" in err
    with sqlite3.connect(home / "staging" / "ledger.db") as db:
        assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 0, "the channel's ledger is built, and empty"

    newer = land(tool_repo, "staging")
    code, out, _ = run_cli("install", "--channel", "staging")
    assert code == 0 and f"to {newer[:8]}" in out
    code, out, _ = run_cli("install", "--channel", "staging")
    assert code == 0 and "up to date" in out

    runs = ledger.recent_runs(command="install")  # each run is in the ledger of the code that ran it
    assert [run["outcome"] for run in runs] == ["ok"] * 4
    assert runs[0]["detail"]["channel"] == "staging" and runs[0]["detail"]["sha"] == newer
    assert [step["name"] for step in runs[0]["detail"]["steps"]] == ["checkout", "ledger", "skills", "launcher"]


def test_a_failed_install_is_blocked_and_recorded(run_cli, tool_repo, sandbox):
    mine = sandbox / ".cmem-push" / "channels" / "production" / "keep.txt"
    mine.parent.mkdir(parents=True)
    mine.write_text("mine\n")
    code, out, err = run_cli("install", "--source", tool_repo.url, "--json")
    assert code == 3 and json.loads(out)["ok"] is False and mine.exists()
    assert ledger.last("install")["outcome"] == "blocked"


def test_the_installed_launcher_runs_the_channel_and_uninstall_takes_it_away(run_cli, tool_repo, sandbox, tmp_path):
    home, launcher = sandbox / ".cmem-push", sandbox / ".local" / "bin" / "cmem-push"
    (sandbox / ".claude").mkdir()
    code, out, err = run_cli("install", "--channel", "staging", "--source", tool_repo.url)
    assert code == 0 and f"wrote {launcher}" in out and "is not on your PATH" in out

    trap = tmp_path / "repo-under-review"  # a folder whose files must not be imported in place of the tool's
    (trap / "cmem_push").mkdir(parents=True)
    (trap / "cmem_push" / "__init__.py").write_text("raise SystemExit('loaded the wrong cmem_push')\n")
    (trap / "json.py").write_text("raise SystemExit('loaded the wrong json')\n")
    # The launcher is run as on a machine that lets python write its cache: it must still leave no file in
    # its own checkout, or uninstall would take that cache for someone's work and keep the checkout.
    env = {**{name: value for name, value in os.environ.items() if name != "PYTHONDONTWRITEBYTECODE"},
           "PYTHONPATH": ""}
    ran = subprocess.run([str(launcher), "install", "--channel", "staging", "--dry-run", "--json"], cwd=trap,
                         env=env, capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    assert not list((home / "channels" / "staging").rglob("__pycache__")), "the launcher wrote into its checkout"
    assert json.loads(ran.stdout)["actions"] == [] and "up to date" in ran.stderr
    with sqlite3.connect(home / "staging" / "ledger.db") as db:  # the launcher's runs go to its own channel's ledger
        assert db.execute("SELECT command, outcome FROM runs").fetchall() == [("install", "ok")]

    # Uninstall the way a person would: with the installed launcher, so the code removes its own checkout.
    gone = subprocess.run([str(launcher), "install", "--channel", "staging", "--uninstall", "--json"], cwd=trap,
                          env=env, capture_output=True, text=True, timeout=60)
    assert gone.returncode == 0, gone.stderr
    assert json.loads(gone.stdout)["kept"] == [] and "ledger was kept" in gone.stderr
    assert "could not record" not in gone.stderr, "the run that removes the checkout is still written to the ledger"
    assert not launcher.exists() and not (home / "channels" / "staging").exists()
    assert not (sandbox / ".claude" / "skills" / "cmem-pr").is_symlink()
    with sqlite3.connect(home / "staging" / "ledger.db") as db:
        assert db.execute("SELECT command, outcome FROM runs").fetchall() == [("install", "ok")] * 2
