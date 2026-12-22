---
name: hermes-cron-jobs
description: "Schedule Hermes cron jobs and prove they actually run."
version: 1.0.0
author: Rafael Rocha Ribeiro (github.com/Rafaelrr5)
license: MIT
platforms: [linux, macos, windows]
metadata:
  agent:
    tags: [hermes, cron, scheduling, gateway, automation, verification]
    related_skills: [hermes-messaging-channels, delivery-verification]
---

# Hermes cron jobs: schedule it, then prove it runs

## When to Use

- creating, editing or debugging a Hermes cron job (the `cronjob` tool or `hermes cron`)
- any recurring automation that must run unattended: sync, watchdog, digest, alert
- "the job exists but nothing happens"
- writing the script a script-mode (`no_agent`) job will execute

## The rule

**"Job created" is not evidence that the job works.**

Creating a job succeeds even when it will never fire (no gateway running) and even
when its script fails on the first tick. Both failures are silent. Never tell
anyone an automation is live until you have seen a real run produce the intended
effect.

## Sequence

### 1. Create the job

A script-mode job (`no_agent`) costs zero tokens: the script is the job, and its
stdout is delivered verbatim. Empty stdout means nothing is delivered. So make the
script **silent on the happy path** and loud only on a real problem. Printing
`{"wakeAgent": false}` is also treated as a silent run.

Scripts must live in `HERMES_HOME/scripts/`. The scheduler rejects paths that
resolve outside it, including symlinks.

### 2. Check the gateway before celebrating

The cron ticker is a thread **inside the gateway**. Without a gateway the job is
saved and inert.

```bash
hermes gateway status
```

If it is not running, install it as a service (`hermes gateway install`; on a
Linux server also `sudo loginctl enable-linger $USER`, or install the system
service). On Windows without admin rights the installer may fall back to a
Startup-folder login item, which only starts **after an interactive login**, not
at boot with the session locked. Tell the user: that is a real behavioural
difference. See `hermes-messaging-channels` for proving whether a login item
actually fired.

### 3. Trigger it, and read the result in the right place

```
cronjob(action='run', job_id='<id>')
```

The `last_status` returned by a manual `run` belongs to the **previous** run; the
new one executes asynchronously. Before triggering, check the job's state: resuming
a paused recurring job whose `next_run_at` is in the past can fire a catch-up on
the next tick. If a run is already in flight, use that run as the evidence rather
than starting a second one.

The real result is written to:

```
HERMES_HOME/cron/output/<job_id>/<timestamp>.md
```

Sort by time and read the **newest** file; older runs mislead. Typical statuses:
`silent (empty output)` (the happy path in script mode), `script failed` (with the
error), `ok` (ran and produced output).

### 4. Prove the effect, not the status

A run that did real work and a run that did nothing can both report
`silent (empty output)`, because the script only speaks on error. Check the
external artifact: the file written, the commit on the remote, the row in the
table. Status is a symptom; the artifact is the proof.

For delivery, read the exact run in `HERMES_HOME/cron/executions.db` read-only and
check its delivery outcome. `completed` alone does not prove delivery: `queued` is
still pending, `failed` failed, `not_configured` had no destination. Never write to
that ledger or to `jobs.json` to work around the CLI.

Look for unprocessed format literals in the output (`%s`, `{name}`, `%%`). They
are the signature of a string that silently failed to interpolate.

### 5. Confirm it fires on its own

A manual trigger only proves that the script runs. Wait for (or come back to) a
run whose timestamp matches none of your triggers. That is what proves the ticker
is alive.

### 6. Make sure something watches it

Ask: "if this job fails at 3 a.m., what will notice?" If the answer is nothing,
add it to a watchdog in the same piece of work. A runnable one is in
[`crons/cron-health-watchdog`](../../crons/cron-health-watchdog). It reports
errored jobs, overdue jobs, a dead ticker, and pg_cron/pg_net failures, and it
alerts once per change.

- A service that answers `202` and works in the background never fails for its
  caller. Check the artifact it should produce, not the HTTP status.
- A new artifact check needs a start date, or it raises false alarms for the time
  before the automation existed.
- An overdue one-shot job that never ran shows up as "late". Ask before deleting it.

For a one-off read-only audit of every job, see
[`references/cron-health-audit.md`](references/cron-health-audit.md).

## "Alert only on what's new"

Keep the set of already-seen keys in a durable working directory, never in a
scratch or temp folder that gets pruned (pruning makes the alert resend everything).
Prove three paths before scheduling:

1. First run prints the baseline. Show it to the user, so the first scheduled tick
   is legitimately silent.
2. An immediate second run prints nothing.
3. Remove a few keys from the state by hand and run again: exactly those come back.

Without the third test, "silent" cannot tell working dedup from broken detection.

## Agent jobs that are silent on success

A one-shot job that only checks that something landed should end with `[SILENT]`
when all is well and speak only when there is a problem or something the user
must act on. Write that into the prompt when you create the job.

A job that skipped (busy machine, cap reached) and a job that did nothing at all
deliver the same silence, and the user finds out days later. Make the prompt
append one line per run to `HERMES_HOME/work/<task>/runs.log` (time, action taken
or reason for skipping) before answering `[SILENT]`. Then measure the external
effect yourself after the first two scheduled runs. If it is missing, pause the
job until you find the cause, so a capped action is not duplicated.

## Jobs that wait for one event

A watcher for a single event (a deploy, a machine coming back, a result file) needs a
finite `repeat`, about two or three days of ticks. A script cannot remove its own job:
marking the state `done` only silences it, and with no limit it keeps firing.

When an agent has to react to a state file, do not wake it on every tick to read that
file. Put a gate script in front that prints `{"wakeAgent": false}` while the state is a
quiet one, plus a heartbeat wake every few hours. In one measured week, four ungated
watchers woke a large model 207 times and only 7 of those had anything to do.

## Waiting for a deadline on a public site

For enrolments, calls for papers and other short windows:

1. **Read the publishing history before choosing the frequency.** The dates of past
   years' notices tell you when to look and how long the window stays open. On a
   WordPress site the REST API answers this without a browser:
   `/wp-json/wp/v2/posts?search=<term>&_fields=id,date,link,title` and
   `/wp-json/wp/v2/media?search=<term>&_fields=date,source_url` for uploaded PDFs.
2. **One script, three outputs:** a new matching post, a reminder about two days before
   it closes, and an error only after two failed fetches in a row.
3. **Add fixed reminders on the typical dates**, computed before the fetch, so they go
   out even when the site is down. Several overdue reminders become one message.
4. **First run is a silent baseline.** Mark existing posts as seen and clear any deadline
   parsed from an old one.
5. **Make the date a parameter** (`main(today=None)`) and prove each reminder fires once.

## Long work with a daily quota

A batch capped per day (free API calls, renders) does not fit in one agent run. Write an
idempotent worker that skips finished items and records spent quotas. The cron agent
runs shortly after the quota resets, fixes failures from the log, relaunches the worker
detached under a lock (`nohup setsid flock -n <lock> python3 worker.py &` on Linux) and
does not wait for it. It speaks only when something new was delivered and removes the
job after the last item. Run the worker once when you create the job, or the first day's
quota is lost.

## Script language: prefer Python, especially on Windows

The scheduler runs `.sh`/`.bash` through **bash** and every other extension through
**Python** (a `.cmd` would be handed to Python and break). On Windows the gateway
can be spawned with a narrower PATH than the user's shell, and a `.sh` script that
works in the terminal fails in cron with:

```
Cannot run .sh/.bash script: bash not found on PATH.
```

Writing the script in Python removes the dependency. Inside it, resolve external
binaries by absolute path; `shutil.which("git")` can fail for the same reason.

The script runs on the Python that Hermes uses, which may lack third-party
packages and should not have them installed into it. A script that needs one can
test the `import` and re-execute itself under a system interpreter that has it,
guarding against a re-exec loop with an environment variable.

Never hard-code the Hermes venv path (`installs/<id>/environments/<hash>/...`) in a
`.sh` wrapper. Each update builds an environment with a new hash and the job dies
with exit 127. Point the job at the `.py` directly: the scheduler already runs it
with Hermes's current Python. Outside cron, read the environment from
`installs/<id>/facts.json`.

A script that imports the Hermes core can relaunch itself: the bootstrap may
finish a pending update and re-exec the same script on another interpreter, which
loses stdin and can start a duplicate process. If the script never installs
dependencies, set `os.environ.setdefault("HERMES_DISABLE_LAZY_INSTALLS", "1")`
before the first core import. The scheduler sets it for the scripts it launches
on managed installs; a script you start yourself does not get it.

### Minimal shape

```python
import subprocess, sys
from pathlib import Path

GIT = r"C:\Program Files\Git\cmd\git.exe" if sys.platform == "win32" else "/usr/bin/git"
REPO = Path(__file__).resolve().parent / "repo"   # or an absolute path; never rely on cwd

def main():
    r = subprocess.run([GIT, "-C", str(REPO), "status", "--porcelain"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print(f"git status failed: {r.stderr.strip()[:300]}")   # loud: delivered
        return 1
    return 0                                                     # silent: nothing delivered

if __name__ == "__main__":
    sys.exit(main())
```

## The same job on a PC and on a server

Keep **one** script that runs on both. Branch on `os.name == "nt"` only for paths,
and pass Windows-only `creationflags` only on Windows. Job ids differ per machine,
so look jobs up by name. When a job moves to the server, **pause the copy on the
PC**: two machines running the same job duplicate every delivery and commit. For a
repo the job writes to, set `git config core.autocrlf input` on Linux, or one
CRLF/LF mismatch shows the whole file as modified.

## Completion notices arrive late and out of order

Runs started with `action='run'` report back asynchronously. The notices can arrive
**minutes later** and **out of chronological order**, so a failure you already fixed
can show up after a later success. Compare the run's timestamp with the time of
your fix before reacting. A run older than the fix is history, not a regression.

## Alert → act: a script gate in front of an agent

When an alert should trigger an investigation, not just a notification, put a
cheap script in front of an agent job:

1. **The script is the gate and the queue.** It runs the detector and keeps
   incidents in a durable file. Empty queue: print `{"wakeAgent": false}` (zero
   tokens). Otherwise print the incidents with ids.
2. **Acknowledge only after handling.** The agent runs `<script> --ack <id>` after
   fixing and verifying, judging it non-actionable, or handing it to a human. An
   unacknowledged incident wakes the agent again next tick, because an agent run
   can die.
3. **Cap the retries.** After N wake-ups, mark it given up and report it as
   unresolved, so a broken agent cannot loop forever.
4. **Prove every path before calling it done:** empty → no wake; seeded incident →
   printed; ack → gone; retry cap → given up and gone.

### "Do it when they send the material"

A request that waits on input from a third party becomes a gate job in the same
turn, not a promise to remember. A template is in
[`templates/wait_gate.py`](templates/wait_gate.py).

- Write the request and everything known so far into
  `HERMES_HOME/work/<task>/BRIEF.md`. The cron run starts with no chat context.
- Read the channel's message store read-only, only messages from that contact,
  after a cutoff kept in the task's state file.
- Wake only after a quiet window (about 20 minutes since the last message).
  Material often arrives as a burst; waking mid-burst builds from half of it.
- A message that is not the material: the agent acks it, logs a line and answers
  `[SILENT]`. The material: build, verify, then ack. Cap retries as above.
- The job's agent does not reply to the third party; it delivers the result to
  the user.
- Prove the paths with seeded state and a copy with the quiet window set to 0.
  Say where the gate is blind (material sent in a group instead of the direct chat).
- If you end up doing the work by hand in the session: pause the job first, do the
  work, run the ack as its own command and check it prints `{"wakeAgent": false}`,
  then resume. An ack chained with `&&` after a step that can fail never runs, and
  the resumed job wakes the agent to redo everything.

### A doctor for every job

The same gate can watch all jobs and wake an agent that repairs them instead of only
reporting. It worked with these rules:

- Flag enabled jobs whose `last_status` is `error`, and script-mode jobs whose newest
  output looks like an error (`Traceback`, `HTTP Error`). A script that catches its own
  exception and prints it still ends as `ok`, so its messages need one of those markers.
- A gate that prints `{"wakeAgent": false}` also hides a broken collector inside it: the
  job reads `ok` for days. Have the gate write a small health file when a problem
  persists, and let the doctor read it.
- A source that blocks now and then (403, 429) gets a retry with backoff and alerts on
  the second failed run, not the first.
- When a collector reads several sources, catch errors per source. One failing must not
  stop the others.

## Monitor mode: a failed agent run consumes the change

In monitor mode (`monitor_script` / `monitor_url`) Hermes hashes the source output
and persists the new hash **before** the agent runs. If that agent run dies
(provider overloaded, timeout), the run is recorded as failed once. After that,
every tick reads `no_change (agent run suppressed)` until the observed output
changes by itself. A supervisor can sit blind for hours this way.

Mitigations:

- For operational, recoverable work, include something in the monitor output that
  changes until the work is acknowledged (an ack-gated queue as above). A time
  bucket (`int(time.time() // 1800)`) can serve as a stopgap, with a retry cap.
- **Never** use a time bucket for items waiting on a human. An unchanged approval
  request would wake a model every 30 minutes with nothing it can do. Send the
  decision once and re-evaluate only on a human reply or a material change. A
  timer tick is never authorization.
- Do not pin a decision-making monitor to a single provider with no fallback.

A manual `action='run'` goes through the same gate. If the monitor output has not
changed, it returns `no_change` within seconds and does nothing. To redo the work
now, run the job's step by hand or through a one-off job without a monitor.

To diagnose "the cron didn't act": the `executions` table in `cron/executions.db`
shows the failed run among the completed ones. The output folder shows only
`no_change`, which hides it.

## Editing an existing job's prompt

`action='update'` with a prompt replaces the whole prompt, and `list` shows only a
100-character preview. Read the full prompt in `HERMES_HOME/cron/jobs.json` first,
write the complete new version from it and send it in one call. Never send
placeholder text to fill in later: the job runs with it and the original is gone.

If a prompt was already overwritten, the original text survives in the session
history in `HERMES_HOME/state.db`, as the argument of the `create` or `update`
call. Open it read-only (`mode=ro`), search for a phrase from the start of the
prompt and take the longest match, then restore it with `update`.

## Pitfalls

- Long chained one-liners in the verification step can trip the terminal tool's
  payload guard (`command parser limit or malformed executable payload`). Run
  checks as short separate commands. A long Python heredoc whose text mentions
  gateway control words can be refused for the same reason: write it to a file and
  run the file.
- `hermes cron run <id>` from the CLI runs the job synchronously. In a foreground
  terminal call, a long agent job is killed by the terminal timeout after its
  external effect started but before it verifies and reports. Use
  `cronjob(action='run')` or a background terminal.
- "The model did not respond" across several jobs in the same minute is often the host,
  not the provider: a build or render eating memory. Check `errors.log`, `uptime` and
  `free -m` for that window first. Demoting the heavy process is the fix; see
  [`references/cron-health-audit.md`](references/cron-health-audit.md).
- Reading a price or status from a product page: use the page's JSON-LD block
  (`application/ld+json`) before a regex over the visible sentence. The wording changes
  with stock and store; the block is meant for machines.
- `memory_char_limit` and similar settings are read at session start; a change via
  `hermes config set` does not apply to the session already running.
- A one-word reply in a new chat ("b", "yes") is often an answer to a question a
  cron alert asked, and cron deliveries may not show up in session search. Read
  the newest files in `cron/output/*/` first. When an alert asks a question, label
  the options with letters and restate each action, so a one-letter reply is
  executable on its own.

## Verification

Done means all of these, observed rather than assumed:

1. `hermes gateway status` shows a running gateway.
2. The newest `cron/output/<job_id>/*.md` shows the expected status.
3. The external artifact exists and is newer than your change.
4. One run fired by the schedule, not by you.
5. A watchdog would report this job if it started failing.
