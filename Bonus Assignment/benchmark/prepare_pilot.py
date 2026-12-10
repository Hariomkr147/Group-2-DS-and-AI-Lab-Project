"""Turn the draft pilot questions into retrieval and answer-replay fixtures."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKS = {"statistics": "IITM BS · Statistics", "polity": "UPSC · Indian Polity"}


def main():
    output = ROOT / "benchmark" / "results"
    output.mkdir(exist_ok=True)
    passages = {}
    for pack in PACKS:
        source = (ROOT / "curriculum" / f"{pack}.md").read_text(encoding="utf-8")
        for section in re.split(r"(?m)(?=^# )", source):
            if not section.strip():
                continue
            title, _, body = section.strip().partition("\n")
            passages[f"{pack}/{title[2:]}"] = title[2:] + "\n" + body
    cases = [json.loads(line) for line in (ROOT / "benchmark" / "pilot-cases.jsonl").read_text(encoding="utf-8").splitlines()]
    queries = []
    answer_cases = []
    for case in cases:
        pack = case["pack"]
        relevant = [f"{pack}/{span}" for span in case["spans"]]
        if any(key not in passages for key in relevant):
            raise ValueError(f"Unknown passage in {case['id']}")
        base = {key: case[key] for key in ("id", "slice", "question")}
        if relevant:
            queries.append({**base, "slice": "/".join(case["slice"].split("/")[:2]),
                            "source_prefix": pack + "/", "relevant": relevant})
        entry = {**base, "pack": PACKS[pack], "accepted_statuses": case["status"],
                 "source_groups": [f"{pack}/foundation-notes/{span}" for span in case["spans"]]}
        if relevant:
            entry["acceptable_evidence_sets"] = [
                [[PACKS[pack] + " · Study notes", span] for span in case["spans"]]
            ]
        answer_cases.append(entry)
    (output / "pilot-retrieval.json").write_text(
        json.dumps({"passages": passages, "queries": queries}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (output / "pilot-replay.jsonl").write_text(
        "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in answer_cases), encoding="utf-8"
    )
    print(f"{len(passages)} passages, {len(queries)} retrieval cases, {len(answer_cases)} tutor turns.")


if __name__ == "__main__":
    main()
