"""Retrieval benchmark for cortex.py: a fixed corpus and labelled queries.

    python tests/eval_search.py                  # lexical (no embedding backend)
    python tests/eval_search.py --model sentence-transformers/paraphrase-multilingual-mpnet-base-v2
    python tests/eval_search.py --cortex old_cortex.py --json   # compare versions

Corpus: tests/eval/facts.jsonl (66 facts, 6 projects, one superseded fact and a
few deliberate lexical decoys). Queries: tests/eval/queries.jsonl, 60 intents x 3
styles, in four kinds:

  exact         an identifier or command the fact contains verbatim
  paraphrase    the same question in different words
  crosslingual  Portuguese query for an English fact, or the reverse
  multi         a topic whose answer spans 2-5 facts
  none          a coding-session prompt the memory cannot answer (for a
                relevance threshold; see "calibration" in the output)

Every intent is asked in three styles, because agents do not phrase memory
lookups the way people do:

  question      a full sentence, as a person asks it
  keywords      2-6 terms, entities first. 350 real lookups by Claude agents
                averaged 4.6 words in this form
  dump          7+ terms with surrounding context. A stress case, not a model
                profile: the 12 real GPT lookups available averaged 5.6 words

The queries were written by hand with the facts in view, and many dumps name
the project, so absolute scores are optimistic. Use them to compare versions.

Each query carries a split (dev/test, alternating). Tune on dev, report test:
a change that only moves dev numbers is fitting the benchmark, not the search.

Metrics: hit@1, hit@5 and MRR for single-answer kinds (any relevant fact
counts); for multi, the share of relevant facts inside the top 5 (cov@5) and
inside the top 5 plus up to 3 related facts (cov@5+r). `leak` counts queries
where the superseded fact surfaced at all, which must stay 0.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import tempfile
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

HERE = Path(__file__).resolve().parent
KINDS = ("exact", "paraphrase", "crosslingual", "multi")


def load(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def load_cortex(cortex_path: Path, model: str, home: str):
    """Import a cortex.py under test with its own CORTEX_HOME and the eval corpus."""
    os.environ.update(CORTEX_HOME=home, CORTEX_MODEL=model, CORTEX_DEVICE="eval")
    spec = importlib.util.spec_from_file_location("cortex_under_test", cortex_path)
    assert spec is not None and spec.loader is not None, cortex_path
    cx = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cx)
    with open(Path(home) / "facts.jsonl", "w", encoding="utf-8") as fh:
        for f in load(HERE / "eval" / "facts.jsonl"):
            fh.write(json.dumps({k: v for k, v in f.items() if k != "id"},
                                ensure_ascii=False) + "\n")
    with redirect_stdout(StringIO()):
        cx.cmd_rebuild(None)
    return cx


def evaluate(cx) -> list[dict]:
    facts = load(HERE / "eval" / "facts.jsonl")
    by_id = {f["id"]: f["content"] for f in facts}
    stale = {f["content"] for f in facts if f["status"] != "current"}
    rows = []
    with cx._db() as conn:
        for q in load(HERE / "eval" / "queries.jsonl"):
            scored, mode = cx._rank(conn, q["query"], None, None)
            ranked = [r["content"] for _, r in scored]
            top = ranked[:5]
            rel = [r["content"] for _, r in cx._related(scored, 5, 3)]
            want = {by_id[i] for i in q["relevant"]}
            rank = next((i for i, c in enumerate(ranked) if c in want), None)
            rows.append(dict(q, mode=mode, rank=rank, top=top,
                             top_score=scored[0][0] if scored else 0.0,
                             cov5=len(want & set(top)) / max(1, len(want)),
                             cov5r=len(want & set(top + rel)) / max(1, len(want)),
                             leak=bool(stale & set(top + rel))))
    return rows


def run(cortex_path: Path, model: str) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        rows = evaluate(load_cortex(cortex_path, model, tmp))
    return {"rows": rows, "mode": rows[0]["mode"] if rows else "none"}


def _metrics(sel: list[dict], kind: str) -> dict:
    n = len(sel)
    if kind == "multi":
        return {"cov@5": sum(r["cov5"] for r in sel) / n,
                "cov@5+r": sum(r["cov5r"] for r in sel) / n, "n": n}
    return {"hit@1": sum(r["rank"] == 0 for r in sel) / n,
            "hit@5": sum(r["rank"] is not None and r["rank"] < 5 for r in sel) / n,
            "MRR": sum(1 / (r["rank"] + 1) for r in sel if r["rank"] is not None) / n, "n": n}


def summarise(rows: list[dict]) -> dict:
    """Keys are split/kind (all styles) and style:<style>/kind (both splits)."""
    out = {}
    styles = sorted({r.get("style", "question") for r in rows})
    groups = [(split, lambda r, s=split: s in ("all", r["split"])) for split in ("dev", "test", "all")]
    groups += [(f"style:{st}", lambda r, s=st: r.get("style", "question") == s) for st in styles]
    for label, keep in groups:
        for kind in KINDS + ("single",):
            sel = [r for r in rows if keep(r)
                   and (r["kind"] == kind or (kind == "single" and r["kind"] in KINDS[:3]))]
            if sel:
                out[f"{label}/{kind}"] = _metrics(sel, "multi" if kind == "multi" else "single")
    out["leak"] = sum(r["leak"] for r in rows)
    # Is there a score below which results can be ignored? Compare the best score of prompts the memory
    # cannot answer with the best score of correctly answered queries.
    hit = sorted(r["top_score"] for r in rows if r["kind"] in KINDS[:3] and r["rank"] == 0)
    none = sorted(r["top_score"] for r in rows if r["kind"] == "none")
    if hit and none:
        out["calibration"] = {"answered_p10": hit[len(hit) // 10], "answered_min": hit[0],
                              "unanswerable_max": none[-1],
                              "unanswerable_p90": none[min(len(none) - 1, len(none) * 9 // 10)]}
    return out


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--cortex", type=Path, default=HERE.parent / "cortex.py")
    p.add_argument("--model", default="none/forced-lexical",
                   help="fastembed model name; the default forces lexical mode")
    p.add_argument("--json", action="store_true", help="print the summary as JSON")
    p.add_argument("--misses", action="store_true", help="list failed test-split queries")
    args = p.parse_args()

    res = run(args.cortex.resolve(), args.model)
    s = summarise(res["rows"])
    if args.json:
        print(json.dumps(dict(s, mode=res["mode"]), indent=1))
        return 0
    print(f"mode: {res['mode']}   superseded leaks: {s['leak']}")
    for key, m in s.items():
        if key == "leak":
            continue
        if key == "calibration":
            print("  calibration (top score): " + "  ".join(f"{k} {v:.3f}" for k, v in m.items()))
            continue
        cells = "  ".join(f"{k} {v:.2f}" for k, v in m.items() if k != "n")
        print(f"  {key:<20} n={m['n']:<3} {cells}")
    if args.misses:
        for r in res["rows"]:
            if r["kind"] == "none":
                continue
            bad = r["cov5"] < 1 if r["kind"] == "multi" else r["rank"] != 0
            if bad:
                print(f"  miss [{r['split']}/{r['kind']}] rank={r['rank']} "
                      f"cov5={r['cov5']:.2f}  {r['query']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
