# Desktop shortcut that opens a terminal with a CLI in every tab

For "put a shortcut on my desktop that opens <terminal> with <cli> already running,
in each tab". The recipe is for WezTerm; the shape (dedicated config, shortcut
arguments, verification over the GUI's own socket) carries to other terminals.

## Procedure

1. **Resolve real paths, never build them.**
   - Desktop: `[Environment]::GetFolderPath('Desktop')`. OneDrive folder backup
     moves it, sometimes to a localized folder name, which a hand-built
     `%USERPROFILE%\Desktop` misses.
   - CLI: `Get-Command <cli>`. Prefer the real `.exe` (for a Python CLI, the venv's
     `Scripts\<cli>.exe`) over a `.cmd` shim, which re-splits arguments.
2. **Is the terminal installed?** Check `Program Files`, `%LOCALAPPDATA%\Programs`,
   the Start Menu and `winget search`. If it is absent and `net session` says the
   shell is not elevated, skip the MSI/winget installer and use the project's
   portable release zip:
   - `gh release download <tag> --repo <owner>/<repo> -p "<Name>-windows-<tag>.zip*"`
     (this pulls the `.sha256` too), compare the hash, and check the file really is
     a zip and not an HTML error page.
   - `Expand-Archive` into `%LOCALAPPDATA%\Programs\<Tool>` (no elevation needed),
     rename the versioned folder to a stable name, and run `<tool>.exe --version`.
   - Prefer a stable tag over a nightly; if the stable release is old, say its date.
3. **Write a config used only by this shortcut.** Never overwrite the user's global
   terminal config, so the shortcut changes nothing about how they normally open
   the terminal. WezTerm, `~/.config/wezterm/<name>.lua`:
   ```lua
   local wezterm = require 'wezterm'
   local config = wezterm.config_builder()
   config.default_prog = { [[C:\full\path\to\cli.exe]] }   -- every new tab runs it
   config.default_cwd = wezterm.home_dir
   config.keys = {  -- escape hatch: a plain shell tab
     { key = 'T', mods = 'CTRL|SHIFT|ALT',
       action = wezterm.action.SpawnCommandInNewTab { args = { 'powershell.exe', '-NoLogo' } } },
   }
   wezterm.on('format-tab-title', function(tab)
     local t = tab.tab_title
     if not t or #t == 0 then
       local p = (tab.active_pane.foreground_process_name or ''):lower()
       local shell = p:match('powershell') or p:match('pwsh') or p:match('cmd%.exe')
       t = shell and 'Shell' or '<CLI name>'
     end
     return ' ' .. (tab.tab_index + 1) .. ': ' .. t .. ' '
   end)
   return config
   ```
4. **Create the shortcut** with `WScript.Shell`: target `wezterm-gui.exe`, arguments
   `--config-file "<cfg>" start --always-new-process`, working directory
   `%USERPROFILE%`, icon `<exe>,0`. Read the `.lnk` back and print target and
   arguments.
5. **Verify for real, including "every tab".**
   - Start the `.lnk` and wait for the CLI to boot (an agent CLI with MCP servers
     can take 15-25 s).
   - Open a second tab through the same GUI with
     `WEZTERM_UNIX_SOCKET=<home>/.local/share/wezterm/gui-sock-<guiPID> wezterm cli spawn`.
     It uses the GUI's `default_prog`, so it proves the new-tab path without SendKeys.
   - Run `wezterm cli list` on the same socket, then confirm one CLI process per
     tab with `Win32_Process` where `ParentProcessId = <guiPID>`.
   - Take a screenshot with `scripts/capture_window.ps1 -ProcessId <guiPID>` and
     look at it: tab titles, the CLI's prompt, no config-error banner.
6. **Report** the shortcut name, the keys (new tab, shell tab), the config path,
   and that each tab is an independent CLI process with its own copy of every
   child server (MCP, language servers), so memory grows with the tab count.

## Pitfalls

- **`wezterm cli` without `WEZTERM_UNIX_SOCKET` talks to the default mux socket
  and, if none exists, starts a `wezterm-mux-server` with the default config.** You
  then inspect a process that has nothing to do with the shortcut. Point every
  `cli` call at `gui-sock-<guiPID>` and kill any stray mux server you started.
- **Pass `start --always-new-process`.** Otherwise a WezTerm GUI already running
  with another config can absorb the launch and ignore `--config-file`.
- **Label tabs by exclusion, not by matching the CLI's process name.** A Python or
  Node CLI's foreground process flips between `python.exe`, `node.exe`, `git.exe`
  and others as it spawns helpers, so matching `python` mislabels a tab mid-run.
  Known shells get "Shell"; anything else gets the CLI's name.
- **Config edits hot-reload into open windows**, so you can iterate on titles and
  keys without relaunching. Relaunch once at the end to prove a cold start through
  the `.lnk`.
- **`taskkill /T` on the GUI reports errors for children that already exited.**
  Check the PIDs afterwards instead of trusting the messages.
