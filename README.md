# agent-cortex

Long-term memory and working discipline for coding agents.

An agent's context window is short-term memory. Everything it learned about your
stack dies when the session ends, so you explain the same procedure again next
week. This repo is the part that survives: a single-file memory store, 46
working procedures, five scheduled-job examples, four Hermes setups, a dashboard
panel and a separately credited collection of skills by other authors.

The original procedures are extracted from my daily setup with client-specific
material removed. The runnable examples use isolated fixtures rather than live
accounts. Third-party skills stay in their own directory with their upstream
licenses and authors intact.

---

## `cortex.py` — memory that outlives the session

One file, Python standard library, SQLite. Embeddings optional.

```bash
python cortex.py add "Scheduled jobs written as .sh fail silently on Windows: \
the scheduler spawns with a narrow PATH and cannot find bash" --category gotcha

python cortex.py search "my cron job does nothing and reports no error" -n 5
python cortex.py search "release steps" --related 3  # then facts sharing project + tag
python cortex.py supersede <hash> "the corrected version of that fact"
python cortex.py stats
python cortex.py serve                               # optional, see below
```

Three decisions make it work, and all three were measured rather than assumed.

**Memory travels as text, never as a binary.** `facts.jsonl` is the source of
truth and goes in git with `merge=union`. The SQLite database and the vectors are
derived and gitignored. A jsonl → db → search roundtrip returns bit-identical
scores, and `UNIQUE(content)` absorbs merge duplicates on its own. This is what
makes syncing across machines safe: a live SQLite file in git corrupts through
its WAL sidecars, but text always rebuilds.

**Embeddings lead the ranking; lexical search is only a tiebreak.** Measured
recall@5 over a 40-query set:

| Ranking | Exact token | Paraphrase | recall@5 |
|---|---|---|---|
| Lexical only (FTS5 bm25) | 100% | 0% | 57% |
| Embeddings only | 100% | 43% | **100%** |
| Naive RRF fusion | 100% | 14% | worse than either |

The fusion row is the interesting one. FTS5 is confidently wrong on paraphrase,
and a rank-based fusion has no way to discount that confidence, so adding a
second signal made the system worse. Lexical now enters only above a 0.85 floor,
as a tiebreak for exact identifiers like `createServiceRoleClient`, at weight
0.15.

Without embeddings, facts are ranked by the share of the query they cover,
weighted by word rarity. Project, tags, plurals and the words inside identifiers
all match.

`python tests/eval_search.py` runs the labelled benchmark (add `--model` for
semantic search). Check a ranking change on your own facts too: one that won
there lost on a real store and was dropped.
[`skills/cortex-memory`](skills/cortex-memory) has the search and save rules for
agents.

**Semantic search is slow because of the model, not the search.** Every call is a new
process that loads the model again. `python cortex.py serve` keeps it in memory, and
`search` uses it on its own while it runs. On a busy 2-core Arm server with the 66-fact benchmark, five searches
took 23 to 46 s without it and ten took 0.9 to 1.7 s with it. The service holds about
1.5 GB of memory, listens on this machine only, and asks for a random token stored in
`serve.json` (add that file to `.gitignore` if `CORTEX_HOME` is a git repo). Stop it and
search still works, at the old speed. It exits when `cortex.py` changes, so run it under
something that restarts it, such as a systemd user unit with `Restart=always`.

The first embedding of a large store is slow: 1,024 facts took 66 minutes on that same
busy server, at a steady 1.9 GB of memory. It saves as it goes, so if it is interrupted
the next search continues from there. Running `rebuild` again starts over.

When a fact holds the words you typed but the ranking missed it, search lists it apart,
under the results. Embeddings miss rare names. In the private version this was ported from,
that extra line beat the fifth result 17 to 7 in a blind comparison with one judge; this
port has unit tests but has not been measured on a large store.

**Facts are superseded, never edited.** A wrong fact that was silently rewritten
cannot be audited, and it returns through the next sync. `supersede` keeps the
old row, marks it, and points it at the replacement.

There is also a lesson in what the ranking *does not* do: the machine a fact came
from is a weak tiebreak, worth −0.02, and never a filter. At a 0.55 multiplier,
the correct fact for a query fell 54 positions. The cause is conceptual: the
device field records *where a path exists*, not where the knowledge matters. Only
absolute paths are genuinely machine-specific.

Without `fastembed` and `numpy` installed, search degrades to lexical and says
so. It never crashes for a missing optional dependency.

---

## `skills/` — 46 procedures

Markdown documents, readable by a human and loadable by any agent that supports
skill files. They encode the checks, not the happy path.

### Verification and judgement

| Skill | What it is for |
|---|---|
| [`measurement-validity`](skills/measurement-validity) | Before trusting a number that will drive a decision, check the instrument that produced it. |
| [`recall-and-claim-verification`](skills/recall-and-claim-verification) | Asked to resupply something you produced before? Verify it still exists and still says that, rather than recalling it. |
| [`delegated-agent-supervision`](skills/delegated-agent-supervision) | Supervising a dispatched agent: fence the scope, then verify against the tree instead of the agent's report. |
| [`worktree-analysis`](skills/worktree-analysis) | Read a long-dirty tree, cluster it by time and authorship, and decide *whether* each cluster deserves a commit at all. Ships a forensics script. |
| [`commit-work`](skills/commit-work) | Turn a dirty tree into clean commits written in the voice that repo's log already speaks, learned from the log each run. |

### Delegation and parallel work

| Skill | What it is for |
|---|---|
| [`delegate-coding-task`](skills/delegate-coding-task) | Fence a coding task before handing it over: allowed files, forbidden files, and an explicit order to stop outside the fence. |
| [`parallel-agent-fanout`](skills/parallel-agent-fanout) | Fan one job out to several concurrent agents on a single repo without them overwriting each other. |
| [`agent-config-sync`](skills/agent-config-sync) | Share hooks and scheduled jobs between machines without a pull on one silently breaking the other. |

### Deployment and infrastructure

| Skill | What it is for |
|---|---|
| [`static-site-vps-deploy`](skills/static-site-vps-deploy) | Ship a static site to nginx on a VPS, with a backup and a smoke test that actually loads the page. |
| [`github-pages-deploy`](skills/github-pages-deploy) | Publish a static site or client-side game to GitHub Pages, including the path traps. |
| [`domain-dns-cutover`](skills/domain-dns-cutover) | Move a domain to new hosting and verify at the authoritative nameserver, not at your resolver's cache. |
| [`custom-domain-email`](skills/custom-domain-email) | Own-domain email: SPF, DKIM, DMARC, and diagnosing why mail lands in spam. |
| [`supabase-auth-debugging`](skills/supabase-auth-debugging) | Login, OAuth and email-link failures, diagnosed by symptom rather than by guesswork. |
| [`production-readiness-audit`](skills/production-readiness-audit) | Is a live app ready? Secrets listed by name only, old preview revisions that still hold production keys, a backup that counts only after a restore drill, and the test gate inside the build every deployer uses. Includes the blocker list for opening a single-user app to strangers. |
| [`disk-space-reclaim`](skills/disk-space-reclaim) | A disk filling up: map what must not break first (running processes, services, paths scheduled jobs use), then delete only what regenerates. Linux and Windows. |

### Running Hermes

Operating notes for [Hermes Agent](https://github.com/NousResearch/hermes-agent),
checked against v0.21 (later additions against the main branch, last on
22 December 2026). Behaviour that changes between releases says so and points
at the source file to re-read.

| Skill | What it is for |
|---|---|
| [`hermes-cron-jobs`](skills/hermes-cron-jobs) | "Job created" is not "job runs". Prove a scheduled job fires on its own and has the intended effect, including the monitor-mode trap where one failed agent run silences a watcher for hours, and gates that stop a watcher from waking a model for nothing. |
| [`hermes-provider-credentials`](skills/hermes-provider-credentials) | Several accounts per provider: pool vs fallback chain, why the pool is always tried before the chain, why per-request rotation destroys the prompt cache, backup accounts that die while idle, and why a named profile is not an isolated account. |
| [`hermes-messaging-channels`](skills/hermes-messaging-channels) | Connect Telegram or another chat app: allowlist before token, one token per poller, and proving the gateway really starts at boot (a measured five-day silent death, plus a Windows watchdog task). |
| [`hermes-on-oracle-free-tier`](skills/hermes-on-oracle-free-tier) | An always-on Hermes on Oracle's Always Free Arm VM: the current limits, "out of host capacity", idle reclamation, hardening and the reboot test. |
| [`agent-tool-hooks`](skills/agent-tool-hooks) | A rule in a prompt is a request; a pre-call hook is enforced. Two working hooks (rewrite every terminal call to background, refuse force-pushes to shared branches), the wire format checked against source, and the read-the-wrong-key bug that looked healthy for weeks. Seven tests. |
| [`hermes-session-forensics`](skills/hermes-session-forensics) | "My messages disappeared": prove from the session store whether anything was deleted or only rewound out of view, name the trigger from the logs, and recover by export. Ships a session-harvest script with a self-test. |
| [`hermes-core-patching`](skills/hermes-core-patching) | Fix Hermes' own source while running from it: reproduce outside first, re-read before every edit, baseline in a shared clone, test with the project runner, report the change as a carried patch, and update an install that carries some. |
| [`hermes-dashboard-plugins`](skills/hermes-dashboard-plugins) | Build a dashboard tab with zero core patches: folder layout, the opt-in enable, when the API mounts without a restart and when it needs one, and review lessons for plugins that touch credentials. |
| [`hermes-profile-fleet`](skills/hermes-profile-fleet) | A small team of specialist profiles on one Kanban board: non-overlapping roles, the minimum toolsets each needs, one dispatcher. Model choice is the assignee, because upstream declined automatic difficulty routing. |
| [`session-review-loop`](skills/session-review-loop) | Read many past sessions out of band, find what keeps going wrong, and propose memory or skill fixes with the evidence attached. Nothing is applied until a human says yes. Ships a read-only digest script with a self-test. |
| [`agent-behavior-diagnosis`](skills/agent-behavior-diagnosis) | "It got dumber": check reasoning effort, forced hooks, a full memory and rule wording before blaming the model, and name which fix cured which symptom. |

### Planning

| Skill | What it is for |
|---|---|
| [`premortem`](skills/premortem) | Run a premortem on any plan with consequences without being asked, then turn its early signals into a scheduled check that only speaks when a number crosses a line. |

### Windows

| Skill | What it is for |
|---|---|
| [`windows-background-process-hygiene`](skills/windows-background-process-hygiene) | Console windows flashing on your desktop: find the real spawn chain and make it windowless. Includes the debugging narrative, wrong first hypothesis included. |
| [`windows-performance-tuning`](skills/windows-performance-tuning) | A slow Windows box, tuned along the whole latency chain instead of one setting. |

### Frontend, design and stakeholders

| Skill | What it is for |
|---|---|
| [`frontend-render-performance`](skills/frontend-render-performance) | A UI that gets slower the longer it runs: find the O(n) work hiding in an event handler. |
| [`brand-retrofit`](skills/brand-retrofit) | Apply a brand to code that already exists, without a rewrite and without a screenshot lying to you. |
| [`clickable-concept-prototype`](skills/clickable-concept-prototype) | A clickable phone-frame HTML mockup, built to get a decision out of a non-technical stakeholder. |
| [`stakeholder-decision-elicitation`](skills/stakeholder-decision-elicitation) | Get an actual decision from a non-technical owner over chat, instead of another "looks good". |

### Getting started and reading code

| Skill | What it is for |
|---|---|
| [`first-run-onboarding`](skills/first-run-onboarding) | A non-technical person's first Hermes session: safe defaults, the two honesty skills, and a six-question interview saved to memory so the next conversation starts knowing them. |
| [`new-project-scaffolding`](skills/new-project-scaffolding) | Start a new project inheriting the conventions the rest of your work already uses. |
| [`codebase-inspection`](skills/codebase-inspection) | Size up an unfamiliar codebase: lines, languages, test-to-source ratio. |
| [`blocked-page-recovery`](skills/blocked-page-recovery) | A fetch that returns 403, 429, a paywall or a bot wall, and what to try in what order. |
| [`browser-session-via-cdp`](skills/browser-session-via-cdp) | Drive a browser where the user is already logged in, through the DevTools protocol: why Chrome now ignores the debug port on the default profile, a dedicated profile with one manual login, and handing captchas back to a human. |

### Runnable verification examples

| Skill | Decision and observed check |
|---|---|
| [`delivery-verification`](skills/delivery-verification) | A completed checklist must cover the stated acceptance criteria. Two fixture tests cover accepted and refused records; a recorded claim still needs independent evidence. |
| [`isolated-worktree-testing`](skills/isolated-worktree-testing) | Capture staged and unstaged changes before creating the test worktree. Four tests verify source preservation and refusal of untracked files, submodules and an existing target. |
| [`agent-branch-integration`](skills/agent-branch-integration) | Check ancestry without merging or pushing. Three disposable-repository tests pass; ancestry alone does not establish compatibility. |
| [`contrastive-refactor-demo`](skills/contrastive-refactor-demo) | Compare the same four inputs before and after. The fixture has one failure before and zero after; a deliberately regressed implementation makes the audit fail. |
| [`multi-layout-preview`](skills/multi-layout-preview) | Render both layouts and check the browser console and marked text containers. Both fixtures pass; injected console errors and clipping each fail. Requires optional Playwright and Chromium. |
| [`windows-desktop-automation`](skills/windows-desktop-automation) | Test the native argument boundary rather than trusting a command string. Thirteen PowerShell argv round-trips and four stubbed focus scenarios pass without controlling a real desktop window. |
| [`single-source-training-materials`](skills/single-source-training-materials) | Generate slides, summary and quiz from one authored fixture. Self-test verifies shared-source updates, escaping and rejection of three invalid inputs. |

These checks ran locally on Windows with Python 3.12.10. They establish the
fixture behavior, not production readiness, cross-platform coverage or a
performance benchmark. Each directory contains its commands and limitations.

A real screenshot from the two-layout fixture check:

![Card-layout fixture rendered in headless Chromium](skills/multi-layout-preview/outputs/a-cards.png)

The thread running through all of them: **an agent's closing message is a
self-report, not evidence.** "Implemented and tested" routinely means one file
written and nothing run. Every skill ends with a verification section naming the
command whose real output would prove the claim.

## `crons/` — scheduled-job examples

These are standalone local examples, not exports of an active scheduler. Every
scheduler recipe is disabled by default; nothing registers or runs a job for you.

| Example | Failure the example prevents |
|---|---|
| [`conflict-aware-git-sync`](crons/conflict-aware-git-sync) | A conflict silently overwriting local work, or a sync committing someone else's staged files. Only explicit owned paths may be committed; there is no push operation. |
| [`change-gated-monitor`](crons/change-gated-monitor) | An assistant waking itself again after replying, or losing its baseline during an outage. The wake identity tracks requests, not replies. |
| [`approval-aware-retry`](crons/approval-aware-retry) | A human approval gate turning into permission merely because time passed. Operational retries have a cooldown and limit; processing is simulated locally. |
| [`cron-health-watchdog`](crons/cron-health-watchdog) | A failing or stalled scheduled job nobody notices: errored and overdue Hermes jobs, a dead scheduler, and pg_cron jobs that "succeeded" while the HTTP call behind them returned 500. Alerts once per change; a broken source is reported, never silent. |
| [`durable-follow-up`](crons/durable-follow-up) | An unresolved obligation disappearing when it ages out of a rolling scan window. Explicit evidence resolves it; replay-safe state retains the decision. |

All 29 tests pass, including CLI lifecycles and disposable local Git remotes.
State assumes one writer. Output on stdout is not a delivered notification;
connecting a real scheduler or destination is a separate, explicit operation.

## `setups/` — daily Hermes configuration

[`wezterm-hermes`](setups/wezterm-hermes) starts Hermes when WezTerm opens or a
new tab is created, then restores each tab's own conversation on normal restart.
The copy uses configurable paths and ships no live session state. Thirteen tests
execute the actual Lua with temporary files; a separate probe checks the native
Hermes breadcrumb writer. GUI relaunch is explicitly not claimed as verified.
The setup guide includes installation, failure recovery and persistence limits.

[`hermes-oauth-keepalive`](setups/hermes-oauth-keepalive) fixes "my Hermes
providers break every week". Backup Claude/ChatGPT accounts sit unused under
`fill_first`, their refresh tokens expire after a few idle days, and failover
finds nothing alive. A daily no-agent cron refreshes every Hermes-owned OAuth
account and alerts only when one needs a new login. One command installs it:
`python oauth_keepalive.py --install --deliver telegram`. Five tests run the real
CLI against a fake pool; it also ran against live accounts on Windows and Ubuntu.
The guide is in Portuguese.

[`hermes-link`](setups/hermes-link) keeps two Hermes machines on the same OAuth logins,
sessions and one shared folder. Only one side refreshes tokens, because the refresh
tokens are single-use.

[`hermes-pool-balance`](setups/hermes-pool-balance) moves the account whose weekly quota
expires first to the front of the pool, so quota is used instead of lost at the reset.
Open chats keep their account and their prompt cache.

## `plugins/` — Hermes dashboard panel

[`modelos-contas`](plugins/modelos-contas) adds a "Modelos e Contas" tab to the
Hermes dashboard: provider order (the first one becomes the default model), fallback
chain, account priority and block/release per provider, and live usage limits for
Claude, ChatGPT and Kiro subscriptions, in one screen. It is
the visual model picker for people running Hermes in a terminal instead of the
desktop app. Self-contained in its folder; the UI is in Portuguese.

```bash
hermes plugins install Rafaelrr5/agent-cortex/plugins/modelos-contas --enable
hermes dashboard   # then open http://127.0.0.1:9119/modelos-contas?profile=default
```

## Useful skills by other authors

These are curated upstream copies, **not my work**. They are kept separate from
`skills/`, pinned to specific commits and retain their original notices. Read the
[usage guide](third_party/README.md), [licenses and attribution](THIRD_PARTY_NOTICES.md)
and [per-file provenance](third_party/manifest.json) before reuse.

| Skill | Author / maintainer | Why it is included | License |
|---|---|---|---|
| [Ponytail](third_party/ponytail/SKILL.md) | [DietrichGebert](https://github.com/DietrichGebert/ponytail) | Prefer the smallest working solution without skipping root-cause investigation or verification. | MIT |
| [Caveman](third_party/caveman/SKILL.md) | [Julius Brussee](https://github.com/JuliusBrussee/caveman) | Reduce explanatory padding while preserving technical details. Base prose skill only; modes, hooks and runtime are not bundled. | Apache-2.0 |
| [ML Paper Writing](third_party/ml-paper-writing/SKILL.md) | [Orchestra Research](https://github.com/orchestra-research/AI-Research-SKILLs) | Structure papers around actual results and checked literature. Includes five research references; conference templates and companion skills must be obtained separately. | MIT |
| [Grounded Citations](third_party/grounded-citations/SKILL.md) | Hermes Agent + Teknium, [Nous Research](https://github.com/NousResearch/hermes-agent) | Keep a source ledger and reject missing quotation evidence. Includes standalone standard-library scripts; retrieval tools are not bundled. | MIT |

Twenty-one upstream files match their pinned remote SHA-256 hashes. The bundled
citation scripts pass lifecycle, invalid-evidence and standalone fallback checks.
The other three skills are prose; these checks do not reproduce their upstream
benchmark claims or establish agent-specific command support.

---

## Install

```bash
git clone https://github.com/Rafaelrr5/agent-cortex
cd agent-cortex
python cortex.py stats                 # works immediately, lexical search
pip install fastembed numpy            # optional: upgrades search to semantic
python cortex.py rebuild               # embeds what is already stored
```

`CORTEX_HOME` (default `~/.cortex`) decides where `facts.jsonl` and the database
live. Point it at a git repo if you want memory to sync between machines, and set
`merge=union` on `facts.jsonl` in `.gitattributes`.

Skills: copy only the folders you want into your agent's documented skill search
path. Markdown instructions are readable without installing this repo. Some
procedures include Python helpers or optional browser tools; their own docs state
the requirements. Keep third-party LICENSE and NOTICE files with copied skills.
No installer changes your active profile or registers scheduled jobs.

---

## Articles

Short pieces on working with agents, each anchored to something in this repo you
can read and run. Full index in [`articles/`](articles).

| Article | The question it answers |
|---|---|
| [Implemented and tested is not evidence](articles/implemented-and-tested-is-not-evidence.md) | Why an agent's closing summary cannot be trusted, and what to read instead |
| [Why your agent forgets everything](articles/why-your-agent-forgets-everything.md) | Why every session starts from zero, and what a memory store has to get right |
| [Five agents, one repo](articles/five-agents-one-repo.md) | Running concurrent agents on one codebase without them overwriting each other |
| [Why brand skills matter more than brand guidelines](articles/why-brand-skills-matter.md) | The business argument for executable brand rules: review cost, not aesthetics |
| [Hooks: the seam in your agent you did not know was there](articles/hooks-the-seam-you-did-not-know.md) | Why a rule in a prompt is a request, and how to make one the agent cannot skip |

## Scope

Extracted from a setup I run daily, with everything tied to an employer, a client
or a private project removed. What is left is the part that generalises.

Issues and PRs welcome, particularly measurements that contradict the table
above. The ranking decisions here were made by running the queries, and should be
revised the same way.

Original material is MIT. Third-party works retain the licenses listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), including Caveman's Apache-2.0
license. The root MIT license does not relicense those works.
