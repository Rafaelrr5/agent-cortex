# Hermes link

Keeps two Hermes machines (for example a PC and a server) on the same model
accounts, with a shared folder and each other's conversations. A no-agent cron
on one machine runs every 10 minutes and reaches the other over ssh. How each
step works is described at the top of `hermes_link.py`.

## Install

On the machine that has ssh access to the other one:

```bash
python hermes_link.py --install --remote user@host --ssh-key ~/.ssh/key \
    --name pc --remote-name server
```

Run it by hand with `python hermes_link.py`. Empty output means nothing changed.

## Known limit: Hermes's bulk session export is lossy

`hermes sessions export` with a filter such as `--newer-than` selects only ended
sessions, filters on last activity, and skips files that already exist unless
`--force` is passed. A sync built on it with a time watermark loses sessions for
good: one that ends more than a tick after its last message falls behind the
watermark, an open one is never exported, and a session that grows after its
first export is never refreshed. That is why `hermes_link.py` picks sessions
itself from `state.db` (read-only), open ones included, and exports each changed
session with `--session-id` and `--force`.

## Tests

```bash
python test_hermes_link.py
```
