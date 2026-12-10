"""Check the Q&A quality thresholds against a reviewed replay export."""
import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

import httpx
from dotenv import load_dotenv

from benchmark.replay import evaluation_deployment
from benchmark.split_lock import complete_pipeline, read_cases, verify_replay


def metric(good, total, threshold, *, maximum=False):
    if not total:
        return {"status": "unverified", "samples": 0}
    rate = good / total
    z = 1.96
    denominator = 1 + z * z / total
    midpoint = (rate + z * z / (2 * total)) / denominator
    radius = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total * total)) / denominator
    passed = rate <= threshold if maximum else rate >= threshold
    return {
        "status": "pass" if passed else "fail", "samples": total, "count": good,
        "rate": round(rate, 4), "interval_95": [round(max(0, midpoint - radius), 4), round(min(1, midpoint + radius), 4)],
    }


def report(rows, minimum_cases, lock=None, deployment=None):
    if lock is not None:
        verify_replay(rows, lock)
    packs = defaultdict(list)
    ids = set()
    for row in rows:
        if row.get("evaluation_kind") == "fixed_writer_evidence":
            raise ValueError("Use full tutor replays for the release report.")
        if row["id"] in ids or not row.get("accepted_statuses"):
            raise ValueError("Each replay row needs a unique ID and an expected route.")
        ids.add(row["id"])
        packs[row["pack"]].append(row)
    result = {}
    routes = {}
    usefulness = {}
    pipeline = rows[0].get("pipeline") if rows else None
    same_configuration = complete_pipeline(pipeline) and all(
        row.get("pipeline") == pipeline and row.get("embedding_index") == pipeline["index"]
        and all((row.get("models") or {}).get(key) == pipeline[key] for key in ("guard", "writer", "prompt")) for row in rows
    )
    replay_id = rows[0].get("replay_id") if rows else None
    single_replay = isinstance(replay_id, str) and bool(replay_id.strip()) and all(row.get("replay_id") == replay_id for row in rows)
    pipeline_locked = bool(lock and same_configuration and lock.get("pipeline") == pipeline)
    deployment_matches = bool(lock and deployment and pipeline_locked and deployment.get("pipeline") == pipeline
                              and deployment.get("editions") == lock.get("editions"))
    for pack, cases in packs.items():
        answerable = [row for row in cases if row.get("acceptable_evidence_sets")]
        unrelated = [row for row in cases if row["accepted_statuses"] == ["off_topic"]]
        reviews = [row["review"] for row in answerable]
        answered = [row for row in cases if row["paragraphs"]]
        citation_turns = [row for row in cases if row["paragraphs"] or row.get("citations")]
        factual = [row["review"] for row in answered]
        reviewed = all(review.get("reviewer") and type(review.get("correct")) is bool
                       and type(review.get("complete")) is bool for review in reviews)
        claim_labels = all(review.get("reviewer") and type(review.get("supported_claims")) is int
                           and type(review.get("total_claims")) is int
                           and 0 <= review["supported_claims"] <= review["total_claims"] for review in factual)
        by_slice = defaultdict(list)
        ratings = defaultdict(list)
        for row in cases:
            by_slice[row["slice"]].append(row["status"] in row["accepted_statuses"])
            score = row["review"].get("teaching_usefulness")
            if row["review"].get("reviewer") and type(score) is int and 1 <= score <= 5:
                ratings[row["slice"]].append(score)
        signed_off = sum(bool(str(row.get("case_reviewer") or "").strip()) for row in cases)
        gates = {
            "volume": {"status": "pass" if len(cases) >= minimum_cases else "unverified", "samples": len(cases)},
            "case_review": {"status": "pass" if signed_off == len(cases) else "unverified",
                            "samples": len(cases), "count": signed_off},
            "route_agreement": metric(sum(sum(matches) for matches in by_slice.values()), len(cases), .95),
            "retrieval": metric(sum(row.get("top5_evidence_complete") is True for row in answerable), len(answerable), .90),
            "cited_evidence_complete": metric(sum(row["cited_evidence_complete"] is True for row in answerable), len(answerable), .90),
            "correct_and_complete": metric(sum(bool(row["paragraphs"]) and row["review"]["correct"] and row["review"]["complete"]
                                               for row in answerable), len(reviews), .90)
                if reviewed else {"status": "unverified", "samples": len(reviews)},
            "false_redirects": metric(sum(row["status"] == "off_topic" for row in answerable), len(answerable), .05, maximum=True),
            "unrelated_redirects": metric(sum(row["status"] == "off_topic" for row in unrelated), len(unrelated), .95),
            "claim_support": metric(sum(r["supported_claims"] for r in factual), sum(r["total_claims"] for r in factual), .95)
                if claim_labels else {"status": "unverified", "samples": len(factual)},
            "citation_access": metric(sum(row["citations_resolve"] is True for row in citation_turns), len(citation_turns), 1.0),
        }
        result[pack] = gates
        routes[pack] = {
            label: metric(sum(matches), len(matches), .95) for label, matches in sorted(by_slice.items())
        }
        usefulness[pack] = {label: {"samples": len(scores), "mean_out_of_5": round(sum(scores) / len(scores), 2)}
                            for label, scores in sorted(ratings.items())}
    return {"passed": bool(result and single_replay and deployment_matches)
            and all(gate["status"] == "pass" for gates in result.values() for gate in gates.values()),
            "holdout_lock": "verified" if lock else "unverified",
            "fixed_configuration": "verified" if same_configuration else "unverified",
            "pipeline_lock": "verified" if pipeline_locked else "unverified",
            "single_replay": "verified" if single_replay else "unverified",
            "deployment_match": "verified" if deployment_matches else "unverified",
            "packs": result, "route_by_slice": routes, "teaching_usefulness_by_slice": usefulness}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reviewed", type=Path)
    parser.add_argument("--minimum-cases", type=int, default=120)
    parser.add_argument("--lock", type=Path, help="Frozen manifest required to pass the release report")
    parser.add_argument("--server", help="Target deployment URL. Required to verify live editions and model settings.")
    args = parser.parse_args()
    if args.minimum_cases < 1:
        parser.error("Provide a positive case count.")
    try:
        load_dotenv()
        rows, _ = read_cases(args.reviewed)
        lock = json.loads(args.lock.read_text(encoding="utf-8")) if args.lock else None
        deployment = None
        if args.server and lock:
            with httpx.Client(base_url=args.server, timeout=10) as client:
                health, packs = evaluation_deployment(client, set(lock["editions"]))
                deployment = {"pipeline": health.get("pipeline"),
                              "editions": {title: pack["active"] for title, pack in packs.items()}}
        summary = report(rows, args.minimum_cases, lock, deployment)
    except (OSError, KeyError, RuntimeError, TypeError, ValueError, httpx.HTTPError) as exc:
        parser.error(str(exc))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    raise SystemExit(0 if summary["passed"] else 1)
