"""Replay held-out student questions through a configured Study Desk API."""
import argparse
import json
import os
import time
from pathlib import Path
from uuid import uuid4

import httpx
from dotenv import load_dotenv

from benchmark.split_lock import complete_pipeline, read_cases, verify_replay


def evaluation_deployment(client, requested_packs):
    health = client.get("/v1/health").raise_for_status().json()
    if not health["gemini_configured"]:
        raise RuntimeError("Configure Gemini in the evaluation API before replay.")
    token = os.getenv("TUTOR_EVAL_TOKEN")
    if not token:
        token = client.post("/v1/learners").raise_for_status().json()["token"]
    client.headers["Authorization"] = f"Bearer {token}"
    packs = {}
    for pack in client.get("/v1/packs").raise_for_status().json():
        if not pack["active"] or pack["title"] not in requested_packs:
            continue
        if pack["title"] in packs:
            raise ValueError(f"Multiple active packs are named {pack['title']!r}.")
        packs[pack["title"]] = pack
    if missing := requested_packs - packs.keys():
        raise ValueError(f"No accessible published pack for {', '.join(sorted(missing))}.")
    return health, packs


def run(base_url, cases, output, lock=None):
    if not cases:
        raise ValueError("Add instructor-reviewed evaluation questions.")
    ids = {case["id"] for case in cases}
    if len(ids) != len(cases):
        raise ValueError("Evaluation IDs must be unique.")
    for case in cases:
        if not case.get("accepted_statuses") or any(not spans for spans in case.get("acceptable_evidence_sets", [])):
            raise ValueError(f"Case {case['id']} needs labelled routes and nonempty evidence alternatives.")

    with httpx.Client(base_url=base_url, timeout=120) as client:
        requested_packs = {case["pack"] for case in cases}
        health, packs = evaluation_deployment(client, requested_packs)
        pipeline = health.get("pipeline")
        if lock and lock.get("pipeline") is not None and (not complete_pipeline(pipeline) or pipeline != lock["pipeline"]):
            raise ValueError("The evaluation deployment does not match the locked model pipeline.")
        for case in cases:
            if case.get("version") and case["version"] != packs[case["pack"]]["active"]:
                raise ValueError(f"Active edition changed for {case['pack']}. Restore the pinned evaluation edition before running.")
        output.parent.mkdir(parents=True, exist_ok=True)
        sessions = {}
        timings = []
        stage_timings = {}
        tokens = {}
        passages = {}
        matched = 0
        replay_id = str(uuid4())

        def resolve(passage_id):
            if passage_id not in passages:
                response = client.get(f"/v1/citations/{passage_id}")
                if response.status_code in {403, 404}:
                    passages[passage_id] = None
                else:
                    passages[passage_id] = response.raise_for_status().json()
            return passages[passage_id]

        def location(passage):
            return (passage["title"], passage["locator"]) if passage else None

        with output.open("x", encoding="utf-8") as handle:
            for case in cases:
                pack = packs[case["pack"]]
                conversation = (pack["id"], case.get("conversation", case["id"]))
                if conversation not in sessions:
                    created = client.post("/v1/sessions", json={"pack": pack["id"]}).raise_for_status().json()
                    if created["version"] != pack["active"]:
                        raise RuntimeError(f"{pack['title']} changed editions during replay. Freeze publication and start a new run.")
                    sessions[conversation] = created["id"]
                start = time.monotonic()
                response = client.post(f"/v1/sessions/{sessions[conversation]}/messages", json={
                    "request": str(uuid4()), "text": case["question"], "mode": case.get("mode", "ask"),
                    "topic": case.get("topic"), "item": case.get("item"),
                }).raise_for_status().json()
                latency = time.monotonic() - start
                timings.append(latency)
                trace = response.get("trace", {})
                if pipeline and (trace.get("pipeline") != pipeline or trace.get("edition") != pack["active"]):
                    raise RuntimeError("The answer used a different model pipeline or edition. Start a new replay on the locked deployment.")
                stages = trace.get("stages", [])
                for stage in stages:
                    stage_timings.setdefault(stage["stage"], []).append(stage["ms"] / 1000)
                    for field in ("input_tokens", "output_tokens", "thinking_tokens"):
                        tokens[field] = tokens.get(field, 0) + (stage.get(field) or 0)
                expected = case.get("accepted_statuses", [])
                matched += int(response["status"] in expected)
                cited = {source["id"]: resolve(source["id"]) for source in response["citations"]}
                references = {location(passage) for passage in cited.values()}
                explanation_refs = {location(cited.get(passage)) for paragraph in response["paragraphs"]
                                    for passage in paragraph["passage_ids"]}
                initial = next((step for step in stages if step["stage"] == "retrieve"), {})
                top_passages = {location(resolve(passage)) for passage in initial.get("passage_ids", [])[:5]}
                scope_stage = next((step for step in reversed(stages) if "matched_passage_ids" in step), {})
                reviewed_sets = case.get("acceptable_evidence_sets", [])
                evidence_sets = [{tuple(pair) for pair in acceptable} for acceptable in reviewed_sets]
                result = {
                    "id": case["id"], "pack": case["pack"], "edition": pack["edition"], "version": pack["active"], "slice": case["slice"],
                    "conversation": case.get("conversation", case["id"]), "mode": case.get("mode", "ask"),
                    "case_reviewer": case.get("case_reviewer"), "review_notes": case.get("review_notes", ""),
                    "source_groups": case.get("source_groups"), "topic": case.get("topic"), "item": case.get("item"),
                    "holdout_sha256": lock["holdout_sha256"] if lock else None,
                    "replay_id": replay_id, "pipeline": trace.get("pipeline"),
                    "acceptable_evidence_sets": reviewed_sets,
                    "seconds": round(latency, 3), "status": response["status"],
                    "accepted_statuses": expected,
                    "route_accepted": response["status"] in expected if expected else None,
                    "top5_evidence_complete": any(option <= top_passages for option in evidence_sets) if evidence_sets else None,
                    "cited_evidence_complete": any(option <= explanation_refs for option in evidence_sets) if evidence_sets else None,
                    "citations_resolve": bool(references) and None not in references, "question": case["question"],
                    "answer": response["text"], "paragraphs": response["paragraphs"], "citations": response["citations"],
                    "cited_passages": cited, "models": response.get("models", {}),
                    "embedding_index": trace.get("index"),
                    "provider_models": [{"stage": step["stage"], "version": step["model_version"]}
                                        for step in stages if step.get("model_version")],
                    "guard_evidence": [location(resolve(passage)) for passage in scope_stage.get("matched_passage_ids", [])],
                    "reply_language": next((step["reply_language"] for step in stages if step.get("reply_language")), None),
                    "pipeline_stages": [step["stage"] for step in stages],
                    "combined_guard": [{name: step.get(name) for name in ("guard_strategy", "guard_route", "outside_scope_count")}
                                       for step in stages if step.get("guard_strategy")],
                    "stage_errors": [{"stage": step["stage"], "error": step["error"], "http_status": step.get("http_status")}
                                     for step in stages if step.get("error")],
                    "review": {"reviewer": None, "correct": None, "complete": None, "supported_claims": None,
                               "total_claims": None, "teaching_usefulness": None},
                }
                handle.write(json.dumps(result, ensure_ascii=False) + "\n")
                handle.flush()
    print(f"Recorded {len(cases)} evaluator rows. {matched} matched the labelled route.")
    for stage, values in {"end_to_end": timings, **stage_timings}.items():
        ordered = sorted(values)
        median = ordered[(len(ordered) - 1) // 2]
        p95 = ordered[(95 * len(ordered) + 99) // 100 - 1]
        print(f"{stage}: n={len(values)} p50={median:.2f}s p95={p95:.2f}s")
    if tokens:
        print("Provider tokens " + json.dumps(tokens, separators=(",", ":")))


if __name__ == "__main__":
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", type=Path, help="JSONL containing reviewed questions")
    parser.add_argument("output", type=Path, help="New operator-only replay JSONL file")
    parser.add_argument("--server", default=f"http://127.0.0.1:{os.getenv('TUTOR_API_PORT', '8041')}")
    parser.add_argument("--lock", type=Path, help="Frozen manifest for the instructor-reviewed holdout")
    args = parser.parse_args()
    try:
        rows, digest = read_cases(args.cases)
        lock = json.loads(args.lock.read_text(encoding="utf-8")) if args.lock else None
        if lock is not None:
            if lock.get("holdout_sha256") != digest:
                raise ValueError("The case file changed after holdout sign-off.")
            verify_replay([{**row, "holdout_sha256": digest} for row in rows], lock)
        run(args.server, rows, args.output, lock)
    except (OSError, KeyError, RuntimeError, TypeError, ValueError, httpx.HTTPError) as exc:
        parser.error(str(exc))
