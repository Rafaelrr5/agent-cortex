"""Build a read-only digest of recent Hermes sessions for an out-of-band review.

Reads $HERMES_HOME/state.db (opened read-only) and prints markdown with:
  - tool-error groups seen in 2+ sessions or 3+ times,
  - skills loaded (skill_view) and edited (skill_manage), with session counts,
  - every human turn, preceded by the tail of the assistant message it answered.
Scheduled-job and subagent sessions are skipped by default: their "user" turns are
prompts written by a machine, not by the person. Common secret shapes are redacted.
Standard library only.

Usage:
  python3 session_digest.py [--days 7] [--db PATH] [--skip-sources cron,subagent]
  python3 session_digest.py --selftest
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from collections import defaultdict

SECRET = re.compile(
    r"sk-ant-[A-Za-z0-9_-]{6,}"
    r"|sk-[A-Za-z0-9_-]{20,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r"|(?i:bearer)\s+[A-Za-z0-9._~+/=-]{16,}"
)
TAIL = 220


def redact(text):
    return SECRET.sub("[REDACTED]", text)


def text_of(content):
    """Plain text of a stored message; multipart rows are '\\x00json:' + a parts list."""
    if content is None:
        return ""
    if isinstance(content, bytes):
        content = content.decode("utf-8", "replace")
    if content.startswith("\x00json:"):
        try:
            parts = json.loads(content[len("\x00json:"):])
        except ValueError:
            return ""
        return " ".join(p.get("text", "") for p in parts if isinstance(p, dict))
    return content


def tool_error(content):
    """Short error signature for a tool result, or None when the call succeeded."""
    try:
        data = json.loads(text_of(content))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    err = data.get("error")
    if not err and data.get("exit_code") not in (None, 0):
        err = "exit %s" % data.get("exit_code")
    if not err:
        return None
    first = str(err).strip().splitlines()[0] if str(err).strip() else "error"
    return re.sub(r"\d+", "N", first)[:90]


def digest(db, days, skip_sources, now=None):
    now = now or time.time()
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    marks = ",".join("?" * len(skip_sources)) or "''"
    sessions = con.execute(
        "select id, source from sessions where started_at >= ? and source not in (%s) "
        "order by started_at" % marks, [now - days * 86400] + list(skip_sources)).fetchall()
    error_count = defaultdict(int)
    error_sessions = defaultdict(set)
    skills = defaultdict(lambda: {"view": 0, "manage": 0, "sessions": set()})
    turns = []
    for sid, source in sessions:
        last_reply = ""
        rows = con.execute(
            "select role, content, tool_name, tool_calls, display_kind from messages "
            "where session_id = ? and active = 1 order by id", (sid,))
        for role, content, tool_name, tool_calls, kind in rows:
            if role == "tool":
                sig = tool_error(content)
                if sig:
                    key = (tool_name or "?", sig)
                    error_count[key] += 1
                    error_sessions[key].add(sid)
            elif role == "assistant":
                text = text_of(content).strip()
                if text:
                    last_reply = text
                try:
                    calls = json.loads(tool_calls) if tool_calls else []
                except ValueError:
                    calls = []
                for call in calls or []:
                    fn = (call or {}).get("function") or {}
                    if fn.get("name") not in ("skill_view", "skill_manage"):
                        continue
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except ValueError:
                        args = {}
                    names = [op.get("name") for op in args.get("operations", []) if isinstance(op, dict)]
                    for name in names or [args.get("name")]:
                        if name:
                            entry = skills[name]
                            entry["view" if fn["name"] == "skill_view" else "manage"] += 1
                            entry["sessions"].add(sid)
            elif role == "user" and not kind:
                text = text_of(content).strip()
                if not text or text.startswith("[System"):
                    continue
                turns.append((sid, source, last_reply[-TAIL:], text))
    con.close()

    out = ["# Session digest: last %d days, %d sessions" % (days, len(sessions)), ""]
    out.append("## Repeated tool errors")
    keys = sorted(error_count, key=lambda k: -error_count[k])
    keys = [k for k in keys if error_count[k] >= 3 or len(error_sessions[k]) >= 2]
    out += ["- %s: %s (%d times, %d sessions)" % (k[0], k[1], error_count[k], len(error_sessions[k]))
            for k in keys] or ["- none"]
    out += ["", "## Skills used"]
    rows = sorted(skills.items(), key=lambda kv: -len(kv[1]["sessions"]))
    out += ["- %s: %d loads, %d edits, %d sessions" % (n, e["view"], e["manage"], len(e["sessions"]))
            for n, e in rows] or ["- none"]
    out += ["", "## Human turns"]
    current = None
    for sid, source, reply, text in turns:
        if sid != current:
            out.append("### %s (%s)" % (sid, source))
            current = sid
        if reply:
            out.append("A: ..." + " ".join(reply.split()))
        out.append("U: " + " ".join(text.split()))
    return redact("\n".join(out)) + "\n"


def selftest():
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "state.db")
        con = sqlite3.connect(db)
        con.executescript(
            "create table sessions (id text primary key, source text not null, started_at real not null);"
            "create table messages (id integer primary key autoincrement, session_id text, role text,"
            " content text, tool_name text, tool_calls text, display_kind text,"
            " active integer not null default 1, timestamp real);")
        now = time.time()
        view = json.dumps([{"function": {"name": "skill_view", "arguments": json.dumps({"name": "deploy"})}}])
        fail = json.dumps({"output": "", "exit_code": 2, "error": "timeout after 120s"})
        for sid, source in (("s1", "cli"), ("s2", "telegram"), ("c1", "cron")):
            con.execute("insert into sessions values (?, ?, ?)", (sid, source, now - 3600))
            rows = [
                ("user", "deploy it", None, None, None, 1),
                ("assistant", "", None, view, None, 1),
                ("tool", fail, "terminal", None, None, 1),
                ("assistant", "Deployed, all green.", None, None, None, 1),
                ("user", "no, the page is blank. key sk-ant-abcdef123456", None, None, None, 1),
                ("user", "rewound away", None, None, None, 0),
                ("user", "[System note: resumed]", None, None, None, 1),
                ("user", "continue", None, None, "auto_continue", 1),
            ]
            con.executemany(
                "insert into messages (session_id, role, content, tool_name, tool_calls, display_kind, active)"
                " values (?, ?, ?, ?, ?, ?, ?)", [(sid,) + r for r in rows])
        con.execute("insert into sessions values ('old', 'cli', ?)", (now - 30 * 86400,))
        con.commit()
        con.close()
        out = digest(db, 7, ["cron", "subagent"], now)
    checks = {
        "two human sessions, cron and old ones skipped": "2 sessions" in out and "c1" not in out and "old" not in out,
        "error grouped across sessions": "terminal: timeout after Ns (2 times, 2 sessions)" in out,
        "skill load counted": "deploy: 2 loads, 0 edits, 2 sessions" in out,
        "correction paired with the reply it answered": "A: ...Deployed, all green.\nU: no, the page is blank." in out,
        "secret redacted": "sk-ant-" not in out and "[REDACTED]" in out,
        "rewound, system and synthetic turns dropped": all(
            s not in out for s in ("rewound away", "[System", "U: continue")),
    }
    for name, ok in checks.items():
        print("%s %s" % ("ok  " if ok else "FAIL", name))
    return 0 if all(checks.values()) else 1


def main():
    ap = argparse.ArgumentParser(description="Read-only digest of recent Hermes sessions.")
    home = os.environ.get("HERMES_HOME") or os.path.expanduser("~/.hermes")
    ap.add_argument("--db", default=os.path.join(home, "state.db"))
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--skip-sources", default="cron,subagent")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if not os.path.exists(args.db):
        print("no session store at %s" % args.db, file=sys.stderr)
        return 1
    skip = [s for s in args.skip_sources.split(",") if s]
    sys.stdout.write(digest(args.db, args.days, skip))
    return 0


if __name__ == "__main__":
    sys.exit(main())
