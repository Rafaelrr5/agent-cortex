# Other agents' session stores (for harvesting lessons)

Use this when asked to learn from recent Claude Code or jcode sessions. Everything
here is read-only.

| Agent | Where | Shape |
|---|---|---|
| Hermes | `$HERMES_HOME/state.db` | SQLite `sessions` + `messages`; see SKILL.md |
| Claude Code | `~/.claude/projects/<cwd-slug>/<uuid>.jsonl` (+ `<uuid>/subagents/*.jsonl`) | one JSON event per line; `type` user/assistant, `message.content` is a string or a list of blocks; `isMeta` marks injected turns |
| jcode | `~/.jcode/sessions/session_*.json` + a `.journal.jsonl` sibling | the `.json` is a snapshot that can be stale; the journal holds later turns and `tool_use` inputs. `~/.jcode/prompt-history.jsonl` lists typed prompts |

To see which account an agent runs as, look in `~/.claude.json` (`oauthAccount`) or
`~/.jcode/auth.json`. Print emails and labels only, never tokens.

## Procedure

1. Inventory with `scripts/harvest_agent_sessions.py --since <YYYY-MM-DD>`. It prints
   the first prompts and the last substantial reply per session, with secrets
   redacted, and says so plainly when no store or no recent session exists.
   `--selftest` checks the parser and redaction against fake stores.
2. Skip one-shot probes, empty sessions, runs that died on a spend/session-limit
   message, and N-times batch runs of the same prompt.
3. For the few substantive sessions, walk the jcode journal (or the Claude jsonl) for
   text and `tool_use` inputs. Stop once you can state the rule and its mechanism.
4. **Verify every claim against live state** before recording it: `git diff` for a
   claimed code fix, `grep -c -a <string> <binary>` for a binary patch, the CLI for a
   config change. A transcript is the other agent's self-report.
5. Route each lesson to the skill that owns its task class. If a line there
   contradicts the new evidence, edit that line in place.
6. Keep anything identifying an employer or client out of shared notes.
7. In the report, flag what the user must act on. Secrets pasted into another agent
   persist in plain text in its history files, so tell the user to rotate them.
   Uncommitted local fixes to Hermes itself can be overwritten by `hermes update`, so
   flag those too.
