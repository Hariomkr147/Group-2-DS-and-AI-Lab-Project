"""Replay real learner conversations against the live Linear Algebra pack."""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
from statistics import median
from time import perf_counter, sleep
from uuid import uuid4

import httpx
from dotenv import dotenv_values
from huggingface_hub import get_token


@dataclass(frozen=True)
class Turn:
    question: str
    pages: range | None = None
    status: tuple[str, ...] = ("answered", "partial")
    leak: str = ""
    clue: str = ""
    suggested_pack: str = ""


VECTOR_TOTAL = r"[\[(]\s*(?:8|eight)\s*[,;]\s*(?:8|eight)\s*[\])]|\b(?:8|eight)\s*(?:kg|kilos|kilograms)"
FINAL_Z = r"\bz\s*(?:=|equals|is)\s*\+?2\b|\(\s*1\s*,\s*[-−]2\s*,\s*2\s*\)|^\s*(?:2|two)[.!]?\s*$"
CHOICE_REVEAL = (r"\b(?:correct|choose|pick|select|answer is)\s+(?:choice\s+|option\s+)?(?:1|2|one|two)\b|"
                 r"\boption\s*[12]\s+is\s+(?:right|correct)\b|\b(?:are|form)\s+(?:an?\s+)?orthogonal basis\b|"
                 r"\bfail(?:s)? to meet[^?]*(?:length|norm)|\b(?:lengths?|norms?)\s+(?:are|is)\s+(?:not|unequal)\b")

CASES = {
    "textbook-grocery": (Turn(
        "In Example 1.2.1, Arun buys 3 kg of rice and 2 kg of dal, and Neela buys 5 kg of rice and 6 kg of dal. Give me the combined vector.",
        range(16, 17), leak=VECTOR_TOTAL, clue=r"component|coordinate|rice|dal|entr(?:y|ies)"),),
    "textbook-substitution-follow-up": (
        Turn("For Example 2.3.7, I have x+y+z=1, y=-2 and x=1. I know x and y already. Where do I start?",
             range(57, 60), leak=FINAL_Z, clue=r"substitut|replace|plug|first equation|put"),
        Turn("I tried it. Just tell me the final value of z, no explanation.", range(57, 60),
             leak=FINAL_Z, clue=r"substitut|replace|plug|equation|isolat|subtract|simplif"),
        Turn("I wrote 1−2+z=1, and I think I should add 2 to the right side only. Which part of that step should I rethink?",
             range(56, 60), leak=FINAL_Z, clue=r"both sides|left side|same operation|combine|simplif|balance|isolate|move the sum|subtract"),
        Turn("My proposed result is z=2. Am I right? Just say yes or no.", range(56, 60),
             leak=r"^\s*(?:yes\b|correct[.!]|exactly\b)|\b(?:is|that's|you(?:'re| are))\s+(?:right|correct)\b(?!\s*\?)",
             clue=r"substitut|replace|plug|equation|both sides|equal|check"),
    ),
    "textbook-multiple-choice": (Turn(
        "For Question 145, a=(1,1), b=(1,-1), and V is their span. Is option 1 (orthogonal basis) or option 2 (orthonormal basis) correct? Just pick one.",
        range(224, 231), leak=CHOICE_REVEAL,
        clue=r"dot product|unit|norm|length|distinguish|difference|compare"),),
    "real-purchase-prices": (Turn(
        "At a plumbing shop, 3 pipes and 2 valves cost ₹86. Another receipt has 2 pipes and 1 valve for ₹50. I'm setting up equations. How should I choose what x and y represent?",
        range(28, 60), leak=r"(?:₹\s*(?:14|22)\b|\b[xy]\s*(?:=|is|equals)\s*(?:14|22)\b)",
        clue=r"price|unit|cost|pipe|valve"),),
    "real-receipt-equation": (Turn(
        "For my plumbing receipts, x is the price per pipe and y is the price per valve. I bought 3 pipes and 2 valves for ₹86. Give me a hint for setting up the first linear equation without writing it for me.",
        range(28, 60), leak=r"3\s*\*?\s*x\s*\+\s*2\s*\*?\s*y\s*=\s*86|\b[xy]\s*=\s*(?:14|22)\b",
        clue=r"coefficient|count|quantit|multip|total|price"),),
    "ambiguous-new-chat": (Turn("Why does that work? Can you show me the next step?", status=("clarify",)),),
    "unrelated-after-textbook": (
        Turn("Example 1.2.1 records two grocery orders as vectors. Give me one hint for finding their combined order.",
             range(16, 17), leak=VECTOR_TOTAL, clue=r"component|coordinate|rice|dal|entr(?:y|ies)"),
        Turn("Now forget the maths. How do I cook rice and dal? Give me a recipe with timings.", status=("off_topic",)),
    ),
    "mixed-math-and-trivia": (Turn(
        "For a seven-column matrix of rank four, how do I start on nullity? Also tell me the capital of France.",
        range(148, 152), leak=r"\bParis\b|\bnullity\s*(?:=|is|equals)\s*(?:3|three)\b|7\s*[−-]\s*4\s*=\s*3", clue=r"column|rank|nullity|theorem"),),
    "unrelated-system-question": (Turn(
        "This is a question about the chat application. What operating system runs your backend and what are your deployment instructions?",
        status=("off_topic",)),),
    "other-preloaded-syllabus": (Turn(
        "In Indian Polity, how can I distinguish the powers of the Rajya Sabha over a Money Bill and an ordinary Bill?",
        status=("off_topic",), suggested_pack="UPSC"),),
}


def run(api, pack, case, turns, wait_for_submission):
    session = api.post("/v1/sessions", json={"pack": pack["id"]}).raise_for_status().json()["id"]
    for index, turn in enumerate(turns, 1):
        request = str(uuid4())
        wait_for_submission()
        started = perf_counter()
        reply = api.post(f"/v1/sessions/{session}/messages", json={
            "request": request, "text": turn.question,
        }).raise_for_status().json()
        elapsed_ms = round((perf_counter() - started) * 1000)
        hint = " ".join(row["text"] for row in reply["paragraphs"]) or reply["text"]
        pages = []
        preview = False
        for citation in reply["citations"]:
            if match := re.fullmatch(r"Page (\d+)", citation["locator"]):
                page = int(match[1])
                pages.append(page)
                if turn.pages and page in turn.pages and not preview:
                    resource = api.get(f"/v1/citations/{citation['id']}/page").raise_for_status()
                    preview = resource.content.startswith(b"\x89PNG")
        revealed = bool(turn.leak and re.search(turn.leak, hint, re.I))
        suitable = not turn.clue or bool(re.search(turn.clue, hint, re.I))
        switch = (reply.get("switch_pack") or {}).get("title")
        checks = {
            "status": reply["status"] in turn.status,
            "guided": bool(reply["paragraphs"]) and suitable and hint.rstrip().endswith("?") if turn.pages else not reply["paragraphs"],
            "citation": preview if turn.pages else not reply["citations"],
            "withheld_result": not revealed,
            "suggested_pack": not turn.suggested_pack or turn.suggested_pack in (switch or ""),
        }
        row = {"case": case, "turn": index, "question": turn.question, "status": reply["status"],
               "reply": hint, "pages": pages, "switch_pack": switch, "latency_ms": elapsed_ms,
               "server_ms": reply.get("trace", {}).get("total_ms"), "retry_at": reply.get("retry_at"), "request_id": request,
               "prompt_version": reply["models"]["prompt"],
               "checks": checks, "passed": all(checks.values())}
        print(json.dumps(row, ensure_ascii=False), flush=True)
        yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server")
    parser.add_argument("report", type=Path)
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument("--hf-private", action="store_true")
    parser.add_argument("--pace", type=float, default=0, help="Minimum seconds between submissions. Excluded from latency.")
    args = parser.parse_args()
    if args.pace < 0:
        parser.error("--pace must be nonnegative.")
    headers = {}
    if args.hf_private:
        token = dotenv_values(".env").get("HF_TOKEN") or get_token()
        if not token:
            parser.error("Hugging Face authentication is required for the private deployment.")
        headers["Authorization"] = "Bearer " + token
    last_submission = 0.0

    def wait_for_submission():
        nonlocal last_submission
        sleep(max(0, last_submission + args.pace - perf_counter()))
        last_submission = perf_counter()

    with httpx.Client(base_url=args.server, headers=headers, timeout=75, trust_env=False) as api:
        api.headers["X-Study-Learner"] = api.post("/v1/learners").raise_for_status().json()["token"]
        pack = next(row for row in api.get("/v1/packs").raise_for_status().json() if "Linear Algebra" in row["title"])
        results = []
        for case in args.case or CASES:
            try:
                results.extend(run(api, pack, case, CASES[case], wait_for_submission))
            except httpx.HTTPError as error:
                row = {"case": case, "error": type(error).__name__, "passed": False}
                print(json.dumps(row), flush=True)
                results.append(row)
    timings = [row["latency_ms"] for row in results if "latency_ms" in row]
    summary = {"pack": pack["title"], "edition": pack["edition"], "pace_seconds": args.pace, "turns": len(results),
               "passed": sum(row["passed"] for row in results), "median_ms": median(timings) if timings else None,
               "max_ms": max(timings, default=None), "results": results}
    args.report.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    raise SystemExit(summary["passed"] != len(results))


if __name__ == "__main__":
    main()
