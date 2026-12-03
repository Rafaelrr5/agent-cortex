# Operating a Kanban board from a foreground session

When the user asks "what's blocked / what do you need from me", you are the
operator. Check every flag below with `hermes kanban <command> --help` on the
installed version.

## Triage sequence

1. `hermes kanban boards list`, then for each relevant board
   `hermes kanban --board <slug> list --status blocked` and `show <id>` per card.
   `list` is board-scoped: "nothing blocked" on the wrong current board means
   nothing. Read the latest summary, last comment, events and runs, not only the
   title.
2. Classify each blocker before asking the user:
   - **operator repair**: missing worktree, credentials available through an
     authorized source, stale claim, judge deadlock. Fix it yourself.
   - **human decision**: product, policy, scope or risk the worker must not
     invent. Batch all of these into one message, never one question per card.
   - **finished with a qualification**: acceptance evidence is complete and the
     only blocker is a harmless side effect. Close or waive it explicitly.
3. Unblock with a reason that carries the decision and the next step:
   `hermes kanban unblock <id> --reason "<decision or fix + what the worker does next>"`.
   The reason is recorded as a comment and the worker resumes from the thread;
   a bare unblock often makes it ask again.
4. Re-read `--status blocked`, `ready` and `running`. Zero blocked is the goal;
   `ready` can just mean the assignee is at its concurrency cap.
5. Let the dispatcher claim ready work. Use `hermes kanban dispatch --max N`
   only when dispatch is off or demonstrably stalled.

## Recurring cases

- **Budget exhausted.** Read `show`, `runs` and the worker log; the last turns
  often hold complete evidence. If the criteria are met, close it:
  `hermes kanban complete <id> --result "<verified facts>" --summary "<handoff>"`.
  If the work is unfinished, raise `agent.max_turns` on the card's assignee
  (`hermes -p <assignee> config set agent.max_turns 150`), read it back, then
  unblock with a reason that says so.
- **Goal-judge deadlock on a planner card.** `hermes kanban unlink <planner> <child>`
  for each child (unlink recomputes readiness), then `hermes kanban archive <planner>`.
  The graph survives.
- **Worker blocked on credentials.** Provision the token in the worker's own
  home (see SKILL.md section 4), verify under `hermes -p <assignee>`, and unblock
  with a reason that states the fix so the worker does not re-check from memory.
- **Workspace does not exist.** Workspace validation runs before the worker
  starts, so "create the worktree if absent" in the card body is never reached.
  Create the worktree and branch yourself, check `git status --branch` in that
  path, then unblock. Prefer deterministic names such as `wt/<task-id>`.
- **Spawn fails with no default workdir.** Set one per board with
  `hermes kanban boards set-default-workdir <slug> <repo>`, or pass
  `--workspace` on each card.
- **Repeated block on the same reason.** After a few block/unblock cycles a
  card moves to `triage`, which `unblock` does not accept. Fix the cause rather
  than cycling.

## `hermes kanban create` details that bite

- `--workspace` takes `scratch`, `worktree`, `worktree:<path>` or `dir:<path>`;
  a bare path is rejected.
- `--parent` and `--skill` are repeatable flags, not lists.
- `--json` returns the new id for chaining; `--idempotency-key` makes retries safe.
- Pass long bodies as a subprocess argument list, not through a shell string.

## Reading the board database directly

Use it to audit what a card produced when the CLI is not enough. Open read-only
so you never take a write lock from the dispatcher, and never write to it.

- The board lives in the root Hermes home, shared by all profiles. The
  `default` board is `<root>/kanban.db`; named boards are
  `<root>/kanban/boards/<slug>/kanban.db`. The active slug is in
  `<root>/kanban/current` (absent means `default`).
- Tables: `tasks` (`id`, `title`, `body`, `assignee`, `status`, `result`,
  `workspace_path`, `branch_name`, timestamps as Unix epoch integers),
  `task_comments` (`task_id`, `author`, `body`, `created_at`), `task_events`,
  `task_runs` (`task_id`, `profile`, `status`, `worker_pid`, ...).
- Reviewer verdicts and read-backs usually live in `task_comments`, which says
  more than `result`.
- Search title and body: the root card a user wrote often lacks the keywords
  that the planner's child cards carry. The planner's `result` usually names
  the child ids.

```python
import sqlite3
c = sqlite3.connect("file:<path>/kanban.db?mode=ro", uri=True)
c.row_factory = sqlite3.Row
q = """select id, title, status, assignee, substr(result, 1, 800) r from tasks
       where lower(title || ' ' || coalesce(body, '')) like ? order by created_at"""
for t in c.execute(q, ("%keyword%",)):
    print(dict(t))
    for cm in c.execute("select author, body from task_comments where task_id = ? "
                        "order by created_at", (t["id"],)):
        print("  ", cm["author"], cm["body"][:300])
```
