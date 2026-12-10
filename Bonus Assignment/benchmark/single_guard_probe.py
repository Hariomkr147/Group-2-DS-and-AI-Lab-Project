"""Measure one Gemini classification and verification call on public development cases."""
import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path
from threading import Barrier
from time import perf_counter
from benchmark.serve_load import timing
from tutor.answers import (
    GUARD, PROMPT_VERSION, WRITER, Draft, Paragraph, Verdict, checked_draft, combined_verdict, evidence_packet, usage_context,
)
from tutor.retrieval import INDEX_KEY, index_for, search
from tutor.storage import pool, transaction


def sample(case, version, gate):
    stages = []
    gate.wait(timeout=15)
    started = perf_counter()

    def timed(stage, call, *args, **kwargs):
        entry = {"stage": stage}
        token = usage_context.set(entry)
        begin = perf_counter()
        try:
            return call(*args, **kwargs)
        except Exception as exc:
            entry["error"] = type(exc).__name__
            if hasattr(exc, "quota_dimensions"):
                entry["quota_dimensions"] = exc.quota_dimensions
            raise
        finally:
            entry["ms"] = round((perf_counter() - begin) * 1000)
            stages.append(entry)
            usage_context.reset(token)

    verdict = None
    guard_attempts = 0

    def step(stage, call, *args):
        if stage == "generate" and (fixture := case.get("probe_draft")):
            title, locator = fixture["cite"]
            source = next(row for row in evidence[:5] if (row["title"], row["locator"]) == (title, locator))
            return Draft(paragraphs=[Paragraph(text=fixture["text"], passage_ids=[source["id"]])])
        return timed(stage, call, *args)

    def verify(instructions, verifier_inputs):
        nonlocal verdict, guard_attempts
        guard_attempts += 1
        verdict = timed("combined_guard", combined_verdict, instructions, verifier_inputs, evidence, version["title"])
        if verdict.outside_scope or verdict.route not in ("answer", "mixed"):
            return None
        return Verdict(supported=True, reason=verdict.reason)

    status = "fallback"
    cited_locations = set()
    day = date.today()
    error = None
    try:
        index = index_for(version)
        rows = timed("retrieve", search, version["id"], case["question"], use_dense=bool(index),
                     alternate=index == "alternate", as_of=day)
        evidence = evidence_packet([row for row in rows if row["scope"] == "reading"])
        if evidence:
            # The draft uses the top five readings and the judge sees the rest as additional scope context.
            inputs = {"question": case["question"], "history": [], "mode": "ask", "practice_item": None,
                      "selected_topic": None, "outline": version["outline"], "today": day.isoformat(),
                      "evidence_as_of": day.isoformat(), "coverage": "sufficient", "evidence": evidence[:5]}
            draft = checked_draft(inputs, WRITER, step, verifier=verify)
            if draft:
                status = "answered"
                used = {key for paragraph in draft.paragraphs for key in paragraph.passage_ids}
                cited_locations = {(row["title"], row["locator"]) for row in evidence if row["id"] in used}
            elif verdict and verdict.route == "off_topic":
                status = "off_topic"
    except Exception as exc:
        error = type(exc).__name__

    expected = case.get("acceptable_evidence_sets", [])
    return {"case": case["id"], "status": status, "expected": case["accepted_statuses"],
            "route": verdict.route if verdict else None, "checked": status == "answered",
            "outside_scope_count": len(verdict.outside_scope) if verdict else None,
            "citations": sorted(cited_locations),
            "expected_citations_complete": any(set(map(tuple, alternative)) <= cited_locations for alternative in expected)
            if expected else None, "guard_attempts": guard_attempts, "draft_fixture": bool(case.get("probe_draft")),
            "error": error, "stages": stages,
            "latency_ms": round((perf_counter() - started) * 1000)}


def run(cases, concurrency):
    pool.open(wait=True)
    try:
        with transaction() as db:
            versions = db.execute("""
                SELECT p.title,v.* FROM packs p JOIN versions v ON v.id=p.active WHERE p.public
            """).fetchall()
        requested = {case["pack"] for case in cases}
        editions = {}
        for version in versions:
            title = version["title"]
            if title in requested:
                if title in editions:
                    raise ValueError(f"Multiple public editions with the pack title {title!r}.")
                editions[title] = version
        missing = requested - editions.keys()
        if missing:
            raise ValueError(f"Case pack must be published and public: {', '.join(sorted(missing))}.")
        for case in cases:
            if case.get("version") and case["version"] != str(editions[case["pack"]]["id"]):
                raise ValueError(f"Active edition changed for case {case['id']}.")
        results = []
        for offset in range(0, len(cases), concurrency):
            wave = cases[offset:offset + concurrency]
            gate = Barrier(len(wave))
            with ThreadPoolExecutor(max_workers=len(wave)) as executor:
                futures = [executor.submit(sample, case, editions[case["pack"]], gate) for case in wave]
                results.extend(future.result() for future in futures)
    finally:
        pool.close()
    return {"recorded_at": datetime.now(timezone.utc).isoformat(), "probe_version": 4,
            "index": INDEX_KEY, "writer": WRITER, "guard": GUARD,
            "writer_prompt": PROMPT_VERSION, "concurrency": concurrency,
            "editions": {title: str(version["id"]) for title, version in editions.items()},
            "summary": {"latency": timing(row["latency_ms"] for row in results),
                        "checked_answers": sum(row["checked"] for row in results),
                        "route_matches": sum(row["status"] in row["expected"] for row in results),
                        "complete_citations": sum(row["expected_citations_complete"] is True for row in results),
                        "guard_attempts": sum(row["guard_attempts"] for row in results),
                        "fallbacks": sum(row["status"] == "fallback" for row in results),
                        "provider_or_local_errors": sum(bool(row["error"]) for row in results)},
            "cases": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--concurrency", type=int, choices=range(1, 11), default=10)
    parser.add_argument("--case", action="append", default=[], help="Include this case ID. Repeat to select multiple cases.")
    args = parser.parse_args()
    if not os.getenv("GEMINI_API_KEY") or not WRITER.startswith("hf:"):
        parser.error("Configure the Gemini key and a hosted Hugging Face writer.")
    if args.output.exists():
        parser.error("Choose a new output file.")
    cases = [json.loads(line) for line in args.cases.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if args.case:
        cases = [case for case in cases if case["id"] in args.case]
        if {case["id"] for case in cases} != set(args.case):
            parser.error("Every selected ID must exist in the case file.")
    if not cases or not all(case.get("accepted_statuses") and case.get("mode", "ask") == "ask"
                            and not case.get("conversation") and not case.get("topic") for case in cases):
        parser.error("Use standalone Ask questions with expected routes from the development set.")
    report = run(cases, args.concurrency)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
