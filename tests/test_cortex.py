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
                    CORTEX_DEVICE="test", CORTEX_MODEL=self.model,
                    # HOME is fake here; keep one model cache for all tests.
                    FASTEMBED_CACHE_PATH=os.environ.get("FASTEMBED_CACHE_PATH")
                    or str(Path.home() / ".cache" / "fastembed"))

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


FAKE_FASTEMBED = '''
import hashlib, os
import numpy as np

class TextEmbedding:
    """Bag of words into 768 buckets. Logs every load, so a test can count them."""
    def __init__(self, model_name, cache_dir=None):
        with open(os.environ["FAKE_LOADS"], "a") as fh:
            fh.write(f"{os.getpid()} {cache_dir}\\n")
    def embed(self, texts, batch_size=256):
        for t in texts:
            v = np.zeros(768, dtype=np.float32)
            for w in t.lower().split():
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 768] += 1
            yield v
'''

try:
    import numpy  # noqa: F401
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False


@unittest.skipUnless(HAS_NUMPY, "semantic mode needs numpy")
class ServeCase(CortexCase):
    """`serve` with a stand-in for fastembed, so nothing is downloaded."""
    model = "fake"

    def setUp(self):
        super().setUp()
        lib = self.home / "lib"
        lib.mkdir()
        (lib / "fastembed.py").write_text(FAKE_FASTEMBED, encoding="utf-8")
        self.loads = self.home / "loads.txt"
        self.state = self.home / ".cortex" / "serve.json"
        self.server = None

    def tearDown(self):
        if self.server and self.server.poll() is None:
            self.server.kill()
        if self.server:
            self.server.communicate()
        super().tearDown()

    def env(self):
        return dict(super().env(), PYTHONPATH=str(self.home / "lib"), FAKE_LOADS=str(self.loads))

    def start(self, script=CORTEX):
        self.server = subprocess.Popen([sys.executable, str(script), "serve"], env=self.env(),
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.assertIn("ready on 127.0.0.1", self.server.stdout.readline())

    def load_count(self):
        return len(self.loads.read_text().splitlines()) if self.loads.exists() else 0

    def post(self, argv, token):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", json.loads(self.state.read_text())["port"], timeout=10)
        try:
            conn.request("POST", "/", json.dumps(argv).encode(), {"X-Cortex-Token": token})
            return conn.getresponse().status
        finally:
            conn.close()

    @unittest.skip("the stand-in is not a real embedder; run with CORTEX_TEST_MODEL instead")
    def test_search_quality_floor(self):
        pass

    def test_same_answer_without_loading_the_model(self):
        self.add_all()
        local = self.run_cli("search", "shared theme", "-n", "2")
        self.start()
        loads = self.load_count()
        served = self.run_cli("search", "shared theme", "-n", "2")
        self.assertEqual(served.replace("used 1x", "used 0x"), local)
        self.run_cli("add", "Tokens rotate every ninety days")
        self.assertIn("ninety days", self.run_cli("search", "tokens rotate", "-n", "1"))
        self.assertEqual(self.load_count(), loads)  # none of the clients loaded it
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0], len(DEPLOY) + 1)

    def test_token_and_commands_are_checked(self):
        self.add_all()
        self.start()
        token = json.loads(self.state.read_text())["token"]
        self.assertEqual(self.post(["search", "theme"], "wrong"), 403)
        self.assertEqual(self.post(["add", "planted"], token), 400)
        self.assertEqual(self.post(["search", "theme"], token), 200)
        if os.name == "posix":
            self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)

    def test_killed_service_falls_back(self):
        self.add_all()
        self.start()
        self.server.kill()
        self.server.wait()
        self.assertTrue(self.state.exists())  # stale file left behind on purpose
        self.assertIn("shared theme", self.run_cli("search", "shared theme", "-n", "1"))

    @unittest.skipUnless(os.name == "posix", "terminate() is a hard kill on Windows")
    def test_clean_stop_removes_the_state_file(self):
        self.start()
        self.server.terminate()
        self.assertEqual(self.server.wait(timeout=10), 0)
        self.assertFalse(self.state.exists())

    def test_rare_word_is_listed_when_the_ranking_misses_it(self):
        # The stand-in embeds whole words, so a plural hides the fact from it.
        for i in range(6):
            self.run_cli("add", f"backups note number {i}")
        self.run_cli("add", "The zorbax backup lives on the second disk and is checked weekly by a job")
        out = self.run_cli("search", "backups zorbaxes", "-n", "5", "--related", "0")
        self.assertIn("zorbax", out.split("matches the words of the search:")[1])

    def test_model_cache_is_not_the_temp_folder(self):
        env = self.env()
        env.pop("FASTEMBED_CACHE_PATH")
        subprocess.run([sys.executable, str(CORTEX), "search", "x"], env=env, check=True,
                       capture_output=True)
        subprocess.run([sys.executable, str(CORTEX), "add", "y"], env=env, check=True, capture_output=True)
        self.assertIn(os.path.join(".cache", "fastembed"), self.loads.read_text())


@unittest.skipUnless(HAS_NUMPY, "semantic mode needs numpy")
class InterruptedEmbeddingCase(unittest.TestCase):
    def test_interrupted_run_keeps_finished_chunks(self):
        import importlib.util
        import numpy as np
        from unittest import mock
        src = Path(__file__).resolve().parent.parent / "cortex.py"
        with tempfile.TemporaryDirectory() as home, \
                mock.patch.dict(os.environ, {"CORTEX_HOME": home}):
            spec = importlib.util.spec_from_file_location("cortex_interrupted", src)
            cx = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cx)
            cx.FACTS_JSONL.write_text("".join(
                json.dumps({"content": f"fact number {i}"}) + "\n" for i in range(80)), encoding="utf-8")
            calls = []

            def embed(texts):
                calls.append(len(texts))
                if len(calls) == 3:
                    raise KeyboardInterrupt
                return np.ones((len(texts), 768), dtype=np.float32)

            with mock.patch.object(cx, "_embed", embed):
                with self.assertRaises(KeyboardInterrupt):
                    with cx._db() as conn:
                        cx._reload(conn)
                        cx._sync_embeddings(conn)
                with cx._db() as conn:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0], 64)
                    self.assertEqual(cx._sync_embeddings(conn), 16)


@unittest.skipUnless(os.environ.get("CORTEX_TEST_MODEL"), "set CORTEX_TEST_MODEL for semantic mode")
class CortexSemanticCase(CortexCase):
    model = os.environ.get("CORTEX_TEST_MODEL", "")


if __name__ == "__main__":
    unittest.main()
