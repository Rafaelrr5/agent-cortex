---
name: hermes-session-forensics
description: "Read Hermes session stores read-only: prove loss, export, hand off."
version: 1.0.0
author: Rafael Rocha Ribeiro (github.com/Rafaelrr5)
license: MIT
platforms: [linux, macos, windows]
metadata:
  agent:
    tags: [hermes, sessions, sqlite, state-db, forensics, rewind, compaction, handoff]
    related_skills: [recall-and-claim-verification, delegated-agent-supervision, delivery-verification]
---

# Hermes session forensics

## When to Use

- "My messages disappeared", "the history got cut", "the chat went blank",
  "the session lost its beginning".
- Handing a Hermes session to another agent, or resuming a long one yourself.
- Harvesting lessons from recent Claude Code / jcode sessions
  (`references/other-agent-session-stores.md`).

Not for changing the rewind code itself (see `hermes-core-patching`).

Goal: prove whether data is **gone** or only **hidden from the live view**, name the
trigger with log evidence, and offer a non-destructive recovery. Everything here is
READ-ONLY: never UPDATE/DELETE `state.db`, never flip `active` by hand.

## Procedure

1. **Locate the store.** `$HERMES_HOME/state.db` plus its `-wal`/`-shm` sidecars
   (`$HERMES_HOME` defaults to `~/.hermes`; on Windows to `AppData\Local\hermes` under
   the user profile). Note any `state.db.pre-update-emergency-<timestamp>.bak` at the
   same level — the Desktop updater writes it before touching the store, and it is the
   baseline for step 2. Open read-only only, from `python3`:
   `sqlite3.connect('file:state.db?mode=ro', uri=True)`. Never copy `state.db`
   without its `-wal`; the three files are one image.
2. **Rule out hard loss first.** Against the newest backup, compare: session ids
   missing now, and sessions whose `count(*)` of messages DROPPED. Rewind and
   compaction archive rows instead of deleting them, so zero missing + zero decreased
   means nothing was deleted. Lead the report with that — it is the user's real worry.
   (Session delete/prune and non-archiving rewrites do delete rows; if counts dropped,
   say so plainly.)
3. **Classify rows** (`messages` columns):
   - `active=1`: the live view. After a rewind, `sessions.message_count` is reset to
     the live row count.
   - `active=0, compacted=1`: summarized away by in-place compaction (expected).
   - `active=0, compacted=0`: rewound (retry / regenerate / edit / undo), or an
     original row whose copy was carried forward after compaction.
   - `_compressed_summary=1`: compaction summary rows. `display_kind` marks synthetic
     turns, e.g. `model_switch`, `auto_continue`, `steer`, `async_delegation_complete`,
     `hidden`.
4. **Find what is really missing from view:** inactive, non-compacted user/assistant
   rows whose (role, decoded content) has no active twin, excluding synthetic
   `display_kind` rows and `[System…` notes. Rank sessions by that count; list the user
   rows with timestamps.
5. **Correlate with logs** in `$HERMES_HOME/logs/` (`agent.log*`, and `gui.log` for the
   Desktop app):
   `grep -h "prompt.submit: truncating session\|auto-continue scheduled\|startup_orphan_reap"`.
   The line `prompt.submit: truncating session <ui_session> history N -> M messages (ordinal=K)`
   is the cut; it logs at WARNING when M is 0, INFO otherwise. The next
   `tui prompt accepted: ui_session=<same> session_key=... agent_session_id=<id>` maps
   the ephemeral UI id to the stored session id. Check the same window for rate-limit,
   spend-limit or provider-fallback errors: a failed turn followed by Retry, or a model
   switch plus resend, is a common trigger.
6. **Report:** not lost (numbers), a small table session → cut (N → M), the trigger,
   an immediate workaround (after a provider error, send "continue" instead of
   Retry/edit; don't edit the first message of a long session), and the recovery offer.
7. **Recovery = read-only export**, never a DB edit: dump the hidden rows per session to
   a file the user picks. **Redact secrets** the user pasted into chat (API keys,
   tokens) before writing. `hermes sessions export --format md` includes compaction
   archives but not rewound rows, so it does not recover them. Don't promise a restore
   command unless `hermes sessions --help` on the user's version shows one.

## Handing a Hermes session to another agent

A Hermes session id (e.g. `20260922_143359_7c6ecc`) names rows in `state.db`, not a
file. An agent told to "continue session <id>" that searches the disk for it burns
minutes and finds nothing. Export first and pass the file:

```bash
hermes sessions export --session-id <id> --format md --redact <OUT_DIR>
# md/qmd: <OUT_DIR> is a DIRECTORY holding <id>-<title-slug>.md + manifest.jsonl
# (OUT_DIR defaults to $HERMES_HOME/session-exports). Add --lineage logical to
# include the whole compression lineage.
```

Long sessions export to hundreds of KB, so read the tail first.

When YOU resume a session id: `session_search(session_id=...)` returns only the first
20 + last 10 messages, each truncated to 2,000 characters; pass `around_message_id` to
scroll the middle. (Under Anthropic OAuth the tool is exposed as
`chat_history_lookup`.) For a long session, read the tail in full from `state.db`
read-only instead:
`select id, role, content from messages where session_id=? and role in ('user','assistant') and active=1 and id >= <anchor> order by id`
(take the anchor id from the `session_search` result). The last long assistant turn is
usually the handoff you need.

## Pitfalls

- **Multipart content reads as empty.** Image/attachment turns are stored as a string
  prefixed `\x00json:` followed by the JSON parts list; the leading NUL makes
  `length(content)` and text comparisons misbehave. Read `cast(content as blob)` and
  decode before matching.
- **Order by `id`, not `timestamp`.** Compaction clones carried rows with their
  ORIGINAL timestamp and a new id, so timestamp order interleaves generations.
- **Rewound ≠ lost, and compacted ≠ bug.** Count only step-4 rows as "disappeared";
  compaction archives are normal and inflate naive `active=0` counts.
- **Say what the logs can't prove.** The truncation line does not record which UI
  action (retry, edit, restore) sent it; mark that as unconfirmed instead of guessing.
- **Scope source greps** to `tui_gateway/`, `hermes_state*.py` and
  `apps/desktop/src/app/session/hooks/use-prompt-actions/`. The rewind path is
  `runRewindSubmit` (`use-prompt-actions/rewind.ts`) → `prompt.submit` truncation in
  `tui_gateway/methods_prompt.py` → `replace_messages(..., archive_dropped=True)`.
- **Keep anything identifying an employer or client out of shared notes** when you
  record what a session taught you.
