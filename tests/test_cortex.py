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

    def env(self):
        return dict(os.environ, HOME=str(self.home), CORTEX_HOME=str(self.home / ".cortex"),
                    CORTEX_DEVICE="test", CORTEX_MODEL=self.model)

    def run_cli(self, *args, code=0):
        out = subprocess.run([sys.executable, str(CORTEX), *args], env=self.env(),
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, code, out.stdout + out.stderr)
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

    # ---- search quality -------------------------------------------------
    def test_stopword_overlap_does_not_outrank_the_identifier(self):
        # "the"/"release" overlap used to win the lexical bonus outright.
        self.add_all()
        self.run_cli("add", "Release notes are written in the changelog before the tag",
                     "--project", "api", "--tags", "docs")
        out = self.run_cli("search", "the STAGING token for the release script", "-n", "1",
                           "--related", "0")
        self.assertIn("staging token", out.split("1.", 1)[1].splitlines()[0])

    def test_tags_and_project_are_searchable(self):
        if not self.model.startswith("none/"):
            self.skipTest("lexical ranking only")
        self.add_all()
        out = self.run_cli("search", "cache", "-n", "1", "--related", "0")
        self.assertIn("Cache warms at boot", out)
        out = self.run_cli("search", "ui", "-n", "1", "--related", "0")
        self.assertIn("Buttons use the shared theme", out)

    def test_plural_finds_singular(self):
        if not self.model.startswith("none/"):
            self.skipTest("lexical ranking only")
        self.add_all()
        out = self.run_cli("search", "rollbacks", "-n", "1", "--related", "0")
        self.assertIn("Rollback uses the previous image tag", out)

    def test_old_index_schema_is_upgraded_in_place(self):
        if not self.model.startswith("none/"):
            self.skipTest("lexical ranking only")
        self.add_all()
        with sqlite3.connect(self.db) as conn:
            conn.execute("DROP TABLE facts_fts")
            conn.execute("CREATE VIRTUAL TABLE facts_fts USING fts5("
                         "content, content='facts', content_rowid='rowid')")
            conn.execute("INSERT INTO facts_fts(facts_fts) VALUES ('rebuild')")
        out = self.run_cli("search", "ui", "-n", "1", "--related", "0")
        self.assertIn("Buttons use the shared theme", out)

    # ---- memory management ----------------------------------------------
    def test_git_pull_is_visible_without_rebuild(self):
        self.add_all()
        with self.jsonl.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"content": "Pulled from another machine: use pnpm"}) + "\n")
        out = self.run_cli("search", "pnpm", "-n", "1", "--related", "0")
        self.assertIn("use pnpm", out)
        lines = self.jsonl.read_text("utf-8").splitlines()
        self.jsonl.write_text("\n".join(l for l in lines if "Cache warms" not in l) + "\n",
                              encoding="utf-8")
        out = self.run_cli("search", "cache warms boot", "-n", "5", "--related", "0")
        self.assertNotIn("Cache warms at boot", out)

    def test_missing_jsonl_does_not_empty_the_db(self):
        self.add_all()
        self.jsonl.unlink()
        self.run_cli("search", "release script")
        self.run_cli("stats")
        self.run_cli("rebuild", code=1)
        self.run_cli("export")
        self.assertEqual(set(self.jsonl_contents()), {c for c, _, _ in DEPLOY})

    def test_rebuild_then_export_leaves_jsonl_untouched(self):
        self.add_all()
        before = self.jsonl.read_bytes()
        self.run_cli("rebuild")
        self.run_cli("export")
        self.assertEqual(self.jsonl.read_bytes(), before)

    def test_usage_counts_survive_rebuild(self):
        self.add_all()
        self.run_cli("search", "shared theme", "-n", "1", "--related", "0")
        self.run_cli("rebuild")
        self.run_cli("export")
        rec = [json.loads(l) for l in self.jsonl.read_text("utf-8").splitlines()
               if "shared theme" in l][0]
        self.assertEqual(rec["used_count"], 1)

    def test_merged_duplicate_keeps_the_superseded_state(self):
        # merge=union can leave the old "current" line above the "superseded" one.
        self.jsonl.parent.mkdir(parents=True)
        cur = {"content": "Wrong fact", "status": "current", "updated_at": "2026-01-01 00:00:00"}
        old = dict(cur, status="superseded", superseded_by="x", updated_at="2026-02-01 00:00:00")
        self.jsonl.write_text(json.dumps(cur) + "\n" + json.dumps(old) + "\n", encoding="utf-8")
        self.run_cli("rebuild")
        out = self.run_cli("search", "wrong fact", "-n", "5", "--related", "0")
        self.assertNotIn("Wrong fact", out)

    def test_supersede_refuses_ambiguous_or_stale_targets(self):
        self.add_all()
        before = self.jsonl.read_bytes()
        self.run_cli("supersede", "", "anything", code=1)            # matches every fact
        self.run_cli("feedback", "%", "--good", code=1)              # LIKE wildcard
        h = self.hash_of(DEPLOY[0][0])
        self.run_cli("supersede", h, DEPLOY[0][0], code=1)           # same content
        self.assertEqual(self.jsonl.read_bytes(), before)
        self.run_cli("supersede", h, "Deploys use the release script")
        self.run_cli("supersede", h, "A fork of an old belief", code=1)  # already superseded

    def test_supersede_onto_an_existing_fact_adds_no_duplicate(self):
        self.add_all()
        self.run_cli("supersede", self.hash_of(DEPLOY[0][0]), DEPLOY[1][0])
        contents = self.jsonl_contents()
        self.assertEqual(contents.count(DEPLOY[1][0]), 1)
        out = self.run_cli("search", "staging token", "-n", "5", "--related", "0")
        self.assertIn(DEPLOY[1][0], out)

    def test_parallel_writers_lose_nothing(self):
        procs = [subprocess.Popen([sys.executable, str(CORTEX), "add", f"parallel fact {i}"],
                                  env=self.env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                 for i in range(16)]
        errors = [p.communicate()[1].decode() for p in procs if p.wait() != 0]
        self.assertEqual(errors, [])
        self.assertEqual(sorted(self.jsonl_contents()), sorted(f"parallel fact {i}" for i in range(16)))
        self.assertEqual(self.db_contents(), set(self.jsonl_contents()))

    def test_search_quality_floor(self):
        # Regression guard on the labelled benchmark in tests/eval/ (lexical mode).
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import eval_search
        s = eval_search.summarise(eval_search.run(CORTEX, self.model)["rows"])
        self.assertEqual(s["leak"], 0)
        self.assertEqual(s["all/exact"]["hit@1"], 1.0)
        floor = 0.80 if self.model.startswith("none/") else 0.95
        self.assertGreaterEqual(s["all/single"]["hit@5"], floor)


@unittest.skipUnless(os.environ.get("CORTEX_TEST_MODEL"), "set CORTEX_TEST_MODEL for semantic mode")
class CortexSemanticCase(CortexCase):
    model = os.environ.get("CORTEX_TEST_MODEL", "")


if __name__ == "__main__":
    unittest.main()
