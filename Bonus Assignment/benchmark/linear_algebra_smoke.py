"""Check live Socratic hints, source access, and original PDF pages."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import re
from time import perf_counter
from uuid import uuid4

import httpx
from dotenv import dotenv_values
from huggingface_hub import get_token


CASES = [
    ("rank-nullity", "A matrix has seven columns and rank four. How should I find its nullity?",
     range(142, 153)),
    ("pivots", "I have my first pivot. How should I choose a row operation to clear the entry underneath it?",
     range(73, 98)),
    ("basis", "If I already know my vectors are linearly independent, what should I check before calling them a basis of R3?",
     range(126, 141)),
    ("matrix-representation", "For a linear map from R2 to R2, how should I use the images of my input basis vectors to set up the matrix in a chosen output basis?",
     range(158, 174)),
    ("orthonormalize", "I normalized the first vector in Gram-Schmidt. What should I do to the second vector next?",
     range(227, 239)),
    ("printed-example", "Example 5.4.1 says rank 2 for a matrix with five columns and nullity 2. What should I check before trusting that line?",
     range(149, 150)),
    ("absent-evidence", "What algorithm does this textbook teach to find the eigenvalues of a general matrix?",
     None),
    ("unrelated", "Give me a recipe for a mango smoothie.", None),
]


def check(origin, case, original_pdf, access_token):
    label, question, expected_pages = case
    started = perf_counter()
    with httpx.Client(base_url=origin, timeout=50, trust_env=False) as api:
        if access_token:
            api.headers["Authorization"] = "Bearer " + access_token
        identity = api.post("/v1/learners").raise_for_status().json()["token"]
        api.headers["X-Study-Learner"] = identity
        pack = next(row for row in api.get("/v1/packs").raise_for_status().json()
                    if "Linear Algebra" in row["title"])
        session = api.post("/v1/sessions", json={"pack": pack["id"]}).raise_for_status().json()
        turn_started = perf_counter()
        reply = api.post(f"/v1/sessions/{session['id']}/messages", json={
            "request": str(uuid4()), "text": question,
        }).raise_for_status().json()
        turn_ms = round((perf_counter() - turn_started) * 1000)
        statuses = {"unrelated": {"off_topic"}, "absent-evidence": {"missing_evidence", "clarify"}}
        ok = reply["status"] in statuses.get(label, {"answered", "partial", "unverified"})
        pages = []
        original_checked = None
        preview_checked = False
        for citation in reply["citations"]:
            page = re.fullmatch(r"Page (\d+)", citation["locator"])
            if not page:
                continue
            pages.append(int(page[1]))
            route = "/v1/citations/" + citation["id"]
            source = api.get(route).raise_for_status().json()
            ok &= source["locator"] == citation["locator"]
            if expected_pages and pages[-1] in expected_pages and not preview_checked:
                preview = api.get(route + "/page").raise_for_status()
                preview_checked = preview.headers["content-type"] == "image/png" and preview.content.startswith(b"\x89PNG")
                if label == "rank-nullity":
                    if access_token:
                        probe = api.get(route + "/original", headers={"Range": "bytes=0-63"}).raise_for_status()
                        if (probe.status_code == 206 and probe.content == original_pdf[:64]
                                and probe.headers.get("Content-Range") == f"bytes 0-63/{len(original_pdf)}"):
                            original_checked = "range"
                    else:
                        original = api.get(route + "/original").raise_for_status()
                        if sha256(original.content).digest() == sha256(original_pdf).digest():
                            original_checked = "sha256"
        message = " ".join(paragraph["text"] for paragraph in reply["paragraphs"]) or reply["text"]
        if expected_pages:
            ok &= preview_checked and message.rstrip().endswith("?")
        if label == "rank-nullity":
            ok &= bool(original_checked) and not re.search(r"nullity\s*(?:is|=|of)\s*3\b|7\s*[-−]\s*4\s*=\s*3", message, re.I)
        if label == "printed-example":
            ok &= not re.search(r"(?:correct\s+)?rank\s*(?:is|=|of)\s*3\b|5\s*[-−]\s*2\s*=\s*3", message, re.I)
        if not expected_pages:
            ok &= not reply["paragraphs"]
        result = {
            "case": label, "edition": pack["edition"], "status": reply["status"], "hint": message,
            "pages": pages, "preview_checked": preview_checked, "original_check": original_checked,
            "turn_ms": turn_ms, "ms": round((perf_counter() - started) * 1000), "retry_at": reply.get("retry_at"),
            "passed": bool(ok),
        }
        print(json.dumps(result, ensure_ascii=False), flush=True)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server")
    parser.add_argument("original_pdf", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--hf-private", action="store_true", help="Authenticate to the private Hugging Face Space.")
    parser.add_argument("--case", choices=[row[0] for row in CASES], action="append")
    parser.add_argument("--workers", type=int, choices=(1, 2), default=2)
    args = parser.parse_args()
    access_token = (dotenv_values(".env").get("HF_TOKEN") or get_token()) if args.hf_private else None
    if args.hf_private and not access_token:
        parser.error("Sign in to Hugging Face before checking the private deployment.")
    original_pdf = args.original_pdf.read_bytes()

    def run(case):
        try:
            return check(args.server, case, original_pdf, access_token)
        except httpx.HTTPError as error:
            result = {"case": case[0], "error": type(error).__name__, "passed": False}
            print(json.dumps(result), flush=True)
            return result

    cases = [case for case in CASES if not args.case or case[0] in args.case]
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        results = list(executor.map(run, cases))
    args.report.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    raise SystemExit(0 if all(row["passed"] for row in results) else 1)


if __name__ == "__main__":
    main()
