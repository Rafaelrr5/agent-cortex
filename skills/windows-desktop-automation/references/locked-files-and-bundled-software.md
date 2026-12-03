# Locked files and unwanted bundled software

For "I can't delete X, its process stops and comes back" and "why is <vendor>
software running when I never installed it". Diagnose first, delete second.

## Locating the file

- Search known roots with
  `Get-ChildItem <roots> -Recurse -Depth 4 -Force -Filter '<name>*'`. An unbounded
  recursive search from the drive root runs into tool timeouts.
- Identify the file before judging it: `Get-AuthenticodeSignature` (publisher and
  status), `Get-FileHash`, `Get-Acl`. A valid vendor signature means it is a
  legitimate application file, not malware; say so.

## Who holds the lock

1. Try `[IO.File]::Open(path, 'Open', 'ReadWrite', 'None')`. "Used by another
   process" confirms a lock.
2. Ask the Restart Manager API (`rstrtmgr.dll`: `RmStartSession`,
   `RmRegisterResources`, `RmGetList` through `Add-Type`) for the holder PIDs. From
   git-bash, write the `.ps1` to a temp file and run it with
   `powershell -NoProfile -File "$(cygpath -w <file>)"`.
3. If neither Restart Manager nor the process list shows a holder, the handle is
   left over from a crashed process, or a scanner (antivirus, indexer, sync client)
   held it briefly. Wait and retry the delete rather than killing unrelated
   processes; it usually frees itself.
4. A crashed program can also leave large dumps in `%LOCALAPPDATA%\CrashDumps`.
   Delete the matching `.dmp` as part of the cleanup.
5. `Get-Process -IncludeUserName` needs elevation. In a non-elevated session, drop
   the flag and match by `Name` or `Path`.

## Unexpected vendor software

- Check the Uninstall registry keys (HKLM, HKLM `WOW6432Node`, HKCU) before
  assuming it is an antivirus. What runs is often a browser add-on, not an
  antivirus engine.
- Find the origin by clustering: compare the folder's `CreationTime` with the
  `InstallDate` of other programs. A match with the OEM tools installed during OS
  setup means the PC maker bundled it, not that the user installed it. Report that.
- The same vendor's browser extensions live under
  `<browser>\User Data\<profile>\Extensions\<id>`; search the manifests for the
  vendor name. List them for the user to remove in the browser.

## Uninstalling with UAC

- `Start-Process '<Uninstaller.exe>' -ArgumentList '/s' -Verb RunAs -Wait -ErrorAction Stop`
  raises a UAC prompt on the user's desktop. Tell them to expect it before you
  launch, because an ignored prompt reads as "cancelled by the user". If it was
  cancelled, relaunch when they say so.
- Verify afterwards: the main executable is gone, the service is gone
  (`Get-Service`), the registry entry is gone, and no process or scheduled task is
  left. Report those checks.
- An empty leftover folder under `C:\Program Files` may refuse deletion from a
  non-elevated shell. It is harmless; tell the user rather than raising another
  UAC prompt.
- OEM update tools can reinstall the software. Mention that once.
