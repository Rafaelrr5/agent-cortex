# Checking a repo on another machine through its Drive mirror

Use when the user asks whether a repo has uncommitted or unpushed work, the repo
lives on a device you cannot shell into, and that device's folders are synced by
Google Drive desktop. If you can run commands on the device, ask git there
instead. If it is off and has no mirror, say the local state is unknown.

## Procedure

1. **Local clone first.** Find or fetch a clone of the same remote on this host
   (`git fetch origin '+refs/heads/*:refs/remotes/origin/*'`). A clean local clone
   says nothing about the other machine's copy; it only provides the objects to
   compare against.
2. **Locate the mirror folder.** Search Drive for the folder name, then confirm the
   parent chain up to the device's root. Always filter by parent id: a worktree
   named `X` also has a folder `.git/worktrees/X` in the main checkout, and a
   name-only query can return that one instead.
3. **Read the git metadata from Drive** (download with `alt=media`): `.git/HEAD`,
   `.git/refs/heads/*`, `.git/refs/remotes/origin/*`, `.git/packed-refs`,
   `.git/refs/stash`, and `.git/worktrees/*/{HEAD,gitdir}`, which list every linked
   worktree and its path.
4. **Unpushed commits:** for each local branch SHA, run `git branch -r --contains <sha>`
   in the local clone after fetching. Contained in any remote branch means pushed,
   even if the branch has no tracking ref. If `git cat-file -e <sha>` fails, the
   commit exists only on that machine. A stash SHA is always local-only; report it
   separately.
5. **Uncommitted changes:** run `scripts/drive_tree_vs_git.py` against the
   checkout's HEAD commit. Drive returns an `md5Checksum` per file; the script
   compares it with the md5 of `git show <sha>:<path>` in both LF and CRLF form,
   then drops untracked files that `git check-ignore --no-index` matches.
6. **Repeat for each linked worktree** found in step 3, using that worktree's
   branch SHA. Forgotten work hides in worktrees more often than in the main
   checkout.
7. **Superseded or lost?** For dirty files, run the script with
   `--compare-ref origin/<dev branch>` and `git log --all -- <new paths>`. If none
   of it reached any branch, do not call it "an earlier draft of the dev feature"
   because file or spec names look similar. Similar names often turn out to be a
   different milestone of the same roadmap. Ask the user, then compare content as
   below.

## Comparing an uncommitted remote draft against the dev branch

1. **Base SHA:** read `.git/worktrees/<X>/logs/HEAD` (or `ORIG_HEAD`) from the main
   checkout's Drive folder. The worktree's own branch may not exist on the remote,
   but its base commit usually does (`git branch -r --contains <base>`).
2. **Rebuild the draft locally.** `git worktree add ../overlay <base>`, download
   every non-`.git` file from the worktree's Drive folder into `draft/`, run
   `cp -r draft/. overlay/`, then:
   - `git diff --ignore-cr-at-eol --stat` lists the real edits. A plain
     `git status` on a copy synced from Windows shows every file as modified
     because of CRLF.
   - `git ls-files -o --exclude-standard` lists the new files.
   - The counts should match step 5. Files that exist only in git (for example
     `.github/`) are missing from the mirror, not deleted.
3. **Compare intent, not filenames.** Read both sides' specs, especially the
   out-of-scope sections. The dev spec often defers exactly what the draft
   implements.
4. **Check schema collisions.** Grep the DDL on both sides
   (`create table|create or replace function|alter table`):
   - The same `create table if not exists` with different columns or enums is a
     silent no-op on a database that already has the table, and the rest of the
     draft migration then breaks.
   - `create or replace function` with a different argument list creates an
     overload instead of replacing the function.

   Grep is the hypothesis. Prove it by running both migration sets in a throwaway
   Postgres (PGlite works) in both orders: dev then draft (an existing database),
   and sorted by filename (a fresh database, where the draft often sorts first).
   Then print the table's columns and the `pg_proc` overloads. Both orders usually
   finish without an error and leave a schema that breaks one side's code at
   runtime. That silent success is the finding; report it as "cannot be applied
   as-is".
5. **Classify each part of the draft:** only in the draft (salvage), already on dev
   in another form (drop), or conflicting (rewrite on top of dev).
6. **Preserve before advising deletion.** Save a `.tgz` of the dirty files plus a
   CR-insensitive patch in a folder that is not auto-pruned. Offer to push an
   `archive/<topic>` branch; never push without a yes.
7. **Building the archive branch:** `git worktree add -b archive/<topic> ../clean <base>`.
   Copy only the dirty paths from `draft/` (the output of
   `git diff --ignore-cr-at-eol --name-only` plus the untracked files), strip CR
   from each (`sed -i 's/\r$//'`), and `git add -- <paths>`. Do not `git apply` the
   CR-insensitive patch: its context lines still carry CRLF and every hunk fails.
   A file that is identical once CR is stripped stages nothing, so the staged count
   must equal the dirty count. Check that, then commit with a body that says
   "do not merge" and why.

## Pitfalls

- Drive is a snapshot of the last sync, not live state. Say so and give the newest
  `modifiedTime` you saw.
- A whole top-level directory missing in several checkouts at once is a Drive sync
  gap, not a deletion. Report it as unchecked, never as uncommitted.
- Skip `node_modules`, `.next` and `.git/objects` when crawling. They make it slow
  and nothing in them answers the question.
- The script needs no Google client library: a refresh-token POST to
  `oauth2.googleapis.com/token` and the `drive/v3/files` REST endpoint are enough.
- An access token expires after about an hour, so a 401 on reuse usually means it
  expired. Refresh it before crawling again.
- For a public repo, an anonymous `git clone https://...` is enough to get the
  objects you compare against.
