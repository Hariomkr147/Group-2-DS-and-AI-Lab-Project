"""Measure the app's PostgreSQL retrieval path against the draft course questions."""
import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter

from tutor.retrieval import INDEX_KEY, index_for, search
from tutor.storage import pool, start, transaction


def measure(cases, concurrency=1):
    with transaction() as db:
        versions = {
            row["title"]: row for row in db.execute("""
                SELECT p.title,v.id,v.index_key FROM packs p JOIN versions v ON v.id=p.active
                WHERE p.public
            """).fetchall()
        }
    answerable = [case for case in cases if case.get("acceptable_evidence_sets")]
    if not answerable:
        raise ValueError("Provide at least one retrieval case with labelled evidence.")
    modes = {name: index_for(version) for name, version in versions.items()}
    for pack in {case["pack"] for case in answerable}:
        if modes.get(pack) is None:
            raise RuntimeError(f"Prepare {INDEX_KEY} for {pack} before measuring.")

    def query(case):
        gold = case["acceptable_evidence_sets"]
        version = versions[case["pack"]]
        mode = modes[case["pack"]]
        start_at = perf_counter()
        results = search(version["id"], case["question"], limit=5, alternate=mode == "alternate")
        milliseconds = (perf_counter() - start_at) * 1000
        found = {(row["title"], row["locator"]) for row in results[:5]}
        return {
            "id": case["id"], "slice": case["slice"], "ms": round(milliseconds, 1),
            "complete_at_5": any({tuple(span) for span in option} <= found for option in gold),
            "dense_available": any(row.get("dense_hit") for row in results[:5]),
        }

    cold_ms = query(answerable[0])["ms"]
    started = perf_counter()
    if concurrency == 1:
        measurements = [query(case) for case in answerable]
    else:
        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            measurements = list(executor.map(query, answerable))
    elapsed = perf_counter() - started
    return {"index": INDEX_KEY, "modes": modes, "cases": measurements, "concurrency": concurrency,
            "cold_first_ms": cold_ms, "queries_per_second": round(len(measurements) / elapsed, 2)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--concurrency", type=int, choices=range(1, 11), default=1, metavar="1..10")
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.cases.read_text(encoding="utf-8").splitlines() if line.strip()]
    start()
    try:
        result = measure(rows, args.concurrency)
    finally:
        pool.close()
    timings = sorted(row["ms"] for row in result["cases"])
    complete_count = sum(row["complete_at_5"] for row in result["cases"])
    result["complete_count"] = complete_count
    result["dense_available_count"] = sum(row["dense_available"] for row in result["cases"])
    if timings:
        result["warm_p95_ms"] = timings[math.ceil(len(timings) * 0.95) - 1]
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{INDEX_KEY}: {complete_count}/{len(result['cases'])} full evidence sets, "
          f"dense hits in {result['dense_available_count']}/{len(result['cases'])}, "
          f"warm p95 {result['warm_p95_ms']} ms with {args.concurrency} concurrent queries")


if __name__ == "__main__":
    main()
