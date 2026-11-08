# Hooks: the seam in your agent you did not know was there

You told the agent, in its instructions, never to force-push to `main`. It
agreed. It followed the rule for weeks. Then, late in a long session, with the
branch tangled and the context full, it ran `git push --force origin main`
anyway, because that was the shortest path to the goal it was holding at that
moment.

Nobody was careless here. The rule lived in the only place most people know to
put rules: the prompt. And a prompt is a request.

## The naive fix, and where it breaks

The reflex is to make the request louder. Capital letters, "NEVER", the rule
repeated at the top and the bottom, a line about how important it is.

That moves the odds without changing what kind of thing the rule is. The model
reads your instruction alongside thousands of other tokens and weighs it against
the task in front of it. Most of the time the instruction wins. The rule fails
in exactly the situation you wrote it for: a long session, an obstacle, a
plausible shortcut. Making the prompt louder buys you a lower failure rate, but
you still can't promise the rule will hold.

## The mechanism

Most agent tools have a seam between "the model decided to call a tool" and "the
tool runs". A **hook** is a small script you plug into that seam. The agent
runtime runs it before every matching call, hands it the call's arguments, and
acts on its answer. The model is not consulted, so it cannot forget, reinterpret
or be argued out of the rule.

The script can give one of three answers: say nothing and let the call run,
change the arguments and let it run, or refuse it. When it refuses, the agent
receives your message as the result of the call, so it reads why and can take
another route, such as pushing to a new branch.

Here is the core of the guard that refuses rewrites of shared branches, from
[`refuse_force_push.py`](../skills/agent-tool-hooks/scripts/refuse_force_push.py):

```python
def decide(payload):
    if payload.get("tool_name") != "terminal":
        return {}
    branch = offending_branch(str((payload.get("tool_input") or {}).get("command", "")))
    if branch:
        return {"action": "block", "message": MESSAGE.format(branch=branch)}
    return {}
```

And the registration, in the agent's config:

```yaml
hooks:
  pre_tool_call:
    - matcher: terminal
      command: "python3 /path/to/refuse_force_push.py"
      timeout: 10
      fail_closed: true
```

`fail_closed` is the line people skip. By default a hook that crashes or times
out counts as "no opinion" and the call goes through, which is right for a
convenience hook and wrong for a guard. With `fail_closed: true`, a broken guard
refuses instead.

The other hook in the same folder does something less dramatic and more common:
it forces every terminal command to run in the background. That one started as
a preference I kept repeating to the agent. Once it was a hook, I stopped
repeating it.

## The measurement

I ran both hooks through the agent's real dispatch code with both registered.
`ls -la` came out with the background flag merged into its arguments.
`git push --force origin main` came out refused, with the policy message as the
result. `git push origin feature/x` went through, and a file read was not
touched. A guard that crashed was ignored without `fail_closed` and refused the
call with it. The unit tests cover eight forms of a forbidden push and five
commands that must pass.

The more useful number is a failure of my own. My first version of the
background hook read the call's arguments from a key named `args`. The runtime
sends them as `tool_input`. The hook still appeared to work for weeks, because
it then answered "set background to true", and the runtime *merges* changed
arguments into the originals. A guard with the same bug would have allowed every
single call while looking healthy. I only found it when I checked the wire format
against the runtime's source for this article. Test a hook with the payload the
runtime actually sends, not the one you assume.

## What this does not solve

**A hook sees one call, not the intent.** It can refuse `git push --force` in a
command string. It cannot see the same push hidden inside a script file the
agent wrote a minute earlier, or behind a shell alias. String matching on
commands is a seatbelt. For anything that really matters, put a second lock
where the agent cannot reach, such as branch protection on the server.

**Hooks need consent, and that is a feature with a cost.** The runtime will not
run a configured hook until you approve that exact command, so a config file you
copied from someone else does nothing on its own. It also means a hook you
edited is silent until you approve it again. Check `hermes hooks doctor` rather
than assuming.

**Rules that need judgement stay in the prompt.** "Write clear commit messages"
cannot be a hook. Hooks are for the rules you can state as a yes or no over the
arguments of a single call. In my experience those are fewer than you'd expect,
and they're the ones where one failure costs the most.

---

The anchor in this repo: [`agent-tool-hooks`](../skills/agent-tool-hooks), with
both scripts, the wire format checked against Hermes' source, and the tests:

```bash
python3 -m unittest discover -s skills/agent-tool-hooks/tests -v
```

Claude Code has the same seam under its own hook events. Hermes also accepts the
`decision`/`reason` answer format that Claude Code hooks use, so a guard written
for one can usually be pointed at the other.
