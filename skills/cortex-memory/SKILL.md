---
name: cortex-memory
description: Use when recalling or saving durable facts with cortex.py. Query and write it well.
---

# Cortex memory

## Search

- Search before answering about a past decision, an environment quirk or "how do we do X".
- Send 2-6 keywords with the most specific identifier first
  (`release.sh STAGING_TOKEN`), not a full sentence. In `tests/eval`, keywords
  put the right fact first more often than questions do.
- Nothing useful? Retry once with synonyms or the other language, then say it is
  unknown. Do not fill the gap by inference.
- A result is a lead, not proof. Check paths, versions and flags before acting.

## Save

- One fact per `add`, understandable without the conversation, with the exact
  identifier, a `--project` and `--tags`: they link related facts in the results.
- Save what cost effort to learn. Skip task progress and anything a file already says.
- A fact turned out wrong: `supersede <hash> "<correction>"`. Never add a second,
  contradicting fact and never edit the old line.
- Never store credentials, tokens or personal data.

## By agent

- **Claude** already searches on its own with short keyword queries. Load this skill.
- **Agents that do not load skills**: copy the Search rules into the file they
  read at start (for example `AGENTS.md`).
- Do not inject search results before every prompt. A lexical hook that did this
  looked clean on `tests/eval`, but on a real store "please continue" pulled in
  unrelated facts.
