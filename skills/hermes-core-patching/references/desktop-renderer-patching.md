# Patching Hermes Desktop (Electron renderer) behaviour with no setting

Use when the user wants the desktop app itself to behave differently (where links open,
what a pane defaults to, what a click or shortcut does). Many of these are renderer
policy in code, with no config knob. Checked against upstream `main` at `4e4cf69d9b`.

## 1. Prove whether a setting exists (never guess)

```bash
cd "$HERMES_HOME"
grep -n "^[a-z_]*:" config.yaml                       # real top-level sections
grep -n -i -E "external|link|browser|preview" config.yaml
hermes config get <key>                               # resolved value of one key
```

- `hermes config` subcommands are `show|edit|get|set|unset|path|env-path|check|migrate`;
  there is no `hermes config list`.
- `config.yaml`'s `browser:` section is the agent's automation browser, not desktop click
  routing.
- Electron keeps app state as JSON in its user-data directory (`window-state.json`,
  `zoom-state.json`, `native-theme.json`); interaction policy is usually not there.
- Check the in-app Settings screen too, then grep `apps/desktop/src` in the git checkout.
  A packaged/bundled install has no desktop source tree — stop at workarounds.
- Offer the zero-risk gesture first: the wanted behaviour often already exists behind a
  modifier (Ctrl/⌘-click, middle-click).

## 2. Check upstream first

Fetch and search upstream `main` and open PRs before patching. Already on `main` → the
answer is `hermes update`. An open PR with the same fix → mirror its approach exactly,
say the carried commit is temporary, and cite it in the patch comment
(`LOCAL CARRIED PATCH (mirrors upstream PR #NNNNN): ...`).

Real example of why: link routing used to be code-only, and upstream later added a
Settings toggle, "Always open links in external browser". A local patch for that is now
pure maintenance cost.

## 3. Patch the smallest routing decision

These are usually one boolean default in one router function. Example shape:
`openLink(href, options: { native?: boolean } = {})` in
`apps/desktop/src/lib/external-link.tsx` decides between an in-app preview tab and the
OS browser, and `options.native` forces the OS path. Flipping a default like that
retargets every caller that passed no options. Sweep every call site:

```bash
grep -rn "theFunction(" apps/desktop/src apps/desktop/electron
```

Callers that pass the option explicitly are unaffected; decide each deliberately. Keep
sibling paths intact: modifier/middle-click handling, terminal links, and agent-driven
preview calls are separate code paths.

## 4. Invert the locking tests

The suite locks the old default on purpose; red right after the patch confirms you found
the real decision point. Invert the assertions on both sides of the flip — never delete
or weaken them.

```bash
cd apps/desktop
pnpm exec vitest run src/lib/<router>.test.tsx src/**/<caller>.test.tsx
pnpm run typecheck
```

- Vitest can take about a minute cold for a few files; give the call a generous timeout.
- Shared renderer stores can leak state between cases in one file, so a stale assertion
  can manufacture failures in neighbouring cases. Run a suspicious case alone with
  `-t "<name>"` before editing it.
- An assertion that depends on a lazy `import()` may need to move inside `vi.waitFor`.

## 5. Rebuild — no rebuild, no change

```bash
cd "$HERMES_HOME/hermes-agent"
hermes desktop --build-only --force-build     # minutes: run in the background
```

`--force-build` is required: the build is content-stamped
(`$HERMES_HOME/desktop-build-stamp.json`) and otherwise skips. `--skip-build` launches the
existing unpacked app; `--source` runs `electron .` against `apps/desktop/dist`. Tell the
user to restart Desktop.

## 6. Report the gesture table

Close with every gesture in the area, changed and unchanged (bare click, Ctrl/⌘-click,
middle-click, other URL schemes, terminal links, agent-opened previews), so the user sees
nothing else moved. Name the carried-commit cost and when it can be dropped.
