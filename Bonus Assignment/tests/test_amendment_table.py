import os
import unittest
from datetime import date
from unittest.mock import patch
from uuid import uuid4

from tutor.amendment_table import APPENDIX_TITLE, find_entries, focused_preamble_question, matching_entries, navigation_hint, references
from tutor.answers import Decision, Verdict, answer
from tutor.decision_guard import YesNo, verify


def page(ordinal, body, source="textbook"):
    return {"id": uuid4(), "ordinal": ordinal, "source": source, "locator": f"Page {ordinal}", "body": body,
            "title": "Indian Polity", "topics": ["appendix"], "scope": "reading", "effective": None, "expires": None}


class AmendmentTable(unittest.TestCase):
    def test_exact_word_request_uses_the_verified_preamble_entry(self):
        question = "Which words were added to the Preamble by the 42nd Amendment? Give the exact words and no clue."
        rows = [page(1393, "1. Added new words (alpha, beta, gamma) to the Preamble.")]
        self.assertEqual(focused_preamble_question(question, rows),
                         "In Appendix IV, which words were added to the Preamble by the 42nd Amendment?")
        self.assertEqual(focused_preamble_question(question, []), question)
        mixed = question + " Tell me the cricket score."
        self.assertEqual(focused_preamble_question(mixed, rows), mixed)

    def test_numeric_written_comparison_and_hindi_references(self):
        for question, expected in (
            ("Appendix IV: the 42nd Amendment", (42,)),
            ("Forty‑Second Amendment Act, 1976", (42,)),
            ("What changed in the 42nd and 44th constitutional amendments?", (42, 44)),
            ("Compare 42nd with 44th Amendments", (42, 44)),
            ("Find Amendment No. 42", (42,)),
            ("One Hundred and Third Amendment", (103,)),
            ("Explain Amendment 42", (42,)),
            ("४२वें संविधान संशोधन की प्रविष्टि", (42,)),
            ("What is on page 42 in Appendix IV?", ()),
            ("How does Article 42 relate to amendments?", ()),
        ):
            with self.subTest(question=question):
                self.assertEqual(references(question), expected)

    def test_continuation_keeps_its_page_id_and_other_rows_are_excluded(self):
        start = page(1393, "| Forty-Second Amendment Act, 1976 | 1. An item about the Preamble. |")
        middle = page(1394, "| committee continuation | 5. Followed by this detail. |\n| --- | --- |")
        end = page(1395, "| | 9. End of row. |\n| Forty-Third Amendment Act, 1977 (reviews the 42nd Amendment) | Different row. |")
        gap = page(1397, "| | A row with an unknown heading. |", "unrelated source")
        results = matching_entries([start, middle, end, gap], (42,))
        self.assertEqual([r["id"] for r in results], [start["id"], middle["id"], end["id"]])
        self.assertTrue(all(r["table_entries"] == [42] for r in results))
        self.assertIn("Forty-Second Amendment", results[1]["body"])
        self.assertNotIn("Different row", results[2]["body"])
        self.assertEqual(matching_entries([end], (42,)), [])

    def test_never_looks_up_other_courses_or_unrelated_follow_ups(self):
        with patch("tutor.amendment_table.transaction") as db:
            self.assertEqual(find_entries({"outline": []}, "42nd Amendment", None, None, date.today()), [])
            edition = {"outline": [{"id": "appendix", "title": APPENDIX_TITLE}]}
            self.assertEqual(find_entries(edition, "Tell me a joke", APPENDIX_TITLE, "42nd Amendment", date.today()), [])
            self.assertEqual(find_entries(edition, "Find the 42nd Amendment in Appendix III", None, None, date.today()), [])
            db.assert_not_called()

    def test_preamble_clue_uses_a_source_feature_without_answer_words(self):
        evidence = [{"id": "target", "table_entries": [42], "text": "1. Added new words (alpha, beta, gamma) to the Preamble."}]
        prompt = "Which words did the 42nd Amendment add to the Preamble?"
        hint, sources = navigation_hint(prompt, evidence, "English")
        self.assertEqual(sources, ["target"])
        self.assertIn("parentheses", hint)
        self.assertNotIn("alpha", hint)
        self.assertIn("कोष्ठकों", navigation_hint(prompt, evidence, "Hindi")[0])
        self.assertIsNone(navigation_hint(prompt.replace("Which words", "Which item"), evidence, None))
        self.assertIsNone(navigation_hint(prompt, [{**evidence[0], "text": "No list here."}], None))

    def test_whole_row_and_comparison_clues_point_to_numbered_items(self):
        forty_second = {"id": "page1393", "table_entries": [42], "text": "1. Provision A. 2. Requirement B."}
        forty_fourth = {"id": "page1395", "table_entries": [44], "text": "1. Institution C. 2. Requirement D."}
        hint, sources = navigation_hint("Which changes does the 42nd Amendment list?", [forty_second], None)
        self.assertIn("items 1 and 2", hint)
        self.assertEqual(sources, ["page1393"])
        hint, sources = navigation_hint("Compare the 42nd and 44th Amendments", [forty_second, forty_fourth], None)
        self.assertIn("item 1 in each", hint)
        self.assertEqual(sources, ["page1393", "page1395"])
        self.assertIsNone(navigation_hint("Which changes are in force today?", [forty_second], None))

    def test_defection_hint_points_to_the_condition_without_stating_the_consequence(self):
        passage = {"id": "page1397", "table_entries": [52],
                   "text": "Provided for disqualification of members on the ground of defection."}
        prompt = "How did the 52nd Amendment deal with defection?"
        hint, sources = navigation_hint(prompt, [passage], None)
        self.assertIn("on the ground of", hint)
        self.assertNotIn("disqualification", hint)
        self.assertEqual(sources, ["page1397"])
        self.assertIsNone(navigation_hint(prompt, [{**passage, "text": "Mentions defection."}], None))

    def test_table_hint_runs_through_verification_and_cites_the_correct_page(self):
        wrong = page(1395, "A different amendment mentions the forty-second.")
        correct = {**page(1393, "1. Added new words (alpha, beta, gamma) to the Preamble."),
                   "explicit_table": True, "table_entries": [42]}
        edition = {"id": uuid4(), "outline": [{"id": "appendix", "title": APPENDIX_TITLE}]}
        question = "Which words did the 42nd Amendment add to the Preamble in Appendix IV?"
        for coverage, status in (("sufficient", "answered"), ("missing", "partial")):
            with self.subTest(coverage=coverage):
                decision = Decision(scope="direct", coverage=coverage, intent="explain", topics=[], query="",
                                    passage_ids=[str(wrong["id"])])
                with (patch.dict(os.environ, {"GEMINI_API_KEY": "mock"}), patch("tutor.answers.index_for", return_value="base"),
                      patch("tutor.answers.check_cooldown"), patch("tutor.answers.search", return_value=[wrong]),
                      patch("tutor.amendment_table.find_entries", return_value=[correct]),
                      patch("tutor.answers.generate", side_effect=[decision, Verdict(supported=True, reason="OK")]) as provider):
                    result = answer(edition, question, [], "ask")
                self.assertEqual(result["status"], status)
                self.assertEqual([row["locator"] for row in result["citations"]], ["Page 1393"])
                self.assertEqual([entry["stage"] for entry in result["trace"]["stages"]][-2:], ["table_hint", "verify"])
                self.assertEqual([row["id"] for row in provider.call_args.args[3]["evidence"]], [str(correct["id"])])
                self.assertTrue(provider.call_args.args[3]["checked_table_navigation"])

    def test_source_checked_navigation_still_requires_grounding_relevance_and_no_spoiler(self):
        inputs = {"question": "How should I read this row?", "evidence": [{"table_entries": [42]}]}
        scores = {"supported": .95, "scope_and_citations": .95, "actionable_hint": .3, "reveals_answer": .1}

        def check(score):
            return lambda _inputs, _prompts: {key: YesNo(type="noul", noul=value) for key, value in score.items()}

        self.assertFalse(verify(inputs, "", check(scores))["supported"])
        checked = {**inputs, "checked_table_navigation": True}
        self.assertTrue(verify(checked, "", check(scores))["supported"])
        for field, score in (("supported", .65), ("scope_and_citations", .65), ("reveals_answer", .35)):
            self.assertFalse(verify(checked, "", check({**scores, field: score}))["supported"])
