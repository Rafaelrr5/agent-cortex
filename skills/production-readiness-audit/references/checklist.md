# Audit brief: checklist and hard rules

Each per-app subagent brief also carries: the live URL(s); the repo, with an
instruction to make a fresh clone in its own work directory (never touch shared
clones); the paths of earlier audit reports; which read-only access it may use
(database catalog queries, cloud `describe` and log reads, server status and logs);
and any review skills to load.

Verdict per item: PASS / FAIL / PARTIAL / UNKNOWN, with concrete evidence (HTTP
output, file:line, query result). What wasn't checked stays UNKNOWN.

1. **Logged-out access to private data:** the public client key against every exposed
   table (ask for a count with a one-row range), private API routes without a session,
   static directories served outside the app.
2. **Cross-user access:** every route that takes an id checks the owner; row-level
   policies are scoped to the owner.
3. **Self-escalation:** can a user write their own role, verified, paid, score, status
   or email fields? Check column privileges, triggers and server allow-lists.
4. **Secrets:** full-history secret scan of the repo; live JS bundles for anything
   beyond the public key; secrets as plain environment variables versus a secret
   manager; who can read them.
5. **Input validation and output escaping:** emails, HTML, uploads checked by magic
   bytes and size.
6. **Payments and anything of value:** confirmation only on the server (re-query on
   webhook, validate receipts), idempotent state changes, a client can't mark itself
   paid; certificates and grades can't be forged.
7. **Rate limits, abuse and spend ceilings:** login, signup email budget, writes, paid
   APIs, a billing budget.
8. **Transport and headers:** HTTPS, CSP, HSTS, frame options, nosniff, CORS, cookie
   flags. `curl -I` every host, static sub-paths included.
9. **Dependency vulnerabilities:** a vulnerability scanner plus the package manager's
   audit for production dependencies; framework version against its advisories.
10. **Backups and a tested restore;** is media and file storage covered?
11. **Monitoring:** uptime checked from outside the main host, error alerts, who gets
    notified, single points of failure.
12. **Deploy, rollback and test gate:** does a red test block a deploy on every deploy
    path? Stale revisions and preview URLs? A rollback path?
13. **Privacy law** (stricter rules when minors are involved): controller and contact,
    legal bases, retention, processors and international transfer, complete deletion,
    data export, statements that are false.
14. **Error handling:** stack traces or raw database errors shown to users; friendly
    error pages.
15. **Status of each finding from the previous audit.**

Hard rules for the subagent: strictly read-only (no database writes, accounts,
payments, emails, pushes, deploys or commits); logged-out probes under one request per
second and a few dozen in total; never print secret values or personal data (setting
names only, emails masked). Output: the report path, verdict counts, and the top five
fixes with severity, effort and the exact file or setting.
