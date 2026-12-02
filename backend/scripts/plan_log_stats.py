"""Who decided each v2 plan, from the planner log (V2_PLAN_LOG, JSON lines).

    python scripts/plan_log_stats.py                       # backend/logs/v2_plans.jsonl
    python scripts/plan_log_stats.py path/to/plans.jsonl

Counts plans by who decided (model first time, model after repair, rules) and lists why the model's plans were
blocked or failed. Rows written before the repair step (no "repair" field) are counted from what they hold.
"""
import json
import sys
from collections import Counter
from pathlib import Path

DEFAULT = Path(__file__).resolve().parents[1] / "logs" / "v2_plans.jsonl"


def outcome(row: dict) -> str:
    if row["plan"].get("source") == "model":
        return "model, after repair" if row.get("repair") else "model, first plan"
    if row.get("model_failure") == "off" or row.get("provider") in ("", "templates", "none"):
        return "rules, planner off"
    return "rules, model plan blocked" if row.get("rejected_because") or (row.get("repair") or {}).get("problem") \
        else "rules, model call or reply failed"


def main(path: Path) -> None:
    if not path.exists():
        sys.exit(f"No plan log at {path}. Set V2_PLAN_LOG and run some turns first.")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        sys.exit(f"{path} is empty.")
    outcomes = Counter(outcome(r) for r in rows)
    blocked = Counter(r["rejected_because"] for r in rows if r.get("rejected_because"))
    still_blocked = Counter(r["repair"]["problem"] for r in rows if (r.get("repair") or {}).get("problem"))
    failures = Counter(f for r in rows for f in (r.get("model_failure"), (r.get("repair") or {}).get("failure"))
                       if f and f != "off")
    warnings = Counter(w for r in rows for w in r.get("warnings") or [])
    moves = Counter((r["plan"].get("source"), r["plan"]["move"]) for r in rows)

    n = len(rows)
    print(f"{n} plans in {path}\n")
    print("Who decided")
    for name, count in outcomes.most_common():
        print(f"  {count:5d}  {count / n:6.1%}  {name}")
    rules = sum(c for k, c in outcomes.items() if k.startswith("rules"))
    print(f"  rules decided {rules} of {n} ({rules / n:.1%})")
    for title, counter in (("First plan blocked because", blocked), ("Repair still blocked because", still_blocked),
                           ("Model call or reply failed", failures), ("Warnings fixed in code", warnings)):
        if counter:
            print(f"\n{title}")
            for name, count in counter.most_common():
                print(f"  {count:5d}  {name}")
    print("\nFinal move by source")
    for (source, move), count in moves.most_common():
        print(f"  {count:5d}  {source:6s} {move}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT)
