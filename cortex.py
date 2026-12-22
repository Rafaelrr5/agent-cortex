#!/usr/bin/env python3
"""
cortex.py - long-term memory for coding agents, in one file.

WHY THIS EXISTS
  An agent's context window is short-term memory. Everything it learned about
  your stack dies at the end of the session, so you re-explain the same
  procedure every week. This is the layer that survives.

ARCHITECTURE (4 tiers, only tier 1 lives here)
  L0  a small always-in-prompt file        identity + hot index (~4 KB)
  L1  THIS FILE                            on demand, unbounded: patterns,
                                           decisions, gotchas
  L2  local embeddings                     closes the semantic search
  L3  raw session transcripts              last resort

CORE PRINCIPLE - memory travels as TEXT, never as a binary.
  facts.jsonl   = source of truth, versioned in git (`merge=union`)
  cortex.db     = DERIVED, rebuildable, gitignored
Measured, not assumed: a jsonl -> db -> search roundtrip returns bit-identical
scores, and UNIQUE(content) absorbs merge duplicates on its own. That is what
makes it safe to sync across machines through git, which you must never do with
a SQLite file directly (the WAL sidecars corrupt).

RANKING - decided by measurement, not intuition (recall@5 on a 40-query set):
  lexical only (FTS5 bm25)   exact-token 100%   paraphrase   0%   recall  57%
  embeddings only            exact-token 100%   paraphrase  43%   recall 100%
  naive RRF fusion           exact-token 100%   paraphrase  14%   WORSE
Embeddings lead. Lexical enters only as a tiebreak for exact identifiers
(`createServiceRoleClient`), at low weight, because FTS5 is wrong with
confidence and drags a naive fusion below either input alone. Compare versions
with tests/eval_search.py, then on your own facts: the two can disagree.

USAGE
  python cortex.py add "fact" --category pattern --project api --tags a,b
  python cortex.py search "how did we do X" -n 5 --related 3
  python cortex.py supersede <hash> "the corrected fact"
  python cortex.py stats | export | rebuild
  python cortex.py serve        optional: keeps the model loaded, so semantic
                                search skips the model load on every call

Embeddings are optional: `pip install fastembed numpy` upgrades search from
lexical to semantic. Without them the CLI still works, and says so.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import io
import json
import math
import os
import re
import secrets
import signal
import sqlite3
import sys
import time
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None
try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None

# ------------------------------------------------------------------- paths --
CORTEX_HOME = Path(os.environ.get("CORTEX_HOME") or (Path.home() / ".cortex"))
FACTS_JSONL = CORTEX_HOME / "facts.jsonl"        # <- SOURCE OF TRUTH (git)
FACTS_LOCK = CORTEX_HOME / "facts.jsonl.lock"    # transient, not versioned
DB_PATH = CORTEX_HOME / "cortex.db"              # <- derived, gitignored
SERVE_FILE = CORTEX_HOME / "serve.json"          # port + token while `serve` runs

MODEL_NAME = os.environ.get(
    "CORTEX_MODEL", "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"
)
EMB_DIM = 768

# Weights from the measurement in the docstring. Semantic carries the answer;
# the other two only break ties.
W_LEXICAL = 0.15      # applied only above LEX_FLOOR, i.e. near-exact token hit
W_TRUST = 0.10
LEX_FLOOR = 0.85
WORD_COVER = 0.6      # share of the query a fact must hold to be listed for its words
DEVICE_PENALTY = 0.02  # a weak signal. See _rank() for why it is not a filter.


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _device() -> str:
    """Short identity of this machine, for provenance - never for filtering."""
    explicit = os.environ.get("CORTEX_DEVICE")
    if explicit:
        return explicit.strip()
    import socket

    return (socket.gethostname() or "unknown").split(".")[0].lower()


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _short(h: str) -> str:
    return h[:16]


# ------------------------------------------------------------------- store --
SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    content_hash   TEXT PRIMARY KEY,
    content        TEXT NOT NULL UNIQUE,
    category       TEXT DEFAULT 'general',
    project        TEXT DEFAULT '',
    tags           TEXT DEFAULT '',
    device         TEXT DEFAULT 'both',
    trust_score    REAL DEFAULT 0.5,
    status         TEXT DEFAULT 'current',
    superseded_by  TEXT DEFAULT '',
    used_count     INTEGER DEFAULT 0,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    terms          TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_status ON facts(status);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS embeddings (
    content_hash TEXT PRIMARY KEY,
    model        TEXT NOT NULL,
    vec          BLOB NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
    content, project, tags, terms, content='facts', content_rowid='rowid'
);
"""
FTS_COLUMNS = 4  # an index built by an older version has fewer: rebuild it


@contextmanager
def _db():
    CORTEX_HOME.mkdir(parents=True, exist_ok=True)
    # Embedding inside a write transaction can take seconds; wait, don't fail.
    conn = sqlite3.connect(str(DB_PATH), timeout=60)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        if "terms" not in {r[1] for r in conn.execute("PRAGMA table_info(facts)")}:
            conn.execute("ALTER TABLE facts ADD COLUMN terms TEXT DEFAULT ''")
        if len(conn.execute("PRAGMA table_info(facts_fts)").fetchall()) != FTS_COLUMNS:
            # The index predates project/tags search. It is derived data, so
            # drop and refill it from the facts table instead of failing.
            conn.execute("DROP TABLE facts_fts")
            conn.executescript(SCHEMA)
            conn.execute("INSERT INTO facts_fts(facts_fts) VALUES ('rebuild')")
        yield conn
        conn.commit()
    finally:
        conn.close()


@contextmanager
def _facts_lock(timeout: float = 30.0):
    """Cross-process lock around facts.jsonl.

    Two agents writing at once is the normal case, not the edge case: a cron
    job and an interactive session share this file.
    """
    CORTEX_HOME.mkdir(parents=True, exist_ok=True)
    fh = open(FACTS_LOCK, "a+b")
    deadline = time.time() + timeout
    try:
        while True:
            try:
                if fcntl is not None:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                elif msvcrt is not None:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.time() > deadline:
                    raise TimeoutError(f"facts.jsonl locked for >{timeout}s")
                time.sleep(0.1)
        yield
    finally:
        try:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            elif msvcrt is not None:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        fh.close()


# -------------------------------------------------------------- embeddings --
_MODEL = None


def _model():
    """Load the embedding model once, or return None if unavailable.

    Never raise: a machine without the optional deps must still be able to
    read and write memory, only with lexical search.
    """
    global _MODEL
    if _MODEL is not None:
        return _MODEL or None
    try:
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            from fastembed import TextEmbedding

            # fastembed's default cache is the temp folder, so a reboot or a temp
            # cleanup downloads the model (about 1 GB) again.
            cache = os.environ.get("FASTEMBED_CACHE_PATH") or str(Path.home() / ".cache" / "fastembed")
            _MODEL = TextEmbedding(model_name=MODEL_NAME, cache_dir=cache)
    except Exception:
        _MODEL = False
        return None
    return _MODEL


def _embed(texts: list[str]):
    model = _model()
    if model is None:
        return None
    import numpy as np

    # Every text in a batch is padded to the longest one. fastembed's default of
    # 256 at once took over 4 GB on a 1,100-fact rebuild; 4 was also the fastest.
    vecs = np.array(list(model.embed(texts, batch_size=4)), dtype=np.float32)
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return vecs / norms


EMBED_CHUNK = 32


def _sync_embeddings(conn: sqlite3.Connection, verbose: bool = False) -> int:
    rows = conn.execute(
        "SELECT f.content_hash, f.content FROM facts f "
        "LEFT JOIN embeddings e ON e.content_hash = f.content_hash AND e.model = ? "
        "WHERE e.content_hash IS NULL",
        (MODEL_NAME,),
    ).fetchall()
    if not rows:
        return 0
    rows.sort(key=lambda r: len(r["content"]))  # similar lengths together: less padding
    conn.commit()
    for i in range(0, len(rows), EMBED_CHUNK):
        chunk = rows[i:i + EMBED_CHUNK]
        vecs = _embed([r["content"] for r in chunk])
        if vecs is None:
            if verbose:
                print("  (no embedding backend; lexical search only)", file=sys.stderr)
            return 0
        conn.executemany(
            "INSERT OR REPLACE INTO embeddings(content_hash, model, vec) VALUES (?,?,?)",
            [(r["content_hash"], MODEL_NAME, v.tobytes()) for r, v in zip(chunk, vecs)],
        )
        conn.commit()  # an interrupted run keeps this; the next search does the rest
    return len(rows)


def _embed_new() -> None:
    """Embed facts just written, through the running service when there is one."""
    if _ask_service(["sync"]) is None:
        with _db() as conn:
            _sync_embeddings(conn)


# ------------------------------------------------------------------ jsonl ---
def _read_jsonl() -> list[dict]:
    if not FACTS_JSONL.exists():
        return []
    out, seen = [], {}
    for line in FACTS_JSONL.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue  # a half-written line from a crashed writer: skip, keep the rest
        content = (rec.get("content") or "").strip()
        if not content:
            continue
        # Dedup by CONTENT, not by line: `merge=union` on a git merge legitimately
        # produces the same fact twice, once per branch. The first line keeps
        # its position; the state comes from _newer().
        h = _hash(content)
        rec["content"] = content
        rec["content_hash"] = h
        if h in seen:
            seen[h].update(_newer(seen[h], rec))
            continue
        seen[h] = rec
        out.append(rec)
    return out


def _newer(a: dict, b: dict) -> dict:
    """Which of two copies of one fact wins after a merge.

    A supersession is never undone by a stale copy: union merge can place the
    old "current" line above the "superseded" one, and first-line-wins would
    resurrect the wrong fact. Otherwise the later update wins. Usage counts
    only grow.
    """
    a_old, b_old = a.get("status") == "superseded", b.get("status") == "superseded"
    if a_old != b_old:
        win = a if a_old else b
    else:
        win = b if b.get("updated_at", "") > a.get("updated_at", "") else a
    used = max(int(a.get("used_count", 0) or 0), int(b.get("used_count", 0) or 0))
    return dict(win, used_count=used) if "used_count" in a or "used_count" in b else dict(win)


def _write_jsonl(records: list[dict]) -> None:
    """Rewrite the file in the given order, keeping unchanged lines byte-for-byte.

    `merge=union` only works if a write never touches lines it did not change.
    A line whose parsed value is unchanged is written back as it was on disk,
    so another writer's key order or spacing does not turn into a diff.
    """
    raw = {}
    if FACTS_JSONL.exists():
        for line in FACTS_JSONL.read_text(encoding="utf-8").splitlines():
            try:
                raw.setdefault(json.dumps(json.loads(line), sort_keys=True), line)
            except json.JSONDecodeError:
                continue
    tmp = FACTS_JSONL.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        for rec in records:
            line = json.dumps(rec, ensure_ascii=False, sort_keys=True)
            fh.write(raw.get(json.dumps(rec, sort_keys=True), line) + "\n")
    tmp.replace(FACTS_JSONL)


def _append_jsonl(rec: dict) -> None:
    """Add one line at the end without rewriting the file."""
    CORTEX_HOME.mkdir(parents=True, exist_ok=True)
    with FACTS_JSONL.open("a+b") as fh:
        fh.seek(0, os.SEEK_END)
        if fh.tell():
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":
                fh.write(b"\n")  # a crashed writer left the last line open
        line = json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n"
        fh.write(line.encode("utf-8"))


def _rec_from_row(row: sqlite3.Row) -> dict:
    return {
        "content": row["content"],
        "category": row["category"],
        "project": row["project"],
        "tags": row["tags"],
        "device": row["device"],
        "trust_score": row["trust_score"],
        "status": row["status"],
        "superseded_by": row["superseded_by"],
        "used_count": row["used_count"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _split_identifiers(text: str) -> str:
    """Words hidden inside identifiers, so "service role" finds createServiceRoleClient.

    FTS5 keeps createServiceRoleClient and STAGING_TOKEN as single tokens; an
    agent that remembers the idea but not the exact name searches the parts.
    """
    parts = []
    for ident in re.findall(r"\w*(?:[a-z][A-Z]|_)\w*", text):
        parts += re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", ident)
    return " ".join(parts)


def _upsert(conn: sqlite3.Connection, rec: dict) -> None:
    content = rec["content"].strip()
    h = _hash(content)
    now = _now()
    conn.execute(
        """INSERT INTO facts (content_hash, content, category, project, tags, device,
                              trust_score, status, superseded_by, used_count,
                              created_at, updated_at, terms)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(content_hash) DO UPDATE SET
               category=excluded.category, project=excluded.project,
               tags=excluded.tags, device=excluded.device,
               trust_score=excluded.trust_score, status=excluded.status,
               superseded_by=excluded.superseded_by,
               used_count=MAX(facts.used_count, excluded.used_count),
               updated_at=excluded.updated_at, terms=excluded.terms""",
        (
            h,
            content,
            rec.get("category", "general"),
            rec.get("project", ""),
            rec.get("tags", ""),
            rec.get("device", "both"),
            float(rec.get("trust_score", 0.5)),
            rec.get("status", "current"),
            rec.get("superseded_by", ""),
            int(rec.get("used_count", 0)),
            rec.get("created_at", now),
            rec.get("updated_at", now),
            _split_identifiers(content),
        ),
    )
    rowid = conn.execute(
        "SELECT rowid FROM facts WHERE content_hash = ?", (h,)
    ).fetchone()["rowid"]
    conn.execute("INSERT OR REPLACE INTO facts_fts(rowid, content, project, tags, terms) "
                 "VALUES (?,?,?,?,?)",
                 (rowid, content, rec.get("project", ""), rec.get("tags", ""),
                  _split_identifiers(content)))


def _jsonl_signature() -> str:
    try:
        st = FACTS_JSONL.stat()
    except FileNotFoundError:
        return "missing"
    return f"{st.st_size}:{st.st_mtime_ns}"


def _reload(conn: sqlite3.Connection, usage: dict | None = None) -> int:
    """Make the facts and the text index mirror facts.jsonl exactly.

    Embeddings stay (they are keyed by content hash), so this is cheap. Usage
    counts live only in the DB until `export`, so they are carried over.
    """
    if usage is None:
        usage = dict(conn.execute("SELECT content_hash, used_count FROM facts"))
    signature = _jsonl_signature()  # before reading: a write in between must look stale
    records = _read_jsonl()
    conn.execute("DELETE FROM facts")
    conn.execute("INSERT INTO facts_fts(facts_fts) VALUES ('delete-all')")
    for rec in records:
        _upsert(conn, rec)
    conn.executemany(
        "UPDATE facts SET used_count = MAX(used_count, ?) WHERE content_hash = ?",
        [(n, h) for h, n in usage.items() if n])
    conn.execute("DELETE FROM embeddings WHERE content_hash NOT IN "
                 "(SELECT content_hash FROM facts)")
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('jsonl', ?)",
                 (signature,))
    return len(records)


def _refresh(conn: sqlite3.Connection) -> None:
    """Pick up edits made to facts.jsonl outside this tool (git pull, curation).

    A missing file is not an edit: the DB may then be the only copy left, and
    `export` can still write it back.
    """
    if not FACTS_JSONL.exists():
        return
    row = conn.execute("SELECT value FROM meta WHERE key = 'jsonl'").fetchone()
    if row is None or row[0] != _jsonl_signature():
        _reload(conn)


def _resolve(records: list[dict], prefix: str):
    """The one record whose hash starts with `prefix`, or an error message."""
    prefix = prefix.strip().lower()
    if len(prefix) < 6 or not re.fullmatch(r"[0-9a-f]+", prefix):
        return None, f"need at least 6 hex characters of a hash, got {prefix!r}"
    found = [r for r in records if r["content_hash"].startswith(prefix)]
    if len(found) != 1:
        return None, f"{len(found)} facts start with {prefix}"
    return found[0], ""


# ---------------------------------------------------------------- ranking ---
def _bm25_scores(conn: sqlite3.Connection, query: str) -> dict:
    """FTS5 bm25 over the content, normalised to 0..1. Semantic mode only.

    Used above LEX_FLOOR as a bonus for the best token match. _lexical_scores
    looked better here on tests/eval but worse on a real 1,100-fact store: in
    blind pairs over real agent queries it won 13 and lost 25.
    """
    terms = [t for t in re.findall(r"[\w.]{3,}", query) if t]
    if not terms:
        return {}
    match = "content : (" + " OR ".join(f'"{t}"' for t in terms) + ")"
    try:
        rows = conn.execute(
            "SELECT f.content_hash AS h, bm25(facts_fts) AS s "
            "FROM facts_fts JOIN facts f ON f.rowid = facts_fts.rowid "
            "WHERE facts_fts MATCH ? ORDER BY s LIMIT 200",
            (match,),
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    if not rows:
        return {}
    scores = {r["h"]: -float(r["s"]) for r in rows}  # bm25: lower is better
    lo, hi = min(scores.values()), max(scores.values())
    if hi == lo:  # one hit, or a tie: every match is the best match, not the worst
        return {h: 1.0 for h in scores}
    return {h: (s - lo) / (hi - lo) for h, s in scores.items()}


def _lexical_scores(conn: sqlite3.Connection, query: str) -> dict:
    """Share of the query each current fact covers, 0..1, weighted by rarity.

    Ranks alone when there is no embedding backend.

    Every query word is looked up on its own (content, project, tags and the
    words inside identifiers) and weighted by its inverse document frequency, so
    a fact that holds the rare identifier scores high and one that only shares
    "the" or "release" scores near 0. Words of 5+ letters match on their stem
    (all but the last two letters, at least 4) so "backups" finds "backup".
    """
    words = list(dict.fromkeys(w.lower() for w in re.findall(r"[\w.]{2,}", query)))
    if not words:
        return {}
    n = conn.execute("SELECT COUNT(*) FROM facts WHERE status = 'current'").fetchone()[0]
    weight, matched = {}, {}
    for w in words:
        if w.isalpha() and len(w) >= 5:
            pattern = f'"{w[:max(4, len(w) - 2)]}"*'
        elif w.isalpha() and len(w) == 4:
            pattern = f'"{w}"*'
        else:
            pattern = f'"{w}"'  # identifiers, numbers, dotted names: exact
        try:
            hits = [r[0] for r in conn.execute(
                "SELECT f.content_hash FROM facts_fts JOIN facts f ON f.rowid = facts_fts.rowid "
                "WHERE facts_fts MATCH ? AND f.status = 'current'", (pattern,))]
        except sqlite3.OperationalError:
            hits = []  # a word FTS5 cannot parse (e.g. only dots) matches nothing
        weight[w] = math.log(1 + (n - len(hits) + 0.5) / (len(hits) + 0.5))
        for h in hits:
            matched.setdefault(h, set()).add(w)
    total = sum(weight.values()) or 1.0
    return {h: sum(weight[w] for w in ws) / total for h, ws in matched.items()}


def _rank(conn, query: str, project: str | None, category: str | None):
    rows = conn.execute("SELECT * FROM facts WHERE status = 'current'").fetchall()
    if not rows:
        return [], "none"

    hashes = [r["content_hash"] for r in rows]

    mode = "lexical"
    sem = {}
    qv = _embed([query])
    if qv is not None:
        import numpy as np

        stored = {
            r["content_hash"]: np.frombuffer(r["vec"], dtype=np.float32)
            for r in conn.execute(
                "SELECT content_hash, vec FROM embeddings WHERE model = ?", (MODEL_NAME,)
            )
        }
        if stored:
            mode = "semantic"
            q = qv[0]
            for h in hashes:
                v = stored.get(h)
                if v is not None and v.shape[0] == q.shape[0]:
                    sem[h] = float(q @ v)

    lex = (_bm25_scores if mode == "semantic" else _lexical_scores)(conn, query)
    dev = _device()
    scored = []
    for r in rows:
        h = r["content_hash"]
        lx = lex.get(h, 0.0)
        s = sem.get(h, lx if mode == "lexical" else 0.0)
        if mode == "semantic":
            s += W_LEXICAL * lx * (lx > LEX_FLOOR)
        s += W_TRUST * float(r["trust_score"])
        # Device is a WEAK tiebreak and never a filter. Measured: at a 0.55
        # multiplier the right fact fell 54 positions. The cause is conceptual -
        # `device` records WHERE A PATH EXISTS, not where the knowledge matters.
        # Only absolute paths are genuinely machine-specific.
        if r["device"] not in ("both", "", dev):
            s -= DEVICE_PENALTY
        # Soft filters. Divide negatives: a negative cosine times 0.5 would rise.
        if project and project.lower() not in (r["project"] or "").lower():
            s = s * 0.5 if s >= 0 else s / 0.5
        if category and r["category"] != category:
            s = s * 0.4 if s >= 0 else s / 0.4
        scored.append((s, r))
    scored.sort(key=lambda t: t[0], reverse=True)
    return scored, mode


def _related(scored: list, shown: int, limit: int,
             alpha: float = 0.5, seeds: int = 10) -> list:
    """Facts linked to the top results through the same project + a shared tag.

    Answers that span several facts (a decision, its reason, the gotcha found
    later) rank poorly one by one: only the fact closest to the query wins.
    Measured on 26 multi-fact questions: top-5 fully covered 11, top-8 covered
    14, top-5 plus up to 3 of these covered 17. They are listed apart, after the
    top results, because boosting them inside the main ranking cost single-fact
    hits. Edges come from project and tags at query time; nothing is stored.
    """
    if limit <= 0 or shown >= len(scored):
        return []
    groups: dict[tuple, list[int]] = {}
    for i, (_, r) in enumerate(scored):
        project = (r["project"] or "").strip().lower()
        if not project:
            continue
        for tag in {t.strip().lower() for t in (r["tags"] or "").split(",") if t.strip()}:
            groups.setdefault((project, tag), []).append(i)
    edges: dict[int, dict[int, float]] = {}
    for members in groups.values():
        # Skip singletons and hub groups: a tag on 25+ facts links everything.
        if 2 <= len(members) <= 25:
            w = 1.0 / math.log(1 + len(members))
            for a in members:
                for b in members:
                    if a != b:
                        edges.setdefault(a, {})[b] = edges.get(a, {}).get(b, 0.0) + w
    bonus: dict[int, float] = {}
    for a in range(min(seeds, len(scored))):
        nbrs = edges.get(a, {})
        top = max(nbrs.values(), default=1.0)
        for b, w in nbrs.items():
            bonus[b] = max(bonus.get(b, 0.0), alpha * (w / top) * scored[a][0])
    picks = sorted((i for i in bonus if i >= shown),
                   key=lambda i: -(scored[i][0] + bonus[i]))
    return [scored[i] for i in picks[:limit]]


def _word_match(conn: sqlite3.Connection, query: str, shown: set) -> str | None:
    """Hash of the fact that best holds the query's own words, if not already shown.

    Listed apart, never ranked: embeddings lead, but they miss rare names. On 322
    real queries over a private store this kind of match was missing from the top
    5 in 30, and there it beat the 5th result 17 to 7 (6 ties; blind, one judge).
    """
    cover = _lexical_scores(conn, query)
    best = max(cover, key=lambda h: cover[h], default=None)
    return best if best is not None and best not in shown and cover[best] >= WORD_COVER else None


# --------------------------------------------------------------- commands ---
def cmd_add(args) -> int:
    content = args.content.strip()
    if not content:
        print("empty fact", file=sys.stderr)
        return 2
    rec = {
        "content": content,
        "category": args.category,
        "project": args.project or "",
        "tags": args.tags or "",
        "device": args.device or _device(),
        "trust_score": args.trust,
        "status": "current",
        "superseded_by": "",
        "used_count": 0,
        "created_at": _now(),
        "updated_at": _now(),
    }
    with _facts_lock():
        records = _read_jsonl()
        if any(r["content_hash"] == _hash(content) for r in records):
            print(f"already known: {_short(_hash(content))}")
            return 0
        _append_jsonl(rec)
    with _db() as conn:
        _upsert(conn, rec)
    _embed_new()
    print(f"added {_short(_hash(content))}  [{rec['category']}]")
    return 0


def cmd_supersede(args) -> int:
    """Replace a fact instead of editing it. History is the point.

    An agent that silently rewrites what it believed cannot be audited, and a
    wrong fact that was never marked wrong comes back through any sync.
    """
    new_content = args.content.strip()
    new_hash = _hash(new_content)
    with _facts_lock():
        records = _read_jsonl()
        target, err = _resolve(records, args.hash)
        if target is None:
            print(err, file=sys.stderr)
            return 1
        if target.get("status", "current") != "current":
            # Superseding an old belief again would fork the history.
            print(f"{_short(target['content_hash'])} is already superseded by "
                  f"{_short(target.get('superseded_by', ''))}; supersede that one",
                  file=sys.stderr)
            return 1
        if not new_content or new_hash == target["content_hash"]:
            print("the new content must differ from the old one", file=sys.stderr)
            return 1
        target["status"] = "superseded"
        target["superseded_by"] = new_hash
        target["updated_at"] = _now()
        existing = next((r for r in records if r["content_hash"] == new_hash), None)
        if existing is not None:
            # The correction is already a fact: point at it instead of adding a twin.
            existing.update(status="current", superseded_by="", updated_at=_now())
            new_rec = {k: v for k, v in existing.items() if k != "content_hash"}
        else:
            new_rec = {
                "content": new_content,
                "category": target.get("category", "general"),
                "project": target.get("project", ""),
                "tags": target.get("tags", ""),
                "device": target.get("device", "both"),
                "trust_score": float(target.get("trust_score", 0.5)),
                "status": "current",
                "superseded_by": "",
                "used_count": 0,
                "created_at": _now(),
                "updated_at": _now(),
            }
            records.append(dict(new_rec, content_hash=new_hash))
        _write_jsonl([{k: v for k, v in r.items() if k != "content_hash"} for r in records])
    with _db() as conn:
        _refresh(conn)
    _embed_new()
    print(f"{_short(target['content_hash'])} superseded by {_short(new_hash)}")
    return 0


def cmd_search(args) -> int:
    with _db() as conn:
        _refresh(conn)
        _sync_embeddings(conn)
        scored, mode = _rank(conn, args.query, args.project, args.category)
        hits = scored[:args.n]
        related = _related(scored, len(hits), args.related)
        if not hits:
            print("no facts stored yet" if not _read_jsonl() else "no match")
            return 0
        print(f"search: {args.query!r}   ({mode}, device {_device()})")
        print("-" * 72)
        for i, (score, r) in enumerate(hits, 1):
            print(f"  {i}. [{score:.3f}] {r['content']}")
            meta = f"{r['category']} · trust {r['trust_score']:.2f} · used {r['used_count']}x · {r['updated_at'][:10]}"
            if r["project"]:
                meta += f" · {r['project']}"
            print(f"     {_short(r['content_hash'])} · {meta}")
        if related:
            print("  related (same project and tag as the results above):")
            for _, r in related:
                print(f"  +  {r['content']}")
                print(f"     {_short(r['content_hash'])} · {r['category']} · {r['project']}")
        if mode == "semantic":
            h = _word_match(conn, args.query, {r["content_hash"] for _, r in hits + related})
            r = next((r for _, r in scored if r["content_hash"] == h), None)
            if r is not None:
                print("  matches the words of the search:")
                print(f"  +  {r['content']}")
                print(f"     {_short(h)} · {r['category']} · {r['project']}")
        conn.executemany(
            "UPDATE facts SET used_count = used_count + 1 WHERE content_hash = ?",
            [(r["content_hash"],) for _, r in hits],
        )
    return 0


def cmd_feedback(args) -> int:
    delta = 0.1 if args.good else -0.1
    with _facts_lock():
        records = _read_jsonl()
        target, err = _resolve(records, args.hash)
        if target is None:
            print(err, file=sys.stderr)
            return 1
        new_trust = round(max(0.0, min(1.0, float(target.get("trust_score", 0.5)) + delta)), 2)
        target["trust_score"] = new_trust
        target["updated_at"] = _now()
        _write_jsonl([{k: v for k, v in r.items() if k != "content_hash"} for r in records])
    with _db() as conn:
        _refresh(conn)
    print(f"{_short(target['content_hash'])} trust -> {new_trust:.2f}")
    return 0


def cmd_rebuild(args) -> int:
    """Drop the derived DB and rebuild it from the text. The safety net.

    After any git merge, this is the only recovery step needed - which is the
    whole reason the truth lives in jsonl. A fact removed from the jsonl leaves
    the index too: nothing survives that the text does not hold.
    """
    usage = {}
    if DB_PATH.exists():
        if not FACTS_JSONL.exists():
            print(f"{FACTS_JSONL} is missing and {DB_PATH} may be the only copy; "
                  "run `export` first, or delete the database to start empty", file=sys.stderr)
            return 1
        try:
            with _db() as conn:
                usage = dict(conn.execute("SELECT content_hash, used_count FROM facts"))
        except sqlite3.DatabaseError:
            pass  # a corrupt DB is exactly what rebuild is for
        DB_PATH.unlink()
    with _db() as conn:
        count = _reload(conn, usage)
        n = _sync_embeddings(conn, verbose=True)
    print(f"rebuilt {count} facts from {FACTS_JSONL} ({n} embedded)")
    return 0


def cmd_export(args) -> int:
    """Merge DB state (trust, use counts) into facts.jsonl, keeping line order.

    The jsonl wins on facts the DB has not seen yet (received through a merge
    before a rebuild), so export never erases them. New facts go last.
    """
    with _db() as conn:
        rows = conn.execute("SELECT * FROM facts ORDER BY created_at").fetchall()
    with _facts_lock():
        records = _read_jsonl()
        by_hash = {r["content_hash"]: r for r in records}
        for row in rows:
            db_rec = _rec_from_row(row)
            old = by_hash.get(row["content_hash"])
            if old is None:
                records.append(db_rec)
            elif db_rec["updated_at"] >= old.get("updated_at", ""):
                db_rec["used_count"] = max(db_rec["used_count"], int(old.get("used_count", 0)))
                old.update(db_rec)
        _write_jsonl([{k: v for k, v in r.items() if k != "content_hash"} for r in records])
    print(f"exported {len(rows)} facts to {FACTS_JSONL}")
    return 0


def cmd_stats(args) -> int:
    records = _read_jsonl()
    with _db() as conn:
        _refresh(conn)
        db_n = conn.execute("SELECT COUNT(*) c FROM facts").fetchone()["c"]
        cur = conn.execute(
            "SELECT COUNT(*) c FROM facts WHERE status='current'"
        ).fetchone()["c"]
        emb = conn.execute("SELECT COUNT(*) c FROM embeddings").fetchone()["c"]
        cats = conn.execute(
            "SELECT category, COUNT(*) c FROM facts WHERE status='current' "
            "GROUP BY category ORDER BY c DESC"
        ).fetchall()
    print(f"jsonl {len(records)} · db {db_n} · current {cur} · embedded {emb}")
    print(f"backend: {'semantic' if _model() else 'lexical only (pip install fastembed numpy)'}")
    for c in cats:
        print(f"  {c['category']:<16} {c['c']}")
    return 0


# ---------------------------------------------------------------- service ---
_SERVING = False


def _ask_service(argv: list[str], timeout: float = 60) -> dict | None:
    """Run a command in the `serve` process, or None when it should run here.

    Only a shortcut: no service, a dead one or one with another model all fall
    back to the normal path with the same result.
    """
    if _SERVING:
        return None
    try:
        info = json.loads(SERVE_FILE.read_text(encoding="utf-8"))
        if info["model"] != MODEL_NAME:
            return None
        conn = http.client.HTTPConnection("127.0.0.1", info["port"], timeout=timeout)
        try:
            conn.request("POST", "/", json.dumps(argv).encode("utf-8"),
                         {"X-Cortex-Token": info["token"]})
            res = conn.getresponse()
            return json.loads(res.read()) if res.status == 200 else None
        finally:
            conn.close()
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        return None


def cmd_serve(args) -> int:
    """Hold the model in memory and answer `search` for other processes.

    Loopback only. serve.json carries a random token and is readable by its owner
    only, so a web page or another user cannot read the memory through the port.
    Exits when cortex.py changes; run it under something that restarts it.
    """
    global _SERVING
    if _model() is None:
        print("no embedding backend: lexical search has no model to keep loaded", file=sys.stderr)
        return 1
    _SERVING = True
    token = secrets.token_hex(16)

    def run(argv: list[str]) -> dict:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            if argv == ["sync"]:
                with _db() as conn:
                    _refresh(conn)
                    _sync_embeddings(conn)
                code = 0
            else:
                a = _parser().parse_args(argv)
                code = a.func(a)
        return {"code": code, "out": out.getvalue(), "err": err.getvalue()}

    class Handler(BaseHTTPRequestHandler):
        timeout = 10  # a client that connects and says nothing must not block the rest

        def do_POST(self):
            if not secrets.compare_digest(self.headers.get("X-Cortex-Token") or "", token):
                return self.send_error(403)
            try:
                argv = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                if argv != ["sync"] and argv[:1] != ["search"]:
                    return self.send_error(400)
                body = json.dumps(run(argv)).encode("utf-8")
            except (Exception, SystemExit) as e:  # the client then runs it itself
                print(f"cortex serve: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
                return self.send_error(500)
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # so the finally below runs
    source = Path(__file__).resolve()
    stamp = source.stat().st_mtime_ns
    run(["sync"])
    with HTTPServer(("127.0.0.1", 0), Handler) as server:  # one request at a time
        server.timeout = 30
        tmp = SERVE_FILE.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        try:  # from here on, a stop must also remove the state file
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as fh:
                json.dump({"port": server.server_port, "token": token, "model": MODEL_NAME}, fh)
            tmp.replace(SERVE_FILE)
            print(f"cortex serve: ready on 127.0.0.1:{server.server_port}", flush=True)
            while source.exists() and source.stat().st_mtime_ns == stamp:
                server.handle_request()
        except KeyboardInterrupt:
            pass
        finally:
            try:
                if json.loads(SERVE_FILE.read_text(encoding="utf-8")).get("token") == token:
                    SERVE_FILE.unlink()
            except (OSError, ValueError):
                pass
    return 0


def main() -> int:
    args = _parser().parse_args()
    if args.cmd == "search":
        answer = _ask_service(sys.argv[1:])
        if answer is not None:
            sys.stdout.write(answer["out"])
            sys.stderr.write(answer["err"])
            return answer["code"]
    return args.func(args)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cortex", description=__doc__.split("\n")[1])
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("add", help="store one atomic fact")
    a.add_argument("content")
    a.add_argument("--category", default="general")
    a.add_argument("--project", default="")
    a.add_argument("--tags", default="")
    a.add_argument("--device", default="")
    a.add_argument("--trust", type=float, default=0.5)
    a.set_defaults(func=cmd_add)

    s = sub.add_parser("search", help="semantic search over current facts")
    s.add_argument("query")
    s.add_argument("-n", type=int, default=5)
    s.add_argument("--project", default=None)
    s.add_argument("--category", default=None)
    s.add_argument("--related", type=int, default=3,
                   help="facts linked by project + tag, listed after the top N (0 = off)")
    s.set_defaults(func=cmd_search)

    sp = sub.add_parser("supersede", help="replace a fact, keeping the old one")
    sp.add_argument("hash")
    sp.add_argument("content")
    sp.set_defaults(func=cmd_supersede)

    f = sub.add_parser("feedback", help="nudge a fact's trust score")
    f.add_argument("hash")
    g = f.add_mutually_exclusive_group(required=True)
    g.add_argument("--good", action="store_true")
    g.add_argument("--bad", action="store_true")
    f.set_defaults(func=cmd_feedback)

    for name, fn, helptext in (
        ("rebuild", cmd_rebuild, "rebuild the DB from facts.jsonl"),
        ("export", cmd_export, "write the DB back out to facts.jsonl"),
        ("stats", cmd_stats, "counts and backend in use"),
        ("serve", cmd_serve, "keep the model loaded so semantic search is fast"),
    ):
        sp2 = sub.add_parser(name, help=helptext)
        sp2.set_defaults(func=fn)

    return p


if __name__ == "__main__":
    sys.exit(main())
