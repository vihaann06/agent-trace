"""Merge the long-horizon cases (pilots + parallel collectors) into eval/cases-long.jsonl.

Ids are renumbered per task (warehouse-01, ...). Cases already in the output keep their ids, so
a diagnosis run can be resumed after more cases are added."""
import json
import sys
from pathlib import Path

EVAL = Path(__file__).parent
OUT = EVAL / "cases-long.jsonl"
existing = [json.loads(line) for line in OUT.read_text().splitlines()] if OUT.is_file() else []
seen = {c["run_id"] for c in existing}
sources = [EVAL / "pilot-warehouse.jsonl", EVAL / "pilot-billing.jsonl", *sorted((EVAL / "long").glob("*.jsonl"))]
added = 0
for src in sources:
    for line in src.read_text().splitlines():
        case = json.loads(line)
        if case["run_id"] in seen:
            continue
        n = sum(1 for c in existing if c["task"] == case["task"]) + 1
        case["case_id"] = f"{case['task']}-{n:02d}"
        existing.append(case)
        seen.add(case["run_id"])
        added += 1
OUT.write_text("".join(json.dumps(c) + "\n" for c in existing))
print(f"{len(existing)} cases ({added} new) -> {OUT}", file=sys.stderr)
