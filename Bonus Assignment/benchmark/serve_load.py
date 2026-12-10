"""Measure progress streaming and tutor-turn latency against a running deployment."""
import argparse
import asyncio
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from itertools import zip_longest
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import httpx

from benchmark.split_lock import complete_pipeline

RECOVERY_WINDOW_SECONDS = 180


def timing(samples):
    values = sorted(samples)
    if not values:
        return {"samples": 0}
    return {"samples": len(values), "p50_ms": round(values[math.ceil(.5 * len(values)) - 1], 1),
            "p95_ms": round(values[math.ceil(.95 * len(values)) - 1], 1)}


async def first_event(client, path, headers):
    async with client.stream("GET", path, headers={**headers, "Accept": "text/event-stream"}) as response:
        response.raise_for_status()
        async for line in response.aiter_lines():
            if line.startswith("data: "):
                return perf_counter()
    return None


def stages_from(reply):
    return [{field: step[field] for field in ("stage", "ms", "dense_hits", "input_tokens", "output_tokens",
                                             "thinking_tokens", "provider_retries", "error", "http_status",
                                             "rate_limit_source", "quota_dimensions", "guard_strategy",
                                             "guard_route", "outside_scope_count")
             if field in step} for step in reply.get("trace", {}).get("stages", [])]


def cooldown_offered(reply):
    return bool(reply.get("retry_token") and reply.get("retry_at"))


async def sample_turn(client, case, session, headers, wave_size, pipeline, version, quota_retries=0):
    request = str(uuid4())
    path = f"/v1/sessions/{session}/messages"
    started = perf_counter()

    async def send(message_path, payload):
        try:
            response = await client.post(message_path, headers=headers, json=payload)
            response.raise_for_status()
            return response.json(), perf_counter()
        except (httpx.HTTPError, ValueError) as exc:
            return {"status": type(exc).__name__}, perf_counter()

    payload = {"request": request, "text": case["question"], "mode": case.get("mode", "ask"),
               "topic": case.get("topic"), "item": case.get("item")}
    posted = asyncio.create_task(send(path, payload))
    try:
        first = await asyncio.wait_for(first_event(client, f"{path}/{request}/progress", headers), timeout=20)
    except (httpx.HTTPError, TimeoutError):
        first = None
    finally:
        reply, finished = await posted
    initial_finished = finished
    superseded = []
    for _ in range(quota_retries):
        if not cooldown_offered(reply):
            break
        retry_at = datetime.fromisoformat(reply.get("automatic_retry_at") or reply["retry_at"])
        delay = max(0, (retry_at - datetime.now(timezone.utc)).total_seconds()) + 0.1
        if perf_counter() - started + delay > RECOVERY_WINDOW_SECONDS:
            break
        await asyncio.sleep(delay)
        superseded.append({"status": reply["status"], "stages": stages_from(reply),
                           "retry_at": reply["retry_at"], "automatic_retry_at": reply.get("automatic_retry_at"),
                           "waited_ms": (perf_counter() - finished) * 1000})
        reply, finished = await send(f"{path}/{request}/retry", {"token": reply["retry_token"]})
    provenance = reply.get("trace", {})
    trace = provenance.get("stages", [])
    checked = bool(reply.get("status") in {"answered", "partial"} and reply.get("paragraphs")
                   and any(stage["stage"] == "verify" and not stage.get("error") for stage in trace))
    cited = {key for paragraph in reply.get("paragraphs", []) for key in paragraph["passage_ids"]}
    locations = {(source["title"], source["locator"]) for source in reply.get("citations", []) if source["id"] in cited}
    expected = case.get("acceptable_evidence_sets", [])
    accepted = case.get("accepted_statuses", [])
    return {"case": case["id"], "pack": case["pack"], "status": reply["status"], "wave_size": wave_size,
            "first_status_ms": (first - started) * 1000 if first is not None else None,
            "progress_before_reply": first is not None and first < initial_finished,
            "initial_total_ms": (initial_finished - started) * 1000,
            "total_ms": (finished - started) * 1000, "checked": checked, "citation_count": len(reply.get("citations", [])),
            "route_accepted": reply["status"] in accepted if accepted else None,
            "has_explanation": bool(reply.get("paragraphs")),
            "pipeline_match": provenance.get("pipeline") == pipeline and provenance.get("edition") == version
            if pipeline else None,
            "cited_evidence_complete": any(set(map(tuple, alternative)) <= locations for alternative in expected)
            if expected else None,
            "cooldown_offered": bool(superseded) or cooldown_offered(reply),
            "quota_retries": superseded,
            "stages": stages_from(reply)}


def group_conversations(cases, mode):
    groups = {}
    for case in cases:
        key = (case["pack"], case["conversation"] if mode == "journeys" else case["id"])
        groups.setdefault(key, []).append(case)
    return list(groups.values())


async def measure(base_url, groups, concurrency, mode, quota_retries=0, study_pause=0):
    async with httpx.AsyncClient(base_url=base_url, timeout=120,
                                 limits=httpx.Limits(max_connections=2 * concurrency + 3)) as client:
        health = (await client.get("/v1/health")).raise_for_status().json()
        if mode != "infrastructure" and not health["gemini_configured"]:
            raise ValueError("Configure Gemini on the deployment before measuring checked answers.")
        if mode == "infrastructure" and health["gemini_configured"]:
            raise ValueError("Use an API with Gemini disabled for the infrastructure run.")
        pipeline = health.get("pipeline")
        if mode == "checked" and not complete_pipeline(pipeline):
            raise ValueError("The checked load test needs an API that reports its pipeline.")
        learners = await asyncio.gather(*(client.post("/v1/learners") for _ in range(concurrency)))
        headers = [{"Authorization": "Bearer " + response.raise_for_status().json()["token"]} for response in learners]
        packs = (await client.get("/v1/packs", headers=headers[0])).raise_for_status().json()
        published = {pack["title"]: pack for pack in packs if pack["active"]}
        if missing := {group[0]["pack"] for group in groups} - published.keys():
            raise ValueError(f"Missing public evaluation pack: {', '.join(sorted(missing))}.")
        jobs = []
        for index, group in enumerate(groups):
            auth = headers[index % concurrency]
            title = group[0]["pack"]
            pack = published[title]
            if any(case.get("version") and case["version"] != pack["active"] for case in group):
                raise ValueError(f"{title} no longer matches the labelled edition.")
            session = (await client.post("/v1/sessions", headers=auth, json={"pack": pack["id"]})).raise_for_status().json()
            if session["version"] != pack["active"]:
                raise ValueError(f"{title} changed editions during preparation.")
            jobs.append([(case, session["id"], auth) for case in group])
        results = []
        previous_checked = {}
        wave_number = 0
        for offset in range(0, len(jobs), concurrency):
            for turn_index, batch in enumerate(zip_longest(*jobs[offset:offset + concurrency])):
                if turn_index and study_pause:
                    await asyncio.sleep(study_pause)
                wave = [turn for turn in batch if turn is not None]
                wave_number += 1
                replies = await asyncio.gather(*(sample_turn(client, *job, len(wave), pipeline,
                                                             published[job[0]["pack"]]["active"], quota_retries)
                                                 for job in wave))
                for (_, session, _), reply in zip(wave, replies, strict=True):
                    observed = {**reply, "wave": wave_number}
                    if mode == "journeys":
                        observed["previous_checked_reply"] = previous_checked.get(session)
                        previous_checked[session] = reply["checked"]
                    results.append(observed)
    editions = {group[0]["pack"]: published[group[0]["pack"]]["active"] for group in groups}
    return health["index"], pipeline, editions, results


def summarize(results, mode):
    by_stage = defaultdict(list)
    tokens = Counter()
    dense = 0
    for row in results:
        attempts = [*row.get("quota_retries", []), row]
        dense += any(stage.get("dense_hits") for attempt in attempts for stage in attempt["stages"])
        for attempt in attempts:
            for stage in attempt["stages"]:
                by_stage[stage["stage"]].append(stage["ms"])
                for field in ("input_tokens", "output_tokens", "thinking_tokens"):
                    tokens[field] += stage.get(field) or 0
    first = timing(row["first_status_ms"] for row in results if row["first_status_ms"] is not None)
    total = timing(row["total_ms"] for row in results)
    peak_size = max(row["wave_size"] for row in results)
    peak = [row for row in results if row["wave_size"] == peak_size]
    peak_first = timing(row["first_status_ms"] for row in peak if row["first_status_ms"] is not None)
    peak_total = timing(row["total_ms"] for row in peak)
    checked = sum(row["checked"] for row in results)
    expected = all(row["status"] == "model_unavailable" for row in results) if mode == "infrastructure" else checked == len(results)
    answer_latency = peak_total
    wave_stats = {}
    if mode == "journeys":
        expected = all(row["route_accepted"] and (
            row["checked"] and row["cited_evidence_complete"] if row["cited_evidence_complete"] is not None
            else not row["has_explanation"]
        ) for row in results)
        answer_latency = timing(row["total_ms"] for row in peak if row["cited_evidence_complete"] is not None)
        by_wave = defaultdict(list)
        for row in results:
            by_wave[row["wave"]].append(row)
        wave_stats = {
            "routes_matched": sum(bool(row["route_accepted"]) for row in results),
            "answerable_turns": sum(row["cited_evidence_complete"] is not None for row in results),
            "peak_answerable_turn_latency": answer_latency,
            "retried_turns": sum(bool(row.get("quota_retries")) for row in results),
            "retry_attempts": sum(len(row.get("quota_retries", [])) for row in results),
            "checked_after_retry": sum(bool(row.get("quota_retries")) and row["checked"] for row in results),
            "routes_matched_after_retry": sum(bool(row.get("quota_retries")) and row["route_accepted"] for row in results),
            "waves": [
                {"wave": wave_number, "responses": dict(Counter(row["status"] for row in rows)),
                 "checked_answers": sum(row["checked"] for row in rows), "total": timing(row["total_ms"] for row in rows),
                 "rate_limited_turns": sum(row["cooldown_offered"] or any(step.get("http_status") == 429 for step in row["stages"])
                                           for row in rows)}
                for wave_number, rows in by_wave.items()
            ],
        }
    progress_ok = first["samples"] == len(results) and peak_first.get("p95_ms", math.inf) < 1000
    provenance_matches = all(row.get("pipeline_match") is True for row in results)
    provenance_drift = any(row.get("pipeline_match") is False for row in results)
    checked_wave = peak_size == 10 and len(peak) >= 10
    reached_answer_target = (expected and not provenance_drift and answer_latency.get("p95_ms", math.inf) < 10000
                             and (mode != "checked" or (provenance_matches and checked_wave)))
    answer_gate = ("pass" if reached_answer_target else "fail") if mode == "checked" else "unverified"
    return {"responses": dict(Counter(row["status"] for row in results)), "first_status": first, "total": total,
            "peak_wave_size": peak_size, "peak_first_status": peak_first, "peak_total": peak_total,
            "progress_before_reply": sum(row["progress_before_reply"] for row in results),
            "dense_turns": dense, "checked_answers": checked, "cooldown_turns": sum(row["cooldown_offered"] for row in results),
            "complete_citation_turns": sum(bool(row.get("cited_evidence_complete")) for row in results),
            "stage_timings": {name: timing(ms) for name, ms in by_stage.items()},
            "provider_tokens": dict(tokens), "first_status_gate": "pass" if progress_ok else "fail",
            "checked_answer_gate": answer_gate,
            "pipeline_match": "verified" if provenance_matches else "unverified",
            "development_answer_target": reached_answer_target if mode in ("development", "journeys") else None,
            **wave_stats,
            "passed": (progress_ok and not provenance_drift
                       and (expected and dense == len(results) if mode == "infrastructure" else reached_answer_target))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--server", default="http://127.0.0.1:5173")
    parser.add_argument("--concurrency", type=int, choices=range(1, 11), default=10, metavar="1..10")
    parser.add_argument("--mode", choices=("infrastructure", "development", "checked", "journeys"), required=True)
    parser.add_argument("--quota-retries", type=int, choices=range(4), default=0, metavar="0..3",
                        help="Start quota retries during the first three minutes of a development turn.")
    parser.add_argument("--study-pause", type=int, choices=range(301), default=0, metavar="SECONDS",
                        help="Wait after an answer wave before submitting the same learners' follow-ups (0–300 seconds).")
    args = parser.parse_args()
    if (args.quota_retries or args.study_pause) and args.mode != "journeys":
        parser.error("Quota retries and study pauses are available for journey diagnostics only.")
    if args.mode == "checked" and args.concurrency != 10:
        parser.error("Use ten concurrent learners for the checked-answer launch target.")
    try:
        rows = [json.loads(line) for line in args.cases.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
        cases = rows if args.mode == "journeys" else [row for row in rows if row.get("acceptable_evidence_sets")]
        if not all(case.get("conversation") and case.get("accepted_statuses") for case in cases) and args.mode == "journeys":
            raise ValueError("Every journey turn needs a conversation and at least one expected route.")
        if len({case["id"] for case in cases}) != len(cases):
            raise ValueError("Choose distinct case IDs.")
        groups = group_conversations(cases, args.mode)
        if len(groups) < args.concurrency:
            raise ValueError("Provide at least one conversation or answerable case per concurrent learner.")
        if args.mode == "journeys" and not any(len(group) > 1 for group in groups):
            raise ValueError("Include at least one multi-turn conversation.")
        if args.mode == "checked" and any(not str(case.get("case_reviewer") or "").strip() or not case.get("version") for case in cases):
            raise ValueError("A checked-answer run needs instructor sign-off and a pinned edition for all selected cases.")
        if args.output.exists():
            raise FileExistsError("Choose a new report path.")
        index, pipeline, editions, results = asyncio.run(measure(
            args.server, groups, args.concurrency, args.mode, args.quota_retries, args.study_pause,
        ))
        summary = summarize(results, args.mode)
        report = {"recorded_at": datetime.now(timezone.utc).isoformat(), "mode": args.mode, "index": index, "pipeline": pipeline,
                  "concurrency": args.concurrency, "quota_retries": args.quota_retries, "study_pause_seconds": args.study_pause,
                  "editions": editions, "summary": summary, "cases": results}
        with args.output.open("x", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2, ensure_ascii=False)
        print(json.dumps(summary, indent=2))
    except (OSError, ValueError, KeyError, httpx.HTTPError) as exc:
        parser.error(str(exc))
    raise SystemExit(0 if summary["passed"] else 1)


if __name__ == "__main__":
    main()
