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
