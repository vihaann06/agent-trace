"""Copy the runs an evaluation used into a self-contained AgenTrace data directory.

    python evaluation/export_runs.py --from ~/.agentrace --to evaluation/data/agentrace-home

The run ids are every ``run_id`` in the evaluation's case files and every run of the H2 pilot
(``original_run_id`` and ``run_id`` in its results). For each run it copies the run and
everything recorded for it (events, file versions, edges, checkpoints, controls), the record of
which API key sent it, with the key's hash removed, and the file contents its versions and
checkpoints refer to. Nothing else in the source directory is copied: no other runs, agents,
diagnoses or forked workspaces.

``evaluation/run_diagnosis.py --home <copy of the output>`` then diagnoses exactly the runs in
the results, and ``python evaluation/export_runs.py --check`` confirms that what each debugging
condition sees is identical in the source and in the export.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from agentrace.storage.database import Database  # noqa: E402

RESULTS = REPO / "evaluation" / "results"
DEFAULT_OUT = REPO / "evaluation" / "data" / "agentrace-home"
RUN_TABLES = ["events", "artifact_versions", "edges", "checkpoints", "run_controls"]


def evaluated_run_ids() -> list[str]:
    ids: set[str] = set()
    for path in [*RESULTS.glob("**/cases.jsonl"), RESULTS / "h1-sota" / "repeat-order.jsonl"]:
        ids |= {json.loads(line)["run_id"] for line in path.read_text().splitlines() if line.strip()}
    for line in (RESULTS / "h2-pilot" / "results.jsonl").read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            ids |= {row["original_run_id"]} | ({row["run_id"]} if row.get("run_id") else set())
    return sorted(ids)


def _rows(conn: sqlite3.Connection, table: str, where: str, ids: list[str]) -> list[dict]:
    marks = ", ".join("?" for _ in ids)
    cur = conn.execute(f"SELECT * FROM {table} WHERE {where} IN ({marks}) ORDER BY rowid", ids)
    return [dict(r) for r in cur.fetchall()]


def _insert(conn: sqlite3.Connection, table: str, rows: list[dict]) -> None:
    for row in rows:
        cols = ", ".join(row)
        conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({', '.join('?' for _ in row)})", list(row.values()))


def export(src_home: Path, dst_home: Path, run_ids: list[str]) -> dict[str, int]:
    if dst_home.exists():
        raise SystemExit(f"{dst_home} exists; remove it first")
    src = sqlite3.connect(f"file:{src_home / 'agentrace.db'}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    runs = _rows(src, "runs", "run_id", run_ids)
    missing = set(run_ids) - {r["run_id"] for r in runs}
    if missing:
        raise SystemExit(f"{len(missing)} runs not in {src_home}: {sorted(missing)[:5]}")

    Database(dst_home / "agentrace.db").close()  # creates the current schema
    dst = sqlite3.connect(dst_home / "agentrace.db")
    counts = {"runs": len(runs)}
    for run in runs:
        run["owner_id"] = None
    _insert(dst, "runs", runs)
    for table in RUN_TABLES:
        rows = _rows(src, table, "run_id", run_ids)
        _insert(dst, table, rows)
        counts[table] = len(rows)
    sources = _rows(src, "run_sources", "run_id", run_ids)
    keys = _rows(src, "api_keys", "key_id", sorted({s["key_id"] for s in sources}))
    for key in keys:  # only the key's name and project are shown anywhere; its hash is not needed
        key["secret_hash"] = "removed"
        key["owner_id"] = None
    _insert(dst, "api_keys", keys)
    _insert(dst, "run_sources", sources)
    counts["run_sources"] = len(sources)
    dst.commit()

    hashes = {r["content_hash"] for r in _rows(src, "artifact_versions", "run_id", run_ids) if r["content_hash"]}
    for r in _rows(src, "checkpoints", "run_id", run_ids):
        hashes |= {e["content_hash"] for e in json.loads(r["workspace_manifest"])["entries"].values()}
    for h in sorted(hashes):
        target = dst_home / "blobs" / h[:2] / h[2:]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src_home / "blobs" / h[:2] / h[2:], target)
    counts["blobs"] = len(hashes)

    dst.execute("PRAGMA journal_mode=DELETE")  # one self-contained file, no -wal/-shm
    dst.execute("VACUUM")
    dst.close()
    return counts


def views(home: Path, run_ids: list[str]) -> dict[str, str]:
    """What each debugging condition is given about each run, rendered to text."""
    from agentrace.core.queries import TraceQueries
    from agentrace.debugger.raw_trace import export_raw_trace, render
    from agentrace.debugger.span_tools import export_spans
    from agentrace.storage.home import Store

    store = Store.open(home)
    q = TraceQueries(store)
    out = {}
    for run_id in run_ids:
        out[f"{run_id} raw"] = render(export_raw_trace(store, run_id))
        out[f"{run_id} raw_diffs"] = render(export_raw_trace(store, run_id, diffs=True))
        out[f"{run_id} span_diffs"] = json.dumps(export_spans(store, run_id, diffs=True), sort_keys=True, default=str)
        out[f"{run_id} graph summary"] = q.get_run_summary(run_id).model_dump_json()
        out[f"{run_id} graph checkpoints"] = json.dumps([c.model_dump(mode="json") for c in q.list_checkpoints(run_id)])
        for v in q.get_run_summary(run_id).validations:
            for direction in ("get_dependencies", "get_dependents"):
                out[f"{run_id} graph {direction} {v.event_id}"] = getattr(q, direction)(v.event_id).model_dump_json()
    store.close()
    return out


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--from", dest="src", type=Path, default=Path.home() / ".agentrace")
    p.add_argument("--to", dest="dst", type=Path, default=DEFAULT_OUT)
    p.add_argument("--check", action="store_true", help="compare what the debugger sees in --from and --to")
    args = p.parse_args()
    run_ids = evaluated_run_ids()
    if args.check:
        a, b = views(args.src, run_ids), views(args.dst, run_ids)
        differ = [k for k in a if a[k] != b.get(k)]
        print(f"{len(a)} views of {len(run_ids)} runs compared: {len(differ)} differ")
        for k in differ[:10]:
            print("  differs:", k)
        return 1 if differ else 0
    counts = export(args.src.expanduser(), args.dst, run_ids)
    size = sum(f.stat().st_size for f in args.dst.rglob("*") if f.is_file())
    print(f"exported {counts} to {args.dst} ({size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
