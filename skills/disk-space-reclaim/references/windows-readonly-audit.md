# "What can I clean?" on Windows, read-only

The output is a ranked list with sizes. Nothing is deleted, stopped or moved.

1. **Quick facts first, in separate small calls:** free space, `pagefile.sys`,
   `hiberfil.sys`, `powercfg /a`. Folded into one command that also walks `C:\`, they are
   lost when the walk times out.
2. **Walk in the background.** `du` and `find` are too slow on a full Windows profile. Use a
   threaded `os.scandir` walker that skips reparse points
   (`st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT`), over the first level of `C:\`,
   the user folder, `AppData\Local`, `AppData\Roaming` and the agent's home. Then walk
   the biggest ones deeper.
3. **Games are usually the largest block.** For Steam, read `steamapps/appmanifest_*.acf`:
   `name`, `SizeOnDisk`, `LastPlayed` (epoch, 0 = never). Rank by size and idle days.
   Uninstalling is the user's decision, never a default.
4. **Usually regenerable:** `%TEMP%`, vendor download caches in `ProgramData`,
   `~/.gradle`, `~/.npm`, pip and uv caches (through their own commands), browser caches.
5. **System files are a trade-off.** `powercfg /h off` frees `hiberfil.sys` and disables Fast
   Startup. Leave the page file alone.
6. **Space vanishing with no obvious writer:** check the System log for
   `Resource-Exhaustion-Detector` (memory) and `Volsnap` (restore points dropped because
   the disk was full), a game update being staged, and processes started in the last hour.

Report item, size, regenerable or not, and whose decision it is. End with the files the
audit itself created, so "read-only" can be checked.
