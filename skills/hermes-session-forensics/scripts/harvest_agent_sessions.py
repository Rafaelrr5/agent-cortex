"""Summarize recent Claude Code and jcode sessions so their lessons can be harvested.

Read-only. Per session: mtime, store, user-turn count, the first prompts and the last
substantial assistant reply. Common token shapes are redacted so pasted secrets do not
travel into the conversation. Standard library only.

Usage:
  python3 harvest_agent_sessions.py [--since YYYY-MM-DD] [--width 500] [--home DIR]
  python3 harvest_agent_sessions.py --selftest
"""
import argparse
import glob
import json
import os
import re
import sys
import tempfile
import time

SECRET = re.compile(
    r"sk-ant-[A-Za-z0-9_-]{6,}"                      # Anthropic keys / OAuth tokens
    r"|sk-[A-Za-z0-9_-]{20,}"                        # OpenAI-style keys
    r"|gh[pousr]_[A-Za-z0-9]{20,}"                   # GitHub tokens
    r"|xox[abprs]-[A-Za-z0-9-]{10,}"                 # Slack tokens
    r"|AKIA[0-9A-Z]{16}"                             # AWS access key ids
    r"|(?i:bearer)\s+[A-Za-z0-9._~+/=-]{16,}"        # Authorization headers
    r"|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4,}-[0-9a-f-]{8,}"  # uuid-like keys
)
MIN_REPLY = 200  # shorter assistant turns are acknowledgements, not conclusions


def red(s):
    return SECRET.sub("<REDACTED>", s)


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(x.get("text", "") for x in content
                         if isinstance(x, dict) and x.get("type") == "text")
    return ""


def claude_sessions(home, cut):
    root = os.path.join(home, ".claude", "projects")
    for f in glob.glob(os.path.join(root, "*", "*.jsonl")):  # subagents/ skipped
        if os.path.getmtime(f) < cut:
            continue
        users, last = [], ""
        with open(f, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(d, dict):
                    continue
                t = text_of((d.get("message") or {}).get("content"))
                if d.get("type") == "user" and not d.get("isMeta") and t.strip() and not t.startswith("<"):
                    users.append(t)
                elif d.get("type") == "assistant" and len(t) > MIN_REPLY:
                    last = t
        yield os.path.getmtime(f), "claude", os.path.relpath(f, root), users, last


def jcode_sessions(home, cut):
    for f in glob.glob(os.path.join(home, ".jcode", "sessions", "session_*.json")):
        if os.path.getmtime(f) < cut:
            continue
        try:
            with open(f, encoding="utf-8", errors="ignore") as fh:
                d = json.load(fh)
        except ValueError:
            print(f"  (skipped unreadable jcode snapshot {os.path.basename(f)})", file=sys.stderr)
            continue
        users, last = [], ""
        for m in d.get("messages", []) if isinstance(d, dict) else []:
            t = text_of(m.get("content")).strip()
            if not t or t.startswith("<system-reminder>"):
                continue
            if m.get("role") == "user":
                users.append(t)
            elif len(t) > MIN_REPLY:
                last = t
        # the .journal.jsonl sibling holds later turns + tool calls when this snapshot is stale
        yield os.path.getmtime(f), "jcode", os.path.basename(f), users, last


def harvest(home, since, width, out=sys.stdout):
    cut = time.mktime(time.strptime(since, "%Y-%m-%d"))
    stores = [p for p in (os.path.join(home, ".claude", "projects"),
                          os.path.join(home, ".jcode", "sessions")) if os.path.isdir(p)]
    rows = sorted(list(claude_sessions(home, cut)) + list(jcode_sessions(home, cut)),
                  key=lambda r: r[0])
    if not stores:
        print(f"no sessions found: neither ~/.claude/projects nor ~/.jcode/sessions exists under {home}", file=out)
        return rows
    if not rows:
        print(f"no sessions found since {since} in: {', '.join(stores)}", file=out)
        return rows
    for mt, kind, name, users, last in rows:
        print(f"\n##### {time.strftime('%m-%d %H:%M', time.localtime(mt))} [{kind}] {name} turns={len(users)}", file=out)
        for u in users[:3]:
            print("  U>", red(u[:width]).replace("\n", " "), file=out)
        print("  A<", red(last[: width * 2]).replace("\n", " "), file=out)
    return rows


def selftest():
    import io
    fake_key = "sk-ant-" + "x" * 30
    long_reply = "Conclusion: " + "the fix works. " * 20
    with tempfile.TemporaryDirectory() as home:
        out = io.StringIO()
        harvest(home, "2000-01-01", 500, out)
        assert "no sessions found" in out.getvalue(), out.getvalue()

        proj = os.path.join(home, ".claude", "projects", "-tmp-demo")
        os.makedirs(proj)
        events = [
            {"type": "user", "message": {"content": f"deploy with key {fake_key} please"}},
            {"type": "user", "isMeta": True, "message": {"content": "injected meta turn"}},
            {"type": "user", "message": {"content": "<command-name>/clear</command-name>"}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": long_reply},
                                                          {"type": "tool_use", "name": "x"}]}},
        ]
        with open(os.path.join(proj, "abc.jsonl"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(json.dumps(e) for e in events) + "\nnot json\n")

        sess = os.path.join(home, ".jcode", "sessions")
        os.makedirs(sess)
        snap = {"messages": [
            {"role": "user", "content": "<system-reminder>skip me</system-reminder>"},
            {"role": "user", "content": [{"type": "text", "text": "token ghp_" + "a" * 36}]},
            {"role": "assistant", "content": long_reply},
        ]}
        with open(os.path.join(sess, "session_fox_1_aa.json"), "w", encoding="utf-8") as fh:
            json.dump(snap, fh)
        with open(os.path.join(sess, "session_owl_2_bb.json"), "w", encoding="utf-8") as fh:
            fh.write("{broken")

        out = io.StringIO()
        rows = harvest(home, "2000-01-01", 500, out)
        text = out.getvalue()
        by_kind = {r[1]: r for r in rows}
        assert set(by_kind) == {"claude", "jcode"}, by_kind
        assert len(by_kind["claude"][3]) == 1, "meta and <command> turns must be skipped"
        assert by_kind["claude"][4].startswith("Conclusion"), "last long reply must win"
        assert len(by_kind["jcode"][3]) == 1, "system-reminder turns must be skipped"
        assert fake_key not in text and "ghp_" not in text, "secrets must be redacted"
        assert text.count("<REDACTED>") == 2, text
        assert "Conclusion" in text

        out = io.StringIO()
        harvest(home, "2999-01-01", 500, out)
        assert "no sessions found since 2999-01-01" in out.getvalue(), out.getvalue()
    print("selftest OK: empty home, claude parse, jcode parse, broken snapshot skip, redaction, date cut")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--since", default=time.strftime("%Y-%m-%d", time.localtime(time.time() - 7 * 86400)),
                    help="only sessions modified on/after this date (default: 7 days ago)")
    ap.add_argument("--width", type=int, default=500, help="characters per prompt (replies get 2x)")
    ap.add_argument("--home", default=os.path.expanduser("~"), help="home directory holding .claude/.jcode")
    ap.add_argument("--selftest", action="store_true", help="run against fake stores in a temp dir")
    a = ap.parse_args()
    if a.selftest:
        selftest()
    else:
        harvest(a.home, a.since, a.width)
