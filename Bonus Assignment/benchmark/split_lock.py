"""Freeze instructor-reviewed holdout cases after checking development-set overlap."""
import argparse
import json
import unicodedata
from collections import Counter
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import httpx


PIPELINE_FIELDS = ("guard", "writer", "prompt", "index", "guard_policy", "writer_reasoning_effort")


def complete_pipeline(value):
    return isinstance(value, dict) and all(isinstance(value.get(key), str) and value[key].strip() for key in PIPELINE_FIELDS)


def read_cases(path):
    raw = path.read_bytes()
    rows = [json.loads(line) for line in raw.decode("utf-8-sig").splitlines() if line.strip()]
    return rows, sha256(raw).hexdigest()


def case_digest(case):
    values = {field: case.get(field) for field in (
        "id", "pack", "version", "slice", "question", "accepted_statuses", "source_groups", "case_reviewer", "item", "topic",
    )}
    values.update(mode=case.get("mode", "ask"), conversation=case.get("conversation", case["id"]),
                  acceptable_evidence_sets=case.get("acceptable_evidence_sets", []), review_notes=case.get("review_notes", ""))
    return sha256(json.dumps(values, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def split_keys(rows, *, holdout):
    if not rows:
        raise ValueError("Both the development and holdout split need cases.")
    keys = {name: set() for name in ("case IDs", "source groups", "conversations", "questions", "practice items")}
    counts = Counter()
    editions = {}
    for row in rows:
        case = row["id"]
        pack = row["pack"]
        question = " ".join(unicodedata.normalize("NFKC", row["question"]).casefold().split())
        if not case.strip() or not pack.strip() or not question or case in keys["case IDs"]:
            raise ValueError("Each split needs distinct case IDs, pack names and nonempty questions.")
        source_groups = row.get("source_groups")
        if (not isinstance(source_groups, list) or any(not isinstance(group, str) or not group.strip() for group in source_groups)
                or (row.get("acceptable_evidence_sets") and not source_groups)):
            raise ValueError(f"Case {case} needs explicit source_groups. Use an empty list for source-free questions.")
        keys["case IDs"].add(case)
        keys["source groups"].update(" ".join(group.casefold().split()) for group in source_groups)
        keys["conversations"].add((pack, row.get("conversation", case)))
        keys["questions"].add(question)
        if row.get("item"):
            keys["practice items"].add(row["item"])
        if holdout:
            if not str(row.get("case_reviewer") or "").strip() or not row.get("accepted_statuses"):
                raise ValueError(f"Holdout case {case} needs instructor sign-off and an expected route.")
            if any(status in ("answered", "partial") for status in row["accepted_statuses"]) and not row.get("acceptable_evidence_sets"):
                raise ValueError(f"Answerable holdout case {case} needs an acceptable evidence set.")
            if not row.get("version"):
                raise ValueError(f"Holdout case {case} needs a published edition UUID.")
            edition = str(UUID(row["version"]))
            if row["version"] != edition or editions.setdefault(pack, edition) != edition:
                raise ValueError(f"Holdout pack {pack} needs one canonical edition UUID.")
        counts[pack] += 1
    return keys, counts, editions


def freeze(development_path, holdout_path, *, pipeline=None):
    development, dev_digest = read_cases(development_path)
    holdout, held_digest = read_cases(holdout_path)
    training, development_counts, _ = split_keys(development, holdout=False)
    locked, held_counts, editions = split_keys(holdout, holdout=True)
    overlaps = [f"{len(training[name] & keys)} {name}" for name, keys in locked.items() if training[name] & keys]
    if overlaps:
        raise ValueError("Holdout overlaps development: " + ", ".join(overlaps))
    lock = {"version": 1, "development_sha256": dev_digest, "holdout_sha256": held_digest,
            "development_cases": dict(development_counts), "holdout_cases": dict(held_counts), "editions": editions,
            "cases": [{"id": row["id"], "sha256": case_digest(row)} for row in holdout]}
    if pipeline is not None:
        if not complete_pipeline(pipeline):
            raise ValueError("The evaluation API did not provide a complete model pipeline.")
        lock["pipeline"] = pipeline
    return lock


def verify_replay(rows, lock):
    if lock.get("version") != 1:
        raise ValueError("Unsupported holdout lock version.")
    actual = [{"id": row["id"], "sha256": case_digest(row)} for row in rows]
    editions = lock.get("editions", {})
    if (actual != lock.get("cases") or set(editions) != {row["pack"] for row in rows}
            or any(row.get("holdout_sha256") != lock["holdout_sha256"] or row.get("version") != editions[row["pack"]]
                   for row in rows)):
        raise ValueError("The replay cases, order, labels or editions do not match the locked holdout.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("development", type=Path)
    parser.add_argument("holdout", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--server", help="Base URL of the selected deployment. Required to lock its model pipeline.")
    args = parser.parse_args()
    try:
        pipeline = None
        if args.server:
            health = httpx.get(args.server.rstrip("/") + "/v1/health", timeout=10).raise_for_status().json()
            if not health.get("gemini_configured") or not complete_pipeline(health.get("pipeline")):
                raise ValueError("Choose an evaluation API with Gemini and pipeline reporting enabled.")
            pipeline = health["pipeline"]
        lock = freeze(args.development, args.holdout, pipeline=pipeline)
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(lock, output, ensure_ascii=False, indent=2)
        print(f"Locked {sum(lock['holdout_cases'].values())} instructor-reviewed cases.")
    except (OSError, TypeError, KeyError, ValueError, httpx.HTTPError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
