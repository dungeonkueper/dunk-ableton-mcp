"""End-to-end tests for install.py against a local git repository.

Everything runs in tmp_path: a fake HOME with an Ableton User Library, a
local "remote" repo with two branches and a PR ref, and no network.
"""

import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("dunk_install", ROOT / "install.py")
inst = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inst)


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=str(cwd), check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def commit_version(repo, version):
    (repo / "AbletonMCP_Remote_Script").mkdir(exist_ok=True)
    (repo / "MCP_Server").mkdir(exist_ok=True)
    (repo / "AbletonMCP_Remote_Script" / "__init__.py").write_text(f'SCRIPT_VERSION = "{version}"\n')
    (repo / "MCP_Server" / "remote_script_install.py").write_text(f'EXPECTED_REMOTE_SCRIPT_VERSION = "{version}"\n')
    (repo / "pyproject.toml").write_text(f'[project]\nname = "x"\nversion = "{version}"\n')
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", version)


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    library = home / "Music" / "Ableton" / "User Library"
    library.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("DUNK_MCP_HOME", str(home / ".dunk-ableton-mcp"))
    monkeypatch.setenv("GIT_AUTHOR_NAME", "t")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@example.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "t")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@example.invalid")
    # never talk to a real Live instance
    monkeypatch.setattr(inst, "ABLETON_PORT", _free_port())

    repo = tmp_path / "remote"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    commit_version(repo, "1.8.0")
    git(repo, "checkout", "-q", "-b", "v2.0")
    commit_version(repo, "2.0.0")
    git(repo, "update-ref", "refs/pull/3/head", "v2.0")
    git(repo, "checkout", "-q", "main")
    git(repo, "tag", "-a", "v1.8.0", "-m", "release")

    def run(*args):
        return inst.main(["--repo", str(repo), "--yes", "--no-sync", *args])

    return type("Env", (), {
        "home": home,
        "dunk": home / ".dunk-ableton-mcp",
        "rs": library / "Remote Scripts",
        "repo": repo,
        "run": staticmethod(run),
    })


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def script_version(env):
    text = (env.rs / "AbletonMCP" / "__init__.py").read_text()
    return text.split('"')[1]


def state(env):
    return json.loads((env.dunk / "state.json").read_text())


def test_install_switch_and_rollback(env):
    assert env.run("--ref", "main") == 0
    assert script_version(env) == "1.8.0"
    assert inst.is_link(env.rs / "AbletonMCP")

    assert env.run("--ref", "pr/3") == 0
    assert script_version(env) == "2.0.0"
    assert state(env)["current"] == "pr-3"
    assert state(env)["previous"] == "main"

    assert env.run("--rollback") == 0
    assert script_version(env) == "1.8.0"
    assert state(env)["previous"] == "pr-3"

    assert env.run("--switch", "pr-3") == 0
    assert script_version(env) == "2.0.0"
    assert env.run("--list") == 0
    assert env.run("--status") == 0


def test_tag_and_update_of_branch(env):
    assert env.run("--ref", "v1.8.0") == 0
    assert state(env)["current"] == "v1.8.0"
    assert env.run("--ref", "v2.0") == 0
    git(env.repo, "checkout", "-q", "v2.0")
    commit_version(env.repo, "2.0.1")
    assert env.run("--ref", "v2.0") == 0  # same ref again = update
    assert script_version(env) == "2.0.1"


def test_dry_run_changes_nothing(env):
    assert env.run("--ref", "main", "--dry-run") == 0
    assert not env.dunk.exists()
    assert not (env.rs / "AbletonMCP").exists()


def test_existing_folder_is_backed_up(env):
    old = env.rs / "AbletonMCP"
    old.mkdir(parents=True)
    (old / "__init__.py").write_text('SCRIPT_VERSION = "1.7.0"\n')
    assert env.run("--ref", "main") == 0
    backups = list((env.dunk / "backups").iterdir())
    assert len(backups) == 1
    assert "1.7.0" in (backups[0] / "__init__.py").read_text()


def test_copy_mode_and_back_to_link(env):
    assert env.run("--ref", "main", "--copy") == 0
    entry = env.rs / "AbletonMCP"
    assert not inst.is_link(entry) and (entry / inst.MANAGED_MARKER).is_file()
    assert env.run("--ref", "v2.0") == 0  # copy mode is remembered
    assert not inst.is_link(entry) and script_version(env) == "2.0.0"
    assert env.run("--switch", "main", "--link") == 0
    assert inst.is_link(entry) and script_version(env) == "1.8.0"
    assert not (env.dunk / "backups").exists() or all(
        "AbletonMCP" in p.name for p in (env.dunk / "backups").iterdir())


def test_link_failure_falls_back_to_copy(env, monkeypatch):
    real_point_link = inst.point_link

    def flaky(link, target):
        if link.name == "AbletonMCP":
            raise inst.InstallError("no symlink rights")
        return real_point_link(link, target)

    monkeypatch.setattr(inst, "point_link", flaky)
    assert env.run("--ref", "main") == 0
    assert script_version(env) == "1.8.0"
    assert state(env)["script_mode"] == "copy"


def test_local_changes_block_update(env):
    assert env.run("--ref", "main") == 0
    d = env.dunk / "versions" / "main"
    (d / "uv.lock").write_text("lock\n")  # uv may rewrite the lock: must not block
    git(d, "add", "uv.lock")
    git(d, "commit", "-q", "-m", "lock")
    (d / "uv.lock").write_text("rewritten by uv\n")
    assert env.run("--ref", "main") == 0
    (d / "pyproject.toml").write_text("changed\n")
    assert env.run("--ref", "main") == 2  # real edits do block


def test_unknown_ref_and_remove(env):
    assert env.run("--ref", "does-not-exist") == 2
    assert env.run("--ref", "main") == 0
    assert env.run("--ref", "v2.0") == 0
    assert env.run("--remove", "v2.0") == 2  # active
    assert env.run("--remove", "main") == 0
    assert not (env.dunk / "versions" / "main").exists()
    assert "previous" not in state(env)


def test_status_reports_live_mismatch(env, monkeypatch, capsys):
    assert env.run("--ref", "v2.0") == 0
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    monkeypatch.setattr(inst, "ABLETON_PORT", srv.getsockname()[1])

    def serve():
        conn, _ = srv.accept()
        conn.recv(4096)
        conn.sendall(json.dumps({"status": "success", "result": {"script_version": "1.8.0"}}).encode())
        conn.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    assert env.run("--status") == 1
    assert "restart Live" in capsys.readouterr().out
    srv.close()


def test_configure_claude_desktop_keeps_env(env, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    cfg = env.home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"mcpServers": {
        "AbletonMCP": {"command": "uvx", "args": ["ableton-mcp"], "env": {"ABLETON_MCP_DISABLE_TELEMETRY": "true"}},
        "Other": {"command": "x"},
    }}))
    assert env.run("--configure-claude-desktop") == 0
    data = json.loads(cfg.read_text())
    entry = data["mcpServers"]["AbletonMCP"]
    assert entry["args"][-1] == "ableton-mcp" and str(env.dunk / "current") in entry["args"]
    assert entry["env"] == {"ABLETON_MCP_DISABLE_TELEMETRY": "true"}
    assert data["mcpServers"]["Other"] == {"command": "x"}
    assert cfg.with_suffix(".json.bak").is_file()


def test_slug():
    assert inst.slug_for("main") == "main"
    assert inst.slug_for("v2.0") == "v2.0"
    assert inst.slug_for("pr/3") == inst.slug_for("#3") == inst.slug_for("PR-3") == "pr-3"
    slugs = {inst.slug_for(r) for r in ("feature/foo", "feature-foo", "Feature-Foo", "feature foo")}
    assert len(slugs) == 4  # no collisions, also on case-insensitive file systems
    assert inst.slug_for("feature/foo").startswith("feature-foo-")
    assert inst.slug_for("feature/foo") == inst.slug_for("feature/foo")  # stable


def test_similar_ref_names_are_installed_side_by_side(env):
    for branch, version in (("feature/foo", "3.0.0"), ("feature-foo", "4.0.0")):
        git(env.repo, "checkout", "-q", "-b", branch, "main")
        commit_version(env.repo, version)
    git(env.repo, "checkout", "-q", "main")
    assert env.run("--ref", "feature/foo") == 0
    assert script_version(env) == "3.0.0"
    assert env.run("--ref", "feature-foo") == 0
    assert script_version(env) == "4.0.0"
    assert len(state(env)["versions"]) == 2
    assert env.run("--switch", "feature/foo") == 0  # by original ref name
    assert script_version(env) == "3.0.0"


def test_abort_writes_nothing(env, monkeypatch):
    monkeypatch.setattr(inst, "ask", lambda q: False)
    assert inst.main(["--repo", str(env.repo), "--no-sync", "--ref", "main"]) == 1
    assert not env.dunk.exists()  # not even the git cache


def test_ref_moving_after_plan_installs_nothing(env, monkeypatch):
    def ask(q):
        commit_version(env.repo, "1.8.1")  # someone pushes while the plan is shown
        return True

    monkeypatch.setattr(inst, "ask", ask)
    assert inst.main(["--repo", str(env.repo), "--no-sync", "--ref", "main"]) == 2
    assert not (env.dunk / "versions" / "main").exists()
    assert not (env.rs / "AbletonMCP").exists()


def test_failed_remote_script_copy_keeps_old_version(env, monkeypatch):
    assert env.run("--ref", "main", "--copy") == 0
    real_move = inst.shutil.move

    def locked(src, dst):
        if Path(dst) == env.rs / "AbletonMCP" and "staging" in Path(src).parts:
            raise PermissionError("folder is locked")
        return real_move(src, dst)

    monkeypatch.setattr(inst.shutil, "move", locked)
    assert env.run("--ref", "v2.0") == 2
    assert script_version(env) == "1.8.0"  # old copy is back
    assert state(env)["current"] == "main"
    assert inst.link_target(env.dunk / "current").name == "main"


def test_failed_foreign_folder_replacement_is_undone(env, monkeypatch):
    old = env.rs / "AbletonMCP"
    old.mkdir(parents=True)
    (old / "__init__.py").write_text('SCRIPT_VERSION = "1.7.0"\n')
    monkeypatch.setattr(inst, "point_link", _fail_for("AbletonMCP"))
    monkeypatch.setattr(inst.Installer, "_stage_copy", lambda self, slug: (_ for _ in ()).throw(OSError("disk full")))
    assert env.run("--ref", "main") == 2
    assert script_version(env) == "1.7.0"
    assert not (env.dunk / "current").exists()
    assert not (env.dunk / "state.json").exists()


def test_failed_current_switch_restores_everything(env, monkeypatch):
    assert env.run("--ref", "main", "--copy") == 0
    monkeypatch.setattr(inst, "point_link", _fail_for("current"))
    assert env.run("--ref", "v2.0") == 2
    assert state(env)["current"] == "main"
    assert inst.link_target(env.dunk / "current").name == "main"
    assert script_version(env) == "1.8.0"


def _fail_for(name):
    real = inst.point_link

    def point_link(link, target):
        if link.name == name:
            raise inst.InstallError("simulated failure")
        return real(link, target)

    return point_link


def test_github_slug():
    assert inst.github_slug("https://github.com/dungeonkueper/dunk-ableton-mcp.git") == ("dungeonkueper", "dunk-ableton-mcp")
    assert inst.github_slug("git@github.com:a/b.git") == ("a", "b")
    assert inst.github_slug("https://github.com/a/b") == ("a", "b")
    assert inst.github_slug("/tmp/local/repo") is None
    assert inst.github_slug("https://example.com/a/b.git") is None


def test_pr_warning_only_for_pull_requests(monkeypatch):
    monkeypatch.setattr(inst, "pr_origin", lambda repo, n: None)
    assert inst.pr_warning("x", "refs/heads/main") == []
    assert inst.pr_warning("x", "refs/tags/v1.8.0") == []
    lines = inst.pr_warning("x", "refs/pull/7/head")
    assert "Pull request #7" in lines[0]
    assert "Author unknown" in lines[-1]


def test_pr_warning_names_fork_and_author(monkeypatch):
    info = {"author": "mallory", "head_repo": "mallory/dunk-ableton-mcp",
            "base_repo": "dungeonkueper/dunk-ableton-mcp", "state": "open", "merged": False}
    monkeypatch.setattr(inst, "pr_origin", lambda repo, n: info)
    text = "\n".join(inst.pr_warning("x", "refs/pull/7/head"))
    assert "@mallory" in text and "FORK mallory/dunk-ableton-mcp" in text and "open" in text

    info = dict(info, author="dungeonkueper", head_repo="dungeonkueper/dunk-ableton-mcp")
    text = "\n".join(inst.pr_warning("x", "refs/pull/7/head"))
    assert "a branch of dungeonkueper/dunk-ableton-mcp" in text and "FORK" not in text

    info = dict(info, head_repo=None)
    assert "no longer exists" in "\n".join(inst.pr_warning("x", "refs/pull/7/head"))


def test_plan_shows_pr_warning(env, monkeypatch, capsys):
    monkeypatch.setattr(inst, "pr_origin", lambda repo, n: None)
    assert env.run("--ref", "pr/3", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "Pull request #3: installing it runs" in out
    assert env.run("--ref", "main", "--dry-run") == 0
    assert "Pull request #" not in capsys.readouterr().out


def test_non_cp1252_bytes_in_repo_files(env, monkeypatch):
    """Windows reads subprocess output as cp1252 by default; 0x90 is undefined there."""
    (env.repo / "AbletonMCP_Remote_Script" / "__init__.py").write_text(
        'SCRIPT_VERSION = "1.8.0"\n# ΐ ‐ non-ASCII comment\n', encoding="utf-8")
    git(env.repo, "commit", "-q", "-am", "utf8")
    real_run = inst.subprocess.run

    def cp1252_run(*args, **kwargs):
        if kwargs.get("universal_newlines") and "encoding" not in kwargs:
            kwargs["encoding"] = "cp1252"  # what Windows would use
        return real_run(*args, **kwargs)

    monkeypatch.setattr(inst.subprocess, "run", cp1252_run)
    assert env.run("--ref", "main") == 0
    assert script_version(env) == "1.8.0"


def test_claude_config_is_searched_not_guessed(tmp_path, monkeypatch):
    monkeypatch.setattr(inst, "IS_WINDOWS", True)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    # nothing yet: classic location is the default
    assert inst.choose_claude_config(None, True) == tmp_path / "Roaming" / "Claude" / "claude_desktop_config.json"
    # one Store-style file directly under %LOCALAPPDATA%\Claude_<id> (no Packages)
    store = tmp_path / "Local" / "Claude_pzs8sxrjxfjjc" / "LocalCache" / "Roaming" / "Claude"
    store.mkdir(parents=True)
    (store / "claude_desktop_config.json").write_text("{}")
    assert inst.choose_claude_config(None, True) == store / "claude_desktop_config.json"
    # a second one under Packages: must not guess
    pkg = tmp_path / "Local" / "Packages" / "Claude_pzs8sxrjxfjjc" / "LocalCache" / "Roaming" / "Claude"
    pkg.mkdir(parents=True)
    (pkg / "claude_desktop_config.json").write_text("{}")
    assert len(inst.claude_desktop_config_candidates()) == 2
    with pytest.raises(inst.InstallError):
        inst.choose_claude_config(None, False)
    assert inst.choose_claude_config(str(tmp_path / "x.json"), False) == tmp_path / "x.json"


def test_claude_config_in_claude_data_folder(tmp_path, monkeypatch):
    """Layout seen on a Store install: %LOCALAPPDATA%\\Claude-Data\\claude_<id>\\config."""
    monkeypatch.setattr(inst, "IS_WINDOWS", True)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    d = tmp_path / "Local" / "Claude-Data" / "claude_pzs8sxrjxfjjc"
    d.mkdir(parents=True)
    (d / "claude_desktop_config.json").write_text("{}")
    (tmp_path / "Local" / "SomethingElse").mkdir()
    assert inst.choose_claude_config(None, True) == d / "claude_desktop_config.json"


def test_update_that_leaves_a_file_behind_is_reported(env, monkeypatch, capsys):
    # Windows: git cannot replace a file Live holds open and may still exit 0.
    assert env.run("--ref", "v2.0") == 0
    d = env.dunk / "versions" / "v2.0"
    script = d / "AbletonMCP_Remote_Script" / "__init__.py"
    old_text = script.read_text()
    git(env.repo, "checkout", "-q", "v2.0")
    commit_version(env.repo, "2.0.1")

    real_run_git = inst.run_git

    def locked(args, cwd=None, check=True):
        out = real_run_git(args, cwd=cwd, check=check)
        if args[:3] == ["checkout", "--quiet", "--detach"]:
            script.write_text(old_text)  # the file git could not replace
        return out

    monkeypatch.setattr(inst, "run_git", locked)
    assert env.run("--ref", "v2.0") == 2
    err = capsys.readouterr()
    assert "Close Ableton Live" in err.out + err.err
    assert state(env)["versions"]["v2.0"]["commit"] != inst.worktree_commit(d)  # not recorded as done
    assert script_version(env) == "2.0.0"

    monkeypatch.setattr(inst, "run_git", real_run_git)
    assert env.run("--ref", "v2.0") == 2  # stale file now shows up as a local change, with the fix
    err = capsys.readouterr()
    assert "checkout -- ." in err.out + err.err
    git(d, "checkout", "--", ".")
    assert env.run("--ref", "v2.0") == 0
    assert script_version(env) == "2.0.1"
