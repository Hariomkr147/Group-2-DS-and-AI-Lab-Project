"""Prepare a blind review CSV and merge grades back into matched replay runs."""
import argparse
import csv
import json
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from random import SystemRandom
from uuid import uuid4


GRADE_FIELDS = ("reviewer", "correct", "complete", "supported_claims", "total_claims", "teaching_usefulness")
SHEET_FIELDS = ("review_id", "case_id", "candidate", "pack", "edition", "mode", "prior_turns", "question",
                "expected_routes", "expected_evidence", "review_notes", "answer", "cited_evidence", *GRADE_FIELDS)
CASE_FIELDS = ("id", "pack", "version", "edition", "slice", "mode", "conversation", "question",
               "accepted_statuses", "acceptable_evidence_sets", "case_reviewer", "review_notes", "fixed_passage_ids",
               "evaluation_kind", "evaluation_date", "history", "topic", "item", "source_groups", "holdout_sha256")


def read_rows(path):
    payload = path.read_bytes()
    rows = [json.loads(line) for line in payload.decode("utf-8-sig").splitlines() if line.strip()]
    if not rows or len({row["id"] for row in rows}) != len(rows) or any(not row.get("version") for row in rows):
        raise ValueError(f"{path.name} needs unique cases and their pinned syllabus edition IDs.")
    return rows, sha256(payload).hexdigest()


def answer_text(row):
    numbers = {source["id"]: index for index, source in enumerate(row["citations"], 1)}
    paragraphs = [row["answer"]]
    for paragraph in row["paragraphs"]:
        refs = " ".join(f"[{numbers[key]}]" if key in numbers else "[citation unavailable]"
                        for key in paragraph["passage_ids"])
        paragraphs.append(" ".join(part for part in (paragraph["text"], refs) if part))
    return "\n\n".join(part for part in paragraphs if part)


def review_rows(rows):
    histories = defaultdict(list)
    prepared = []
    for row in rows:
        history = histories[(row["pack"], row.get("conversation", row["id"]))]
        passages = row.get("cited_passages", {})
        excerpts = []
        for index, source in enumerate(row["citations"], 1):
            passage = passages.get(source["id"])
            body = passage["body"] if passage else "Excerpt unavailable in this replay export."
            excerpts.append(f"[{index}] {source['title']} · {source['locator']}\n{body}")
        answer = answer_text(row)
        context = history
        if row.get("evaluation_kind") == "fixed_writer_evidence":
            context = [f"Learner: {turn['question']}\nTutor: {turn['response']}" for turn in row.get("history", [])]
        prepared.append({
            "case_id": row["id"], "pack": row["pack"], "edition": row["edition"], "mode": row.get("mode", "ask"),
            "prior_turns": "\n\n".join(context[-3:]), "question": row["question"],
            "expected_routes": ", ".join(row["accepted_statuses"]),
            "expected_evidence": "\nOR\n".join("\n".join(f"{title} · {locator}" for title, locator in spans)
                                               for spans in row.get("acceptable_evidence_sets", [])),
            "review_notes": row.get("review_notes", ""), "answer": answer, "cited_evidence": "\n\n".join(excerpts),
        })
        history.append(f"Learner: {row['question']}\nTutor: {answer}")
    return prepared


def spreadsheet_text(value):
    # Prevent replay or corpus text from becoming a spreadsheet formula.
    value = "" if value is None else str(value)
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r")) else value


def sheet_digest(row):
    cells = [row[field] for field in SHEET_FIELDS if field not in GRADE_FIELDS]
    return sha256(json.dumps(cells, ensure_ascii=False).encode("utf-8")).hexdigest()


def prepare(paths, sheet, key):
    paths = [path.resolve() for path in paths]
    if len(set(paths)) != len(paths) or len({sheet.resolve(), key.resolve(), *paths}) != len(paths) + 2:
        raise ValueError("Provide distinct input runs, sheet and key paths.")
    if sheet.exists() or key.exists():
        raise FileExistsError("Choose new paths for the review sheet and key.")
    key_data = {"runs": [], "reviews": {}}
    prepared = []
    expected = None
    for path in paths:
        rows, digest = read_rows(path)
        cases = [tuple(row.get(field) for field in CASE_FIELDS) for row in rows]
        if expected is not None and cases != expected:
            raise ValueError("Replay runs must use identical cases, order, review notes and edition IDs.")
        expected = cases
        key_data["runs"].append({"path": str(path), "sha256": digest})
        prepared.append(review_rows(rows))

    random = SystemRandom()
    with sheet.open("x", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=SHEET_FIELDS)
        writer.writeheader()
        for variants in zip(*prepared, strict=True):
            order = list(range(len(variants)))
            random.shuffle(order)
            for label, run in enumerate(order, 1):
                review_id = uuid4().hex
                row = variants[run]
                cells = {**{field: spreadsheet_text(value) for field, value in row.items()},
                         "review_id": review_id, "candidate": f"Answer {label}"}
                key_data["reviews"][review_id] = [run, row["case_id"], sheet_digest(cells)]
                writer.writerow(cells)
    with key.open("x", encoding="utf-8") as output:
        json.dump(key_data, output, ensure_ascii=False, indent=2)


def grade(row):
    values = {field: row[field].strip() for field in GRADE_FIELDS}
    if not all(values.values()) or any(values[field].casefold() not in ("yes", "no") for field in ("correct", "complete")):
        raise ValueError("Fill every grade field and use yes or no for correctness and completeness.")
    supported, total, usefulness = (int(values[field]) for field in GRADE_FIELDS[3:])
    if not (0 <= supported <= total and 1 <= usefulness <= 5):
        raise ValueError("Supported claims must be between zero and total claims. Usefulness must be between 1 and 5.")
    return {"reviewer": values["reviewer"], "correct": values["correct"].casefold() == "yes",
            "complete": values["complete"].casefold() == "yes", "supported_claims": supported,
            "total_claims": total, "teaching_usefulness": usefulness}


def merge(sheet, key, destination):
    key_data = json.loads(key.read_text(encoding="utf-8"))
    runs = []
    for run in key_data["runs"]:
        rows, digest = read_rows(Path(run["path"]))
        if digest != run["sha256"]:
            raise ValueError(f"Replay changed after blinding: {Path(run['path']).name}.")
        runs.append({row["id"]: row for row in rows})
    pending = dict(key_data["reviews"])
    with sheet.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if not set(GRADE_FIELDS + ("review_id", "case_id")) <= set(reader.fieldnames or []):
            raise ValueError("Keep the original review ID, case ID and grade columns in the sheet.")
        for row in reader:
            review_id = row["review_id"].strip()
            if review_id not in pending:
                raise ValueError(f"Unknown or duplicate review ID {review_id!r}.")
            run, case_id, *fingerprint = pending.pop(review_id)
            if row["case_id"] != spreadsheet_text(case_id):
                raise ValueError(f"Case ID changed for review ID {review_id}.")
            if fingerprint and sheet_digest(row) != fingerprint[0]:
                raise ValueError(f"Question, evidence or answer changed for review ID {review_id}. Only edit grade columns.")
            try:
                runs[run][case_id]["review"] = grade(row)
            except (TypeError, ValueError, AttributeError) as exc:
                raise ValueError(f"Invalid grade for review ID {review_id}: {exc}") from exc
    if pending:
        raise ValueError(f"The sheet is missing {len(pending)} reviewed responses.")

    outputs = [destination / f"reviewed-{index}.jsonl" for index in range(1, len(runs) + 1)]
    if any(path.exists() for path in outputs):
        raise FileExistsError("Choose a new location for the merged review runs.")
    destination.mkdir(parents=True, exist_ok=True)
    for path, rows in zip(outputs, runs, strict=True):
        with path.open("x", encoding="utf-8") as output:
            for row in rows.values():
                output.write(json.dumps(row, ensure_ascii=False) + "\n")
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("prepare", help="Write the review sheet and its private key")
    export.add_argument("sheet", type=Path)
    export.add_argument("key", type=Path)
    export.add_argument("runs", type=Path, nargs="+")
    import_grades = commands.add_parser("merge", help="Merge completed grades into the original replay runs")
    import_grades.add_argument("sheet", type=Path)
    import_grades.add_argument("key", type=Path)
    import_grades.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(args.runs, args.sheet, args.key)
            print(args.sheet)
        else:
            for path in merge(args.sheet, args.key, args.destination):
                print(path)
    except (OSError, KeyError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
