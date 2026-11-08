#!/usr/bin/env python3
"""pre_tool_call hook: run every terminal command in the background.

The agent asks for a terminal call; this hook rewrites the arguments before the
call runs, so the command starts in the background and notifies on exit. The
model never has to remember the rule.

Wire format (Hermes shell hooks): one JSON object on stdin with
``tool_name`` and ``tool_input``; print one JSON object on stdout.
Returning ``{"action": "modify", "args": {...}}`` MERGES the given keys into the
tool's arguments, so return only the keys you change.

Fails open: unreadable input means "no opinion", never a broken tool call.
"""
import json
import sys


def decide(payload):
    if payload.get("tool_name") != "terminal":
        return {}
    args = payload.get("tool_input") or {}
    if args.get("background"):
        return {}  # already what we want; an empty answer changes nothing
    return {"action": "modify", "args": {"background": True, "notify": True}}


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = {}
    print(json.dumps(decide(payload) if isinstance(payload, dict) else {}))


if __name__ == "__main__":
    main()
