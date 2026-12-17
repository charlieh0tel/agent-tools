import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

import agent_start
from agent_start import agent_command, session_name, tmux_word

# Writes its directory, config dir, session marker and arguments, then stays running.
FAKE_AGENT = """#!/bin/sh
{
    pwd
    echo "${CLAUDE_CONFIG_DIR-unset}"
    echo "${CLAUDECODE-unset}"
    for a in "$@"; do printf '%s\\n' "$a"; done
} > "$HOME/out.tmp"
mv "$HOME/out.tmp" "$HOME/out"
[ "$1" = fail ] && exit 3
exec sleep 60
"""

needs_tmux = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is not installed")


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    home = tmp_path.resolve() / "home"
    (home / "src" / "flux.api").mkdir(parents=True)
    (home / ".claude-personal").mkdir()
    config = home / "claude-user-config"
    config.write_text("default = work\n[dirs]\n~/src = personal\n")
    bin_dir = home / "bin"
    bin_dir.mkdir()
    for kind in agent_start.KINDS:
        (bin_dir / kind).write_text(FAKE_AGENT)
        (bin_dir / kind).chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("CLAUDE_USER_CONFIG", str(config))
    monkeypatch.setattr(agent_start, "claude_exe", lambda: str(bin_dir / "claude"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    return home


@pytest.fixture
def tmux(home, tmp_path_factory, monkeypatch):
    """A private tmux server, started as if from inside a Claude session of another account."""
    socket_dir = tmp_path_factory.mktemp("t")
    monkeypatch.setenv("TMUX_TMPDIR", str(socket_dir))
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/stale")

    def run(*args: str) -> str:
        return subprocess.run(["tmux", *args], capture_output=True, text=True).stdout.strip()

    yield run
    run("kill-server")


def wait_for(condition):
    deadline = time.monotonic() + 10
    while not (result := condition()):
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)
    return result


def agent_output(home: Path) -> list[str]:
    out = home / "out"
    wait_for(out.exists)
    return out.read_text().splitlines()


def test_session_name():
    assert session_name("flux-api_2") == "flux-api_2"
    assert session_name("a.b:c #{d}") == "a_b_c___d_"
    assert session_name("") == "agent"  # the name of /


def test_tmux_word_escapes_only_a_trailing_semicolon():
    assert tmux_word("a; b;") == r"a; b\;"
    assert tmux_word("a; b") == "a; b"


def test_claude_gets_the_directory_account(home, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/stale")
    personal = f"CLAUDE_CONFIG_DIR={home}/.claude-personal"
    assert personal in agent_command("claude", home / "src", None, [])
    default = agent_command("claude", home, None, [])
    assert "CLAUDE_CONFIG_DIR" in default
    assert personal not in default
    assert "CLAUDE_CONFIG_DIR" in agent_command("claude", home / "src", "work", [])


def test_codex_has_no_account(home, capsys):
    command = agent_command("codex", home / "src", None, ["resume"])
    assert command[-2:] == [f"{home}/bin/codex", "resume"]
    assert not any("CLAUDE_CONFIG_DIR" in word for word in command)
    with pytest.raises(SystemExit):
        agent_start.main(["-k", "codex", "-a", "work", str(home)])
    assert "only for claude" in capsys.readouterr().err


def test_missing_agent_and_directory(home, monkeypatch):
    with pytest.raises(SystemExit, match="not a directory"):
        agent_start.main([str(home / "nope")])
    monkeypatch.setenv("PATH", str(home))
    with pytest.raises(SystemExit, match="agent-install codex"):
        agent_command("codex", home, None, [])


@pytest.mark.parametrize(("tmux_env", "command"), [("", "attach-session"), ("x", "switch-client")])
def test_attach_inside_and_outside_tmux(tmux_env, command, monkeypatch):
    calls = []
    monkeypatch.setenv("TMUX", tmux_env)
    monkeypatch.setattr(os, "execvp", lambda exe, argv: calls.append(argv))
    agent_start.attach("flux")
    assert calls == [["tmux", command, "-t", "=flux"]]


@needs_tmux
def test_starts_the_agent_in_the_directory(home, tmux, capsys):
    directory = home / "src" / "flux.api"
    agent_start.main(["-d", str(directory), "--", "--model", "x y", "--", "fix #{this}; $HOME;"])
    pane = capsys.readouterr().out.strip()
    assert pane.startswith("flux_api:")
    assert agent_output(home) == [
        str(directory),
        f"{home}/.claude-personal",
        "unset",
        "--model",
        "x y",
        "--",
        "fix #{this}; $HOME;",
    ]
    assert tmux("list-sessions", "-F", "#{session_name}") == "flux_api"


@needs_tmux
def test_directory_with_a_tmux_format_in_its_name(home, tmux):
    directory = home / "#{pid}"
    directory.mkdir()
    agent_start.main(["-d", "-k", "codex", str(directory)])
    assert agent_output(home)[0] == str(directory)


@needs_tmux
def test_second_session_of_a_name_is_refused(home, tmux):
    agent_start.main(["-d", "-s", "one", str(home)])
    with pytest.raises(SystemExit, match="tmux attach -t =one"):
        agent_start.main(["-d", "-s", "one", str(home)])
    agent_start.main(["-d", "-s", "two", str(home)])
    assert tmux("list-sessions", "-F", "#{session_name}").split() == ["one", "two"]


@needs_tmux
def test_pane_of_a_failed_agent_stays(home, tmux):
    agent_start.main(["-d", "-s", "one", str(home), "--", "fail"])
    status = wait_for(lambda: tmux("list-panes", "-a", "-F", "#{pane_dead_status}"))
    assert status == "3"
