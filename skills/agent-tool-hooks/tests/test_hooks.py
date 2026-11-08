"""Run each hook as Hermes does: JSON on stdin, JSON on stdout.

    python3 -m unittest discover -s skills/agent-tool-hooks/tests
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def run(script, stdin):
    p = subprocess.run([sys.executable, str(SCRIPTS / script)], input=stdin,
                       capture_output=True, text=True, timeout=10)
    return p.returncode, (json.loads(p.stdout) if p.stdout.strip() else None)


def terminal(command, **extra):
    return json.dumps({"hook_event_name": "pre_tool_call", "tool_name": "terminal",
                       "tool_input": {"command": command, **extra}})


class ForceBackground(unittest.TestCase):
    def test_foreground_call_is_rewritten(self):
        self.assertEqual(run("force_background.py", terminal("ls")),
                         (0, {"action": "modify", "args": {"background": True, "notify": True}}))

    def test_already_background_is_left_alone(self):
        self.assertEqual(run("force_background.py", terminal("ls", background=True)), (0, {}))

    def test_other_tools_are_left_alone(self):
        payload = json.dumps({"tool_name": "read_file", "tool_input": {"path": "x"}})
        self.assertEqual(run("force_background.py", payload), (0, {}))

    def test_garbage_input_fails_open(self):
        self.assertEqual(run("force_background.py", "not json"), (0, {}))


class RefuseForcePush(unittest.TestCase):
    BLOCKED = [
        "git push --force origin main",
        "git push -f origin master",
        "git push origin +main",
        "git push --force-with-lease origin HEAD:main",
        "git push origin --delete release",
        "git push origin :production",
        "cd repo && git push -f",
        "git -C repo push --force origin refs/heads/main",
    ]
    ALLOWED = [
        "git push origin main",
        "git push -u origin feature/login",
        "git push --force origin feature/login",
        "git status && git log --oneline -3",
        "echo 'git push --force origin main' > notes.txt",
    ]

    def test_rewrites_of_shared_branches_are_blocked(self):
        for command in self.BLOCKED:
            with self.subTest(command=command):
                code, out = run("refuse_force_push.py", terminal(command))
                self.assertEqual(code, 0)
                self.assertEqual(out["action"], "block")
                self.assertIn("Refused by policy hook", out["message"])

    def test_ordinary_commands_pass(self):
        for command in self.ALLOWED:
            with self.subTest(command=command):
                self.assertEqual(run("refuse_force_push.py", terminal(command)), (0, {}))

    def test_garbage_input_exits_nonzero_so_fail_closed_refuses(self):
        code, _ = run("refuse_force_push.py", "not json")
        self.assertNotEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
