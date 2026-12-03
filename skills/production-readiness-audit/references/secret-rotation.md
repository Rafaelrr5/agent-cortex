# Rotating a secret key without downtime

Works with any provider that allows more than one live key at a time: add the new
key, switch every consumer, then delete the old one. There is no outage window.

1. **Find every consumer first.** Deployed service environments (compare values by
   equality, never print them) and local config files. Search by key prefix with a
   fast searcher that skips dependency trees and media, for example
   `rg -l --hidden --max-filesize 200K -g '!node_modules' <prefix> <dirs>`. Keep the
   old value only in a scratch file readable by you alone (mode 600) for the final
   check, then shred it.
2. **Create the new key** through the provider's API or console. Before switching
   anything, check that it works: one authenticated read returns 200.
3. **Switch the consumers.** Rewrite local config files (mode 600) and update the
   deployed environment variable. On most container platforms that creates a new
   revision of the same image, with no rebuild. Mask the value in anything printed.
4. **Verify live:** health check 200, an endpoint backed by the database returns data,
   the new revision's warning-level logs stay empty for a minute, local helpers still
   authenticate.
5. **Delete the old key,** then prove it now gets 401.

Write steps 2 to 5 as a small script with `new` and `delete-old` subcommands that never
prints a key value.

Stale preview revisions: remove the tag or preview route, confirm its URL no longer
answers, then delete the revision. Its environment still holds every secret.
