"""Run the production answer writers on instructor-selected, identical evidence."""
import argparse
import json
import os
from datetime import date
from pathlib import Path
from time import perf_counter
from uuid import UUID

from google.genai.errors import APIError
from huggingface_hub.errors import HfHubHTTPError
from httpx import TransportError
from httpx2 import TransportError as AlternateTransportError

from benchmark.blind_review import read_rows
from tutor.answers import GUARD, PROMPT_VERSION, checked_draft, citation, evidence_packet
from tutor.gemini_usage import DailyLimitReached
from tutor.storage import pool, start, transaction


def prepare_case(db, case, as_of):
    if not str(case.get("case_reviewer") or "").strip():
        raise ValueError(f"Case {case['id']} needs instructor sign-off.")
    version = UUID(case["version"])
    keys = [UUID(key) for key in case["fixed_passage_ids"]]
    if not 1 <= len(keys) <= 12 or len(set(keys)) != len(keys):
        raise ValueError(f"Case {case['id']} needs one to twelve distinct passage IDs.")
    edition = db.execute("""
        SELECT v.edition,v.outline FROM versions v JOIN packs k ON k.id=v.pack
        JOIN imports i ON i.version=v.id WHERE v.id=%s AND k.title=%s AND i.status='published'
    """, (version, case["pack"])).fetchone()
    if not edition:
        raise ValueError(f"Case {case['id']} needs a matching published edition.")
    passages = db.execute("""
        SELECT p.id,p.body,p.locator,p.topics,s.title,s.scope,s.effective,s.expires
        FROM passages p JOIN available_sources s ON s.id=p.source
        WHERE s.version=%s AND p.id=ANY(%s::uuid[]) AND (s.effective IS NULL OR s.effective<=%s)
            AND (s.expires IS NULL OR s.expires>=%s)
    """, (version, keys, as_of, as_of)).fetchall()
    by_id = {row["id"]: row for row in passages}
    if any(key not in by_id for key in keys):
        raise ValueError(f"Case {case['id']} includes an unavailable passage for this edition and date.")
    mode = case.get("mode", "ask")
    if mode not in {"ask", "practice", "review"} or (mode == "practice" and not case.get("item")):
        raise ValueError(f"Case {case['id']} needs a valid mode and a reviewed practice item where required.")
    practice = None
    if case.get("item"):
        practice = db.execute("SELECT prompt FROM items WHERE id=%s AND version=%s", (UUID(case["item"]), version)).fetchone()
        if practice is None:
            raise ValueError(f"Case {case['id']} references an item outside its edition.")
    topic = next((row["title"] for row in edition["outline"] if row["id"] == case.get("topic")), None)
    if case.get("topic") and topic is None:
        raise ValueError(f"Case {case['id']} references a topic outside its edition.")
    history = case.get("history") or []
    if not isinstance(history, list) or any(not isinstance(turn, dict) or not isinstance(turn.get("question"), str)
                                           or not isinstance(turn.get("response"), str) for turn in history):
        raise ValueError(f"Case {case['id']} needs a question and response for each prior turn.")
    evidence = [by_id[key] for key in keys]
    inputs = {"question": case["question"], "history": history[-3:], "mode": mode,
              "practice_item": practice["prompt"] if practice else None, "selected_topic": topic,
              "outline": edition["outline"], "evidence": evidence_packet(evidence), "today": as_of.isoformat(),
              "evidence_as_of": as_of.isoformat(), "coverage": "sufficient"}
    return {**case, "edition": edition["edition"], "mode": mode, "history": history[-3:],
            "evaluation_date": as_of.isoformat()}, inputs, evidence


def generate_row(case, inputs, evidence, writer):
    started = perf_counter()
    draft = checked_draft(inputs, writer, lambda _stage, call, *args: call(*args))
    paragraphs = [paragraph.model_dump() for paragraph in draft.paragraphs] if draft else []
    ids = list(dict.fromkeys(key for paragraph in paragraphs for key in paragraph["passage_ids"]))
    sources = {str(row["id"]): row for row in evidence}
    return {**case, "evaluation_kind": "fixed_writer_evidence", "accepted_statuses": ["answered"],
            "acceptable_evidence_sets": [[[row["title"], row["locator"]] for row in evidence]],
            "status": "answered" if draft else "unverified", "seconds": round(perf_counter() - started, 3),
            "top5_evidence_complete": None, "cited_evidence_complete": set(ids) == set(sources),
            "citations_resolve": bool(ids), "answer": "" if draft else "The verifier did not accept an explanation.",
            "paragraphs": paragraphs, "citations": [citation(sources[key]) for key in ids],
            "cited_passages": {key: {"body": sources[key]["body"]} for key in ids},
            "models": {"writer": writer, "guard": GUARD, "prompt": PROMPT_VERSION}, "review": {}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--writer", action="append", required=True, help="Specify each writer model once")
    parser.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()
    if not os.getenv("GEMINI_API_KEY"):
        parser.error("Set GEMINI_API_KEY before running the fixed-evidence writers.")
    if len(set(args.writer)) != len(args.writer):
        parser.error("Choose distinct writer models.")
    try:
        cases, _digest = read_rows(args.cases)
        start()
        try:
            with transaction() as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                packets = [prepare_case(db, case, args.as_of) for case in cases]
            args.output.mkdir(parents=True, exist_ok=False)
            for index, writer in enumerate(args.writer, 1):
                target = args.output / f"writer-{index}.jsonl"
                with target.open("x", encoding="utf-8") as output:
                    for packet in packets:
                        output.write(json.dumps(generate_row(*packet, writer), ensure_ascii=False) + "\n")
                print(target)
        finally:
            pool.close()
    except (APIError, HfHubHTTPError, TransportError, AlternateTransportError, TimeoutError, DailyLimitReached) as exc:
        parser.error(f"The writer comparison stopped after a provider error ({type(exc).__name__}).")
    except (OSError, KeyError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
