# Archive a large project, then delete the local copy

Use when the user wants a project "pushed and backed up, then gone from this machine",
and most of its size is untracked data: renders, audio, models, logs. Delete only
after proof that every byte exists somewhere else.

## Split by what git can hold

1. **Tracked code: every branch, every worktree, every stash.**
   - `git fetch`, then `git log --branches --not --remotes --oneline` must print
     nothing.
   - `git status --porcelain` must be clean in the main checkout and in each worktree.
     A detached HEAD counts: push it as a branch or tag first.
   - A normal push does not carry stashes. Push each stash commit to its own ref
     (for example `refs/stash-archive/N`) and confirm the SHA in `git ls-remote origin`.
   - Commit pending work on its branch, run the project's tests, push, and compare
     `git rev-parse <branch>` with `origin/<branch>`.
2. **Everything git does not carry** (`git ls-files -o`, per checkout and worktree,
   skipping virtualenvs and caches): upload to object storage through its API.
   - Don't copy into a folder a desktop sync client watches. That doubles disk use
     while the client stages temp copies of the same size.
   - Mirror the folder tree under one archive root: create folders first, then files.
   - Keep a manifest `{relpath: {id, size, md5}}`, written after every file, so a
     crash resumes instead of re-uploading. Skip entries already in the manifest with
     the same size.
   - Use resumable uploads for large files and log progress (files, GB, MB/s).
   - Secret files (`.env`) go to the archive only if the user agrees. Never print
     their values.

## Gate the delete in code

Write a finalize script that re-verifies, and only then deletes:

- it re-runs the git checks above;
- every local non-git file is in the manifest with the same size, and the storage
  service's own checksum for that object equals the manifest md5;
- every untracked path git reports is covered by the manifest;
- it exits non-zero on any problem, prints the first few, and supports `--check-only`;
- it deletes with a retry that clears the read-only bit (git object files are
  read-only on Windows) and prints whether the directory still exists afterwards.

Run the delete as a background job that waits for the uploader's final line, checks
that nothing is missing, and then runs the finalize script. The deletion then needs
no one to remember it, and an incomplete upload prints "not deleting" instead of
deleting.

## Pitfalls

- `--check-only` during the upload reports every not-yet-uploaded file. That is the
  pending count, not a failure: problems should equal total minus manifest entries.
- A running uploader keeps the code it started with. After editing a helper, check
  it compiles; the change applies on the next start.
- Any repo change after the tests passed voids "tests passed on these files". Say
  which files changed since.
