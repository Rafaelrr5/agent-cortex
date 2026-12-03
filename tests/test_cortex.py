"""End-to-end tests for cortex.py through its CLI, standard library only.

Every test runs in a throwaway CORTEX_HOME. By default the embedding backend
is forced off (lexical mode). Set CORTEX_TEST_MODEL to a fastembed model name
to run the same tests in semantic mode as well.

    python -m unittest discover -s tests -v
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CORTEX = Path(__file__).resolve().parent.parent / "cortex.py"

DEPLOY = [
    ("Deploys run through the release script, never by hand", "api", "deploy"),
    ("The release script needs the staging token exported first", "api", "deploy"),
    ("Rollback uses the previous image tag", "api", "deploy"),
    ("Cache warms at boot", "web", "cache"),
    ("Buttons use the shared theme", "web", "ui"),
]


class CortexCase(unittest.TestCase):
    model = "none/forced-lexical"  # an unknown model makes the backend fail -> lexical

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.jsonl = self.home / ".cortex" / "facts.jsonl"
        self.db = self.home / ".cortex" / "cortex.db"

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        env = dict(os.environ, HOME=str(self.home), CORTEX_HOME=str(self.home / ".cortex"),
                   CORTEX_DEVICE="test", CORTEX_MODEL=self.model)
        out = subprocess.run([sys.executable, str(CORTEX), *args], env=env,
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def add_all(self):
        for content, project, tags in DEPLOY:
            self.run_cli("add", content, "--project", project, "--tags", tags)

    def jsonl_contents(self):
        return [json.loads(l)["content"] for l in self.jsonl.read_text("utf-8").splitlines()]

    def db_contents(self):
        with sqlite3.connect(self.db) as conn:
            return {r[0] for r in conn.execute("SELECT content FROM facts")}

    def hash_of(self, content):
        import hashlib
        return hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]

    def test_single_lexical_hit_ranks_first(self):
        # One FTS hit used to normalise to 0 and tie with every non-match.
        self.add_all()
        out = self.run_cli("search", "shared theme", "-n", "1", "--related", "0")
        first = [l for l in out.splitlines() if l.strip().startswith("1.")][0]
        self.assertIn("Buttons use the shared theme", first)

    def test_related_listed_after_top_results(self):
        self.add_all()
        out = self.run_cli("search", "release script", "-n", "1")
        self.assertIn("related (same project and tag", out)
        related = out.split("related (", 1)[1]
        self.assertIn(self.hash_of("Rollback uses the previous image tag"), related)
        self.assertNotIn("Cache warms at boot", related)
        off = self.run_cli("search", "release script", "-n", "1", "--related", "0")
        self.assertNotIn("related (", off)

    def test_add_appends_and_keeps_foreign_lines(self):
        self.jsonl.parent.mkdir(parents=True)
        foreign = '{"status": "current",  "content": "Written by another tool", "project": "x"}'
        self.jsonl.write_text(foreign + "\n", encoding="utf-8")
        self.add_all()
        lines = self.jsonl.read_text("utf-8").splitlines()
        self.assertEqual(lines[0], foreign)
        self.assertEqual(self.jsonl_contents()[1:], [c for c, _, _ in DEPLOY])
        self.run_cli("rebuild")
        self.run_cli("feedback", self.hash_of(DEPLOY[2][0]), "--good")
        lines = self.jsonl.read_text("utf-8").splitlines()
        self.assertEqual(lines[0], foreign)
        self.assertEqual(json.loads(lines[3])["trust_score"], 0.6)

    def test_lifecycle_rebuild_follows_jsonl(self):
        self.add_all()
        old = DEPLOY[0][0]
        self.run_cli("supersede", self.hash_of(old), "Deploys run through the release script with --dry-run first")
        out = self.run_cli("search", "release script dry-run", "-n", "3")
        self.assertIn("with --dry-run first", out)
        self.assertNotIn(old + "\n", out)
        # Delete a line by hand, as curation or a git merge would.
        lines = self.jsonl.read_text("utf-8").splitlines()
        kept = [l for l in lines if "Cache warms at boot" not in l]
        self.jsonl.write_text("\n".join(kept) + "\n", encoding="utf-8")
        self.assertIn("Cache warms at boot", self.db_contents())
        self.run_cli("rebuild")
        self.assertEqual(self.db_contents(), set(self.jsonl_contents()))
        self.assertNotIn("Cache warms at boot", self.db_contents())

    def test_export_keeps_order_and_unseen_facts(self):
        self.add_all()
        with self.jsonl.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"content": "Arrived through a merge"}) + "\n")
        before = self.jsonl_contents()
        self.run_cli("export")
        self.assertEqual(self.jsonl_contents(), before)


@unittest.skipUnless(os.environ.get("CORTEX_TEST_MODEL"), "set CORTEX_TEST_MODEL for semantic mode")
class CortexSemanticCase(CortexCase):
    model = os.environ.get("CORTEX_TEST_MODEL", "")


if __name__ == "__main__":
    unittest.main()
