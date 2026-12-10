import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from benchmark.release_report import report
from benchmark.serve_load import summarize
from benchmark.split_lock import freeze, verify_replay


class HoldoutLock(unittest.TestCase):
    def test_rejects_split_overlap_even_when_case_ids_differ(self):
        case = {"id": "dev", "pack": "Statistics", "question": "Explain a quartile.",
                "source_groups": ["old/note"], "conversation": "conversation-1"}
        holdout = {**case, "id": "held", "question": "   EXPLAIN A QUARTILE.    ",
                   "source_groups": ["OLD/NOTE"], "version": str(uuid4()),
                   "case_reviewer": "Reviewer", "accepted_statuses": ["answered"],
                   "acceptable_evidence_sets": [[["Notes", "Quartiles"]]]}
        with TemporaryDirectory() as folder:
            development, test = Path(folder) / "dev.jsonl", Path(folder) / "test.jsonl"
            development.write_text(json.dumps(case), encoding="utf-8")
            test.write_text(json.dumps(holdout), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "source groups, .*conversations, .*questions"):
                freeze(development, test)

    def test_replay_and_grading_keep_the_pinned_cases_and_order(self):
        case = {"id": "dev", "pack": "Statistics", "question": "Explain a quartile.", "source_groups": ["old/note"]}
        holdout = {**case, "id": "held", "question": "Explain expectation.", "source_groups": ["new/expectation"],
                   "version": str(uuid4()), "case_reviewer": None, "accepted_statuses": ["answered"],
                   "acceptable_evidence_sets": [[["Notes", "Expectation"]]]}
        with TemporaryDirectory() as folder:
            development, test = Path(folder) / "dev.jsonl", Path(folder) / "test.jsonl"
            development.write_text(json.dumps(case), encoding="utf-8")
            test.write_text(json.dumps(holdout), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "instructor sign-off"):
                freeze(development, test)
            holdout["case_reviewer"] = "Reviewer"
            second = {**holdout, "id": "held2", "question": "Give the expected value for a fair die."}
            test.write_text("\n".join(json.dumps(row) for row in (holdout, second)), encoding="utf-8")
            lock = freeze(development, test)

        rows = [{**row, "holdout_sha256": lock["holdout_sha256"], "review": {"correct": True}}
                for row in (holdout, second)]
        verify_replay(rows, lock)
        for edited in ({"accepted_statuses": ["partial"]}, {"version": str(uuid4())}, {"case_reviewer": None}):
            with self.assertRaisesRegex(ValueError, "do not match the locked holdout"):
                verify_replay([{**rows[0], **edited}, rows[1]], lock)
        with self.assertRaisesRegex(ValueError, "do not match the locked holdout"):
            verify_replay(rows[::-1], lock)
        with self.assertRaisesRegex(ValueError, "do not match the locked holdout"):
            verify_replay(rows, {**lock, "editions": {"Statistics": str(uuid4())}})

    def test_release_requires_one_replay_and_the_locked_live_pipeline(self):
        pipeline = {"guard": "gemini", "writer": "qwen", "prompt": "v11", "index": "test-embedder",
                    "guard_policy": "separate", "writer_reasoning_effort": "none"}
        version, run_id = str(uuid4()), str(uuid4())
        cases = [
            {"id": "held", "question": "Explain expectation.", "pack": "Statistics", "source_groups": ["new"],
             "version": version, "case_reviewer": "Instructor", "accepted_statuses": ["answered"],
             "acceptable_evidence_sets": [[["Notes", "Expectation"]]], "slice": "en/direct"},
            {"id": "unrelated", "question": "Suggest a recipe.", "pack": "Statistics", "source_groups": [],
             "version": version, "case_reviewer": "Instructor", "accepted_statuses": ["off_topic"], "slice": "en/unrelated"},
        ]
        with TemporaryDirectory() as folder:
            development, heldout = Path(folder) / "development.jsonl", Path(folder) / "heldout.jsonl"
            development.write_text(json.dumps({"id": "dev", "pack": "Statistics", "question": "Explain a quartile.",
                                               "source_groups": ["old"]}), encoding="utf-8")
            heldout.write_text("\n".join(json.dumps(row) for row in cases), encoding="utf-8")
            legacy = freeze(development, heldout)
            lock = freeze(development, heldout, pipeline=pipeline)

        reviews = {"reviewer": "Second instructor", "correct": True, "complete": True,
                   "supported_claims": 1, "total_claims": 1, "teaching_usefulness": 4}
        provenance = {"pipeline": pipeline, "replay_id": run_id, "embedding_index": pipeline["index"], "models": pipeline,
                      "holdout_sha256": lock["holdout_sha256"], "review": reviews}
        rows = [{**cases[0], **provenance, "status": "answered", "paragraphs": [{"text": "Explanation"}],
                 "citations_resolve": True, "top5_evidence_complete": True, "cited_evidence_complete": True},
                {**cases[1], **provenance, "status": "off_topic", "paragraphs": []}]
        live = {"pipeline": pipeline, "editions": lock["editions"]}
        self.assertTrue(report(rows, 2, lock, live)["passed"])
        self.assertFalse(report(rows, 2, legacy, live)["passed"])
        self.assertFalse(report(rows, 2, lock)["passed"])
        self.assertFalse(report(rows, 2, lock, {**live, "editions": {"Statistics": str(uuid4())}})["passed"])
        alternate = {**pipeline, "guard_policy": "combined-v4"}
        self.assertFalse(report(rows, 2, lock, {**live, "pipeline": alternate})["passed"])
        for changed in ({"replay_id": str(uuid4())}, {"pipeline": alternate}, {"embedding_index": None}):
            self.assertFalse(report([rows[0], {**rows[1], **changed}], 2, lock, live)["passed"])
        failed_retrieval = report([{**rows[0], "top5_evidence_complete": None}, rows[1]], 2, lock, live)
        self.assertFalse(failed_retrieval["passed"])
        self.assertEqual(failed_retrieval["packs"]["Statistics"]["retrieval"]["samples"], 1)

    def test_checked_load_cannot_pass_after_a_deployment_change(self):
        measured = {"status": "answered", "stages": [], "checked": True, "wave_size": 10,
                    "first_status_ms": 200, "total_ms": 2000, "progress_before_reply": True, "cooldown_offered": False,
                    "pipeline_match": True}
        self.assertTrue(summarize([measured] * 10, "checked")["passed"])
        self.assertFalse(summarize([measured], "checked")["passed"])
        failed = summarize([measured] * 9 + [{**measured, "pipeline_match": False}], "checked")
        self.assertFalse(failed["passed"])
        self.assertEqual(failed["checked_answer_gate"], "fail")
