# From single-user app to public beta

## Blockers, each checked with real output

1. **Features only an operator should have.** Anything that takes a server path or file name
   from the client ("scan this folder", download by name) becomes file disclosure once
   strangers have accounts. Reviews miss it because it looks like a feature. Open the live
   UI as a stranger and read every control.
2. **Real sign-up, login and account deletion**, not pasted API keys.
3. **Production mode refuses to start insecure:** auth off, open CORS, missing keys, unknown
   setting values. Put the check where the app is built, so importing it fails too.
4. **Limits per user**, not only global. A global semaphore lets one user starve the rest.
   Add a daily cap on model tokens that stops only the AI features.
5. **Content rights.** The operator's own library may hold other people's work. Ship items
   you own or that are CC0, with source and hash recorded per file, and keep each user's
   uploads private to them. "Royalty-free" packs often forbid redistribution inside an app.
6. **Stable references.** If saved projects point at library items by position, adding or
   deleting one silently changes old projects. Give each item a permanent id, never reused.
7. **Storage shape.** SQLite plus local files means one machine with a persistent disk.
8. **Terms, privacy notice and consent** at sign-up. Have a lawyer read them before open
   sign-up.

## Users bringing their own model key

- Offer fixed official endpoints only; a base URL supplied by a user is SSRF.
- Encrypt at rest with a server key and refuse to start without it. The API never returns
  the key, only the provider and its last four characters. Delete it with the account.
- The key's owner may be able to read the prompts in the provider's console. Treat them as
  visible.

## Deploying next to something that must not die

- Bind to `127.0.0.1` and run it as a service with `MemoryMax` and `CPUQuota`.
- A systemd user unit gets a short PATH. List every external binary the app calls and have
  a readiness endpoint report the missing ones.
- Stage first on another port, with the production settings and throwaway data folders.
  Back up the database before a version that migrates it.
- `systemctl --user enable` the unit and turn lingering on, or it is gone after a reboot.
- If a proxy strips a path prefix, build the frontend with that base path and send every
  client URL through one helper.
- Check from outside as a stranger: page and hashed asset 200, API without a session 401, a
  foreign origin refused, then a screenshot.
