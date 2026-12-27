#!/usr/bin/env python3
"""Start a coding agent (Claude Code, Codex) in a directory, in a new tmux session.

tmux runs the agent with the tmux server's environment, not the caller's, and that can
be left over from another agent's session. So the agent is run through env(1), which
sets the directory's claude-user account and drops the variables that identify a session.

The agent is a job of an interactive bash, so that ^Z suspends it to a prompt where fg
resumes it. As the pane's own process it would have no shell to wake it again.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from claude_sync import account_of, claude_exe, load_user_config
from claude_user import ENV, account_env

KINDS = ("claude", "codex")
# Set by Claude Code for what it runs; a new agent must not take itself for a child.
SESSION_VARS = (
    "CLAUDECODE",
    "CLAUDE_PID",
    "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN",
    "CLAUDE_CODE_SESSION_ID",
)
# Startup file of the pane's bash, whose arguments are the agent's command. It ends with
# the agent, and gives a prompt only once the agent is suspended. remain-on-exit is only
# for an agent that fails, so it is turned off otherwise: tmux 3.4 can miss the shell's
# exit status and keep the pane, and at the prompt the last command typed may have failed.
# bash turns on job control only after its startup files, hence set -m.
BASH_RC = r"""
set -m
"$@"
status=$?
suspended=$(jobs -sp)
if [ "$status" = 0 ] || [ -n "$suspended" ]; then
    tmux set-option -w -t "$TMUX_PANE" remain-on-exit off
fi
[ -n "$suspended" ] || exit "$status"
unset status suspended
[ ! -f ~/.bashrc ] || . ~/.bashrc
"""
# Gives an interactive bash $0 as its startup file and the arguments as its own.
BASH_WRAPPER = 'exec bash --rcfile <(printf %s "$0") -i -s -- "$@"'
PANE_FORMAT = "#{session_name}:#{window_index}.#{pane_index}"


def session_name(text: str) -> str:
    """text with the characters that are special in a tmux name or target replaced."""
    return re.sub(r"[^\w-]", "_", text) or "agent"


def find_agent(kind: str) -> str:
    exe = shutil.which(claude_exe() if kind == "claude" else kind)
    if exe is None:
        sys.exit(f"agent-start: can't find {kind}; agent-install {kind} prints how to install it")
    return os.path.abspath(exe)


def agent_command(kind: str, directory: Path, account: str | None, args: list[str]) -> list[str]:
    """The agent's argv, run through env(1)."""
    unset, assign = list(SESSION_VARS), []
    if kind == "claude":
        account = account or account_of(str(directory), load_user_config())[0]
        config_dir = account_env(account).get(ENV) if account else None
        if config_dir is None:
            unset.append(ENV)
        else:
            assign.append(f"{ENV}={config_dir}")
    unsets = [word for var in unset for word in ("-u", var)]
    return ["env", *unsets, *assign, find_agent(kind), *args]


def as_job(command: list[str]) -> list[str]:
    """command run as a job of an interactive bash."""
    return ["bash", "-c", BASH_WRAPPER, BASH_RC, *command]


def tmux_word(arg: str) -> str:
    """arg as tmux's command line takes it: a trailing ; would end the command."""
    return arg[:-1] + r"\;" if arg.endswith(";") else arg


def start(name: str, directory: Path, command: list[str]) -> str:
    """Run command in a new detached session and return its pane. The pane stays open if
    the command fails, so that its error can be read."""
    cmd = ["tmux", "new-session", "-d", "-P", "-F", PANE_FORMAT, "-s", name]
    cmd += map(tmux_word, as_job(command))
    cmd += [";", "set-option", "-w", "-t", f"={name}:", "remain-on-exit", "failed"]
    # cwd, not -c: tmux expands formats such as #{...} in -c.
    try:
        r = subprocess.run(cmd, cwd=directory, capture_output=True, text=True)
    except OSError as e:
        sys.exit(f"agent-start: can't run tmux in {directory}: {e.strerror}")
    if r.returncode != 0:
        error = r.stderr.strip()
        if error.startswith("duplicate session"):
            error += f"; attach with: tmux attach -t ={name}, or name another with -s"
        sys.exit(f"agent-start: {error}")
    return r.stdout.strip()


def attach(name: str) -> None:
    """Show the session in this terminal, from inside tmux or out."""
    command = "switch-client" if os.environ.get("TMUX") else "attach-session"
    os.execvp("tmux", ["tmux", command, "-t", f"={name}"])


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    agent_args: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, agent_args = argv[:i], argv[i + 1 :]
    ap = argparse.ArgumentParser(
        prog="agent-start",
        usage="%(prog)s [-h] [-k {claude,codex}] [-a ACCOUNT] [-s NAME] [-d] [dir] [-- arg ...]",
        description=__doc__.splitlines()[0],
        epilog="Arguments after -- go to the agent.",
    )
    ap.add_argument("dir", nargs="?", default=".", help="default: the current directory")
    ap.add_argument("-k", "--kind", choices=KINDS, default="claude", help="default: claude")
    ap.add_argument("-a", "--account", help="claude-user account to use (default: the directory's)")
    ap.add_argument("-s", "--session", metavar="NAME", help="default: the directory's name")
    ap.add_argument(
        "-d", "--detach", action="store_true", help="print the pane instead of attaching to it"
    )
    args = ap.parse_args(argv)
    if args.account and args.kind != "claude":
        ap.error("--account is only for claude")
    directory = Path(args.dir).resolve()
    if not directory.is_dir():
        sys.exit(f"agent-start: {args.dir} is not a directory")

    name = session_name(args.session or directory.name)
    pane = start(name, directory, agent_command(args.kind, directory, args.account, agent_args))
    if args.detach or not (sys.stdin.isatty() and sys.stdout.isatty()):
        print(pane)
    else:
        attach(name)


if __name__ == "__main__":
    main()
