#!/usr/bin/env python3
"""pre_tool_call hook: refuse force-pushes and history rewrites on shared branches.

A rule written in a prompt is a request. This one is enforced: the terminal call
never runs, and the agent receives the message below as the tool's result, so it
can explain itself or take another route.

Register it with ``fail_closed: true``: if this script crashes or times out, the
call is refused instead of slipping through.
"""
import json
import re
import shlex
import sys

PROTECTED = {"main", "master", "production", "release"}
MESSAGE = ("Refused by policy hook: force-pushing or deleting a shared branch "
           "({branch}) rewrites history other people depend on. Push to a new "
           "branch and open a pull request instead.")


def _words(command):
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def offending_branch(command):
    """Return the protected branch a git push would rewrite, or None."""
    for segment in re.split(r"&&|\|\||;|\|", command):
        words = _words(segment)
        if "git" not in words or "push" not in words:
            continue
        rest = words[words.index("push") + 1:]
        force = any(w in ("-f", "--force", "--force-with-lease", "--delete", "-d")
                    or w.startswith("--force-with-lease=") for w in rest)
        refs = [w for w in rest if not w.startswith("-")][1:]  # drop the remote
        for ref in refs:
            dest = ref.split(":")[-1].removeprefix("refs/heads/").lstrip("+")
            if dest in PROTECTED and (force or ref.startswith("+") or ref.startswith(":")):
                return dest
        if force and not refs:
            return "the current branch"
    return None


def decide(payload):
    if payload.get("tool_name") != "terminal":
        return {}
    branch = offending_branch(str((payload.get("tool_input") or {}).get("command", "")))
    if branch:
        return {"action": "block", "message": MESSAGE.format(branch=branch)}
    return {}


def main():
    payload = json.load(sys.stdin)  # malformed input raises -> fail_closed refuses
    print(json.dumps(decide(payload)))


if __name__ == "__main__":
    main()
