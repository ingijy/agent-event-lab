"""Offline reconciliation of the six matrix files: 360 rows and 1,452 raw calls."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from make_summary import build

DATA = HERE / "data"
EXPECTED_FILES = 12


def main():
    files = sorted(DATA.glob("matrix-*.jsonl"))
    rows = []
    raw = []
    for path in files:
        part = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        rows.extend(part)
        raw.extend((path.name, c) for row in part for c in row.get("raw_model_calls", []))
    statuses = {}
    for row in rows:
        statuses[row.get("status")] = statuses.get(row.get("status"), 0) + 1
    bad_usage = [name for name, c in raw
                 if not (isinstance(c.get("usage"), (list, tuple)) and len(c["usage"]) == 2
                         and all(isinstance(x, int) and x >= 0 for x in c["usage"]))]
    summary = build()
    saved = json.loads((HERE / "summary.json").read_text(encoding="utf-8"))
    methods = [a for mod in summary["models"].values()
               for key in ("baseline_r1", "baseline_r2", "rule_first_r1", "rule_first_r2")
               for a in mod[key].values()]
    result = {
        "matrix_files": len(files), "rows": len(rows), "raw_calls": len(raw),
        "statuses": statuses, "missing_or_invalid_usage": len(bad_usage),
        "summary_matches_rebuild": summary == saved,
        "planned": sum(a["planned"] for a in methods),
        "completed": sum(a["completed"] for a in methods),
        "failed": sum(a["failed"] for a in methods),
        "missing_usage": sum(a["missing_usage"] for a in methods),
        "empty_candidate_direct": {rep: sum(mod[f"baseline_{rep}"]["direct"]["empty_event_calls"]
                                              for mod in summary["models"].values())
                                   for rep in ("r1", "r2")},
        "empty_candidate_batch": {rep: sum(mod[f"baseline_{rep}"]["batch"]["empty_event_calls"]
                                             for mod in summary["models"].values())
                                  for rep in ("r1", "r2")},
    }
    ok = (len(files) == EXPECTED_FILES and len(rows) == 360 and len(raw) == 1452
          and statuses == {"ok": 360} and not bad_usage and result["summary_matches_rebuild"]
          and result["planned"] == result["completed"] == 360 and result["failed"] == 0
          and result["missing_usage"] == 0
          and result["empty_candidate_direct"] == {"r1": 414, "r2": 414}
          and result["empty_candidate_batch"] == {"r1": 12, "r2": 12})
    # The six historical summary fields were 0 for r1 (three models x direct/batch).
    # Raw receipts give 3 * 138 and 3 * 4. Every other historical numeric cell is equal.
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
