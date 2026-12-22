# Read-only cron health audit

Use when asked "which crons are failing or overdue". Nothing here writes: no
`run`, no `update`.

1. `hermes cron list` for the enabled jobs, then read `HERMES_HOME/cron/jobs.json`
   for `last_status`, `last_error`, `next_run_at`, `failure_streak` and `script`.
   Overdue means enabled with `next_run_at` more than 30 minutes in the past.
2. `last_error` can be stale. A job whose `last_status` is ok but whose error text
   is old (timeout, 429, missing credentials) already recovered. Report it as
   recovered, not as a problem.
3. For every job in error, list `cron/output/<job_id>/` by time and walk back to the
   first run of the streak. That run holds the real output. Later runs of a deduped
   alert can fail with empty stdout, so the newest file never says why.
4. A gap with no runs for every job at once is the machine asleep or the gateway
   down, not N broken jobs. Check the gateway log for the same window, and say
   "probably asleep, not confirmed" unless a log proves it.
5. Search the scripts directory and the `script`, `monitor_script` and `prompt`
   fields of `jobs.json` for hard-coded `installs/<id>/environments/<hash>` paths.
   A Hermes update changes the hash and the job dies with exit 127. Resolve the
   environment from `installs/<id>/facts.json` instead: picking the newest venv by
   modification time can tie and choose the stale one.
6. Write the findings to a file in a durable working directory, not only to chat.

## When a heavy process starves the gateway (Linux)

Several jobs time out in the same minute while the provider is fine. Run the heavy
workload so that the kernel sacrifices it first:

```bash
systemctl --user set-property --runtime work.slice MemoryHigh=6G MemoryMax=8G
systemd-run --user --scope --quiet --slice=work.slice \
  choom -n 800 -- nice -n 19 ionice -c3 <command>
```

- `nice` and `ionice` cover CPU and disk only. Memory is the usual cause: `MemoryHigh`
  throttles the whole slice, `MemoryMax` is the hard stop. Size both to your machine.
- `choom -n 800` makes the OOM killer pick the build before the gateway. An unprivileged
  user can raise the score, not lower it.
- For a process already running: `renice -n 19 -p`, `ionice -c3 -p`, `choom -p <pid> -n 800`.
  The memory cap applies only to processes started inside the slice.
- Prove it from inside: `nice` prints 19, `/proc/self/oom_score_adj` 800,
  `/proc/self/cgroup` names the slice, and the exit code still reaches the caller.
