"""Wait gate: wake the agent once a contact's new messages have stopped arriving.

Copy to HERMES_HOME/scripts/<name>.py, implement fetch_new() for your channel and
attach it as the `script` of an agent job (not no_agent). Nothing new, or a burst
still arriving (last message younger than QUIET_MIN) -> {"wakeAgent": false}.
After handling, the agent runs:  python <script> --ack "<LAST_TS>"
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

STATE = Path.home() / ".hermes" / "work" / "<task>" / "gate.json"
INITIAL_CUTOFF = "1970-01-01T00:00:00+00:00"  # timestamp of the last message already handled
QUIET_MIN = 20
MAX_TRIES = 3


def fetch_new(cutoff: str) -> list:
    """Return [(msg_id, iso_timestamp_with_tz, kind, text), ...] sent BY the contact after cutoff, oldest first.

    Read the channel's store read-only. For a bridge that keeps messages in SQLite:
        sqlite3.connect("file:<path>/messages.db?mode=ro", uri=True).execute(
            "select id, timestamp, media_type, content from messages "
            "where chat_id=? and is_from_me=0 and timestamp>? order by timestamp",
            ("<contact id>", cutoff)).fetchall()
    """
    raise NotImplementedError


def load():
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"cutoff": INITIAL_CUTOFF, "tries": 0}


def save(st):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st))


def main(argv):
    st = load()
    if len(argv) == 3 and argv[1] == "--ack":
        st.update(cutoff=argv[2], tries=0)
        save(st)
        print("ack", argv[2])
        return 0

    rows = fetch_new(st["cutoff"])
    if not rows:
        print(json.dumps({"wakeAgent": False}))
        return 0
    age = datetime.now(timezone.utc) - datetime.fromisoformat(rows[-1][1])
    if age.total_seconds() < QUIET_MIN * 60:
        print(json.dumps({"wakeAgent": False}))
        return 0

    st["tries"] += 1
    if st["tries"] > MAX_TRIES:
        st.update(cutoff=rows[-1][1], tries=0)
        save(st)
        print(f"GAVE_UP_AFTER_RETRIES: {len(rows)} messages up to {rows[-1][1]} not handled. "
              "Report this to the user in one line.")
        return 0
    save(st)

    print(f"Attempt {st['tries']}/{MAX_TRIES}. New messages since {st['cutoff']}:")
    for mid, ts, kind, text in rows:
        print(f"- id={mid} ts={ts} kind={kind or 'text'} {(text or '')[:300]!r}")
    print(f"LAST_TS={rows[-1][1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
