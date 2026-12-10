import csv
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmark.blind_review import merge, prepare
from benchmark.release_report import report


class BlindReview(unittest.TestCase):
    def test_review_hides_provenance_and_checks_edition_and_grades(self):
        labelled = {"id": "s01", "pack": "Statistics", "version": "v1", "edition": "Pilot", "slice": "direct",
                    "case_reviewer": "course reviewer", "question": "=A1", "accepted_statuses": ["answered"],
                    "acceptable_evidence_sets": [[['Notes', 'Page 1']]], "status": "answered",
                    "top5_evidence_complete": True, "cited_evidence_complete": True, "citations_resolve": True,
                    "answer": "", "paragraphs": [{"text": "Explanation", "passage_ids": ["p1"]}],
                    "citations": [{"id": "p1", "title": "Notes", "locator": "Page 1"}],
                    "cited_passages": {"p1": {"body": "Course material"}}, "review": {}}
        with TemporaryDirectory() as folder:
            root = Path(folder)
            first = root / "private-first-model.jsonl"
            second = root / "private-second-model.jsonl"
            sheet, key = root / "review.csv", root / "key.json"
            first.write_text(json.dumps({**labelled, "models": {"writer": "secret-alpha"}}), encoding="utf-8")
            second.write_text(json.dumps({**labelled, "version": "v2"}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "identical cases"):
                prepare([first, second], sheet, key)
            self.assertFalse(sheet.exists())

            alternate = {**labelled, "models": {"writer": "secret-beta"},
                         "paragraphs": [{"text": "Alternate explanation", "passage_ids": ["p1"]}]}
            second.write_text(json.dumps(alternate), encoding="utf-8")
            prepare([first, second], sheet, key)
            csv_text = sheet.read_text(encoding="utf-8-sig")
            self.assertNotIn("secret-", csv_text)
            self.assertNotIn("private-first-model", csv_text)
            with sheet.open(encoding="utf-8-sig", newline="") as source:
                reader = csv.DictReader(source)
                rows = list(reader)
                fields = reader.fieldnames
            self.assertEqual({row["candidate"] for row in rows}, {"Answer 1", "Answer 2"})
            self.assertEqual(len({row["review_id"] for row in rows}), 2)
            for row in rows:
                self.assertEqual(row["question"], "'=A1")
                self.assertIn(row["answer"], ("Explanation [1]", "Alternate explanation [1]"))
                self.assertIn("Course material", row["cited_evidence"])
                row.update(reviewer="grader", correct="yes", complete="yes",
                           supported_claims="1", total_claims="1",
                           teaching_usefulness="4" if row["answer"] == "Explanation [1]" else "2")
            with sheet.open("w", encoding="utf-8-sig", newline="") as output:
                writer = csv.DictWriter(output, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)

            outputs = merge(sheet, key, root / "reviewed")
            reviewed = [json.loads(path.read_text(encoding="utf-8")) for path in outputs]
            self.assertEqual([row["models"]["writer"] for row in reviewed], ["secret-alpha", "secret-beta"])
            self.assertEqual([row["review"]["teaching_usefulness"] for row in reviewed], [4, 2])
            summary = report(reviewed[:1], 1)
            self.assertEqual(summary["packs"]["Statistics"]["case_review"]["status"], "pass")
            self.assertEqual(summary["teaching_usefulness_by_slice"]["Statistics"]["direct"]["mean_out_of_5"], 4)
            reviewed[0]["case_reviewer"] = None
            self.assertEqual(report(reviewed[:1], 1)["packs"]["Statistics"]["case_review"]["status"], "unverified")
            original_csv = sheet.read_text(encoding="utf-8-sig")
            sheet.write_text(original_csv.replace("Alternate explanation [1]", "Changed answer [1]"), encoding="utf-8-sig")
            with self.assertRaisesRegex(ValueError, "Only edit grade columns"):
                merge(sheet, key, root / "changed-review")
            sheet.write_text(original_csv, encoding="utf-8-sig")
            second.write_text(second.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "changed after blinding"):
                merge(sheet, key, root / "other-output")
