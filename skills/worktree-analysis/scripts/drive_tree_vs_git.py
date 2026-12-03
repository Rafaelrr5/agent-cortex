#!/usr/bin/env python3
"""Compare a repo checkout mirrored on Google Drive (Drive desktop sync of another
machine) against a commit in a LOCAL clone of the same repo, with no git access on
the other machine. Reports modified tracked files, untracked files that are not
ignored, and tracked files absent from Drive.

Usage:
  drive_tree_vs_git.py --token <authorized-user token JSON> --clone <local clone> \\
      --folder-id <Drive folder id of the checkout> --commit <sha of that checkout's HEAD> \\
      [--compare-ref origin/<dev branch>]

Stdlib only. The token file is an authorized-user JSON with client_id,
client_secret, refresh_token and optionally token_uri.
"""
import argparse
import hashlib
import json
import subprocess
import urllib.parse
import urllib.request

SKIP = {"node_modules", ".next", ".git"}


def access_token(path):
    with open(path, encoding="utf-8") as f:
        t = json.load(f)
    data = urllib.parse.urlencode({
        "client_id": t["client_id"], "client_secret": t["client_secret"],
        "refresh_token": t["refresh_token"], "grant_type": "refresh_token",
    }).encode()
    url = t.get("token_uri", "https://oauth2.googleapis.com/token")
    return json.load(urllib.request.urlopen(url, data))["access_token"]


def list_tree(tok, folder_id):
    """Return {relative path: Drive file metadata} for every file under folder_id."""
    def get(**q):
        req = urllib.request.Request(
            "https://www.googleapis.com/drive/v3/files?" + urllib.parse.urlencode(q),
            headers={"Authorization": "Bearer " + tok})
        return json.load(urllib.request.urlopen(req))

    out = {}

    def walk(fid, path):
        page = None
        while True:
            kw = dict(q=f"'{fid}' in parents and trashed=false", pageSize=1000,
                      fields="nextPageToken,files(id,name,mimeType,modifiedTime,md5Checksum)")
            if page:
                kw["pageToken"] = page
            r = get(**kw)
            for f in r["files"]:
                p = f"{path}/{f['name']}" if path else f["name"]
                if f["mimeType"] == "application/vnd.google-apps.folder":
                    if f["name"] not in SKIP:
                        walk(f["id"], p)
                else:
                    out[p] = f
            page = r.get("nextPageToken")
            if not page:
                return

    walk(folder_id, "")
    return out


def md5s(b):
    """md5 of the blob as stored and as CRLF, since a Windows checkout may have either."""
    crlf = b.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    return {hashlib.md5(b).hexdigest(), hashlib.md5(crlf).hexdigest()}


def main():
    a = argparse.ArgumentParser(description="Compare a Drive-mirrored checkout with a git commit.")
    a.add_argument("--token", required=True)
    a.add_argument("--clone", required=True)
    a.add_argument("--folder-id", required=True)
    a.add_argument("--commit", required=True)
    a.add_argument("--compare-ref")
    o = a.parse_args()

    git = ["git", "-C", o.clone]
    drive = list_tree(access_token(o.token), o.folder_id)
    ls = subprocess.run(git + ["ls-tree", "-r", "--name-only", o.commit],
                        capture_output=True, text=True, check=True).stdout
    tracked = {x for x in ls.split("\n") if x}

    def blob(ref, p):
        return subprocess.run(git + ["show", f"{ref}:{p}"], capture_output=True).stdout

    mod = [p for p in tracked
           if p in drive and drive[p].get("md5Checksum")
           and drive[p]["md5Checksum"] not in md5s(blob(o.commit, p))]
    cand = [p for p in drive if p not in tracked]
    ign = set(subprocess.run(git + ["check-ignore", "--stdin", "--no-index"],
                             input="\n".join(cand), capture_output=True, text=True).stdout.split("\n"))
    untr = [p for p in cand if p not in ign]
    missing = sorted(p for p in tracked if p not in drive)

    print(f"drive files {len(drive)} | tracked {len(tracked)}")
    print(f"MODIFIED {len(mod)}")
    for p in sorted(mod):
        print("  ", drive[p]["modifiedTime"], p)
    print(f"UNTRACKED {len(untr)}")
    for p in sorted(untr):
        print("  ", drive[p]["modifiedTime"], p)
    tops = sorted({p.split("/")[0] for p in missing})
    print(f"MISSING from Drive {len(missing)} (top dirs: {tops}) -- "
          "check for a sync gap before calling it a deletion")
    if o.compare_ref:
        dirty = mod + untr
        same = [p for p in dirty if drive[p].get("md5Checksum") in md5s(blob(o.compare_ref, p))]
        print(f"dirty files already identical on {o.compare_ref}: {len(same)}/{len(dirty)}")


if __name__ == "__main__":
    main()
