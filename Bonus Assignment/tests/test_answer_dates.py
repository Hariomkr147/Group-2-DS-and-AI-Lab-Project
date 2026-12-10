import os
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from tutor.answers import Decision, Draft, Paragraph, Verdict, answer
from tutor.gemini_usage import GeminiBackoff


def reading(title, first=None, last=None):
    return {"id": uuid4(), "title": title, "locator": "Page 1", "body": title, "scope": "reading",
            "topics": [], "effective": first, "expires": last, "lexical_hit": True}


def decision(*sources, coverage="sufficient", as_of=None):
    return Decision(scope="direct", coverage=coverage, intent="explain", topics=[],
                    passage_ids=[str(row["id"]) for row in sources], query="", as_of=as_of)


class DatedEvidence(unittest.TestCase):
    def run_turn(self, question, search_results, replies):
        edition = {"id": uuid4(), "outline": []}
        with (patch.dict(os.environ, {"GEMINI_API_KEY": "mocked"}), patch("tutor.answers.index_for", return_value="base"),
              patch("tutor.answers.check_cooldown"),
              patch("tutor.answers.search", side_effect=search_results) as search,
              patch("tutor.answers.generate", side_effect=replies) as generate):
            response = answer(edition, question, [], "ask")
        return response, search.call_args_list, generate.call_args_list

    def test_missing_evidence_does_not_display_background_as_a_citation(self):
        related = reading("Background without the requested rule")
        response, _, calls = self.run_turn("Which rule applies?", [[related]], [decision(related, coverage="missing")])
        self.assertEqual(response["status"], "missing_evidence")
        self.assertFalse(response["citations"] or response["paragraphs"])
        self.assertEqual([call.args[0] for call in calls], [Decision])

    def test_a_short_standalone_definition_does_not_reuse_prior_topic_readings(self):
        version = {"id": uuid4(), "outline": []}
        reading_for_new_topic = reading("Null space definition")
        previous = {"question": "How do I calculate a vector dot product?",
                    "paragraphs": [{"text": "Which components match?", "passage_ids": [str(uuid4())]}]}
        question = "What is a null space"
        with (patch.dict(os.environ, {"GEMINI_API_KEY": "mocked"}),
              patch("tutor.answers.index_for", return_value="base"), patch("tutor.answers.check_cooldown"),
              patch("tutor.answers.search", return_value=[reading_for_new_topic]) as search,
              patch("tutor.answers.load_passages") as load,
              patch("tutor.answers.generate", return_value=decision(reading_for_new_topic, coverage="missing"))):
            answer(version, question, [previous], "ask")
        self.assertEqual(search.call_args.args[1], question)
        load.assert_not_called()

    def test_known_cooldown_uses_current_keyword_readings_and_calls_no_models(self):
        tomorrow = datetime.now(timezone.utc) + timedelta(hours=10)
        notes = reading("Current procedure")
        edition = {"id": uuid4(), "outline": []}
        for records in ([notes], []):
            with (
                self.subTest(has_readings=bool(records)),
                patch.dict(os.environ, {"GEMINI_API_KEY": "mocked"}),
                patch("tutor.answers.index_for", return_value="base"),
                patch("tutor.answers.check_cooldown", side_effect=GeminiBackoff(tomorrow)),
                patch("tutor.answers.search", return_value=records) as search,
                patch("tutor.answers.generate") as generate,
            ):
                response = answer(edition, "Which procedure applies?", [], "ask")
            search.assert_called_once_with(edition["id"], "procedure applies", use_dense=False, alternate=False,
                                           topic=None, as_of=date.today())
            generate.assert_not_called()
            self.assertEqual(response["status"], "model_unavailable")
            self.assertEqual(response["retry_at"], tomorrow.isoformat())
            self.assertEqual(response["paragraphs"], [])
            self.assertEqual(bool(response["citations"]), bool(records))
            self.assertEqual("open the related readings" in response["text"], bool(records))

    def test_expired_passage_cannot_support_current_answer(self):
        old = reading("Earlier procedure", date(2020, 1, 1), date(2022, 12, 31))
        response, searches, calls = self.run_turn("What is the procedure today compared with the 2021 procedure?", [[old], []],
                                                   [decision(old, as_of="2021-03-03")])
        self.assertEqual(response["status"], "stale")
        self.assertEqual(searches[1].kwargs["as_of"], date.today())
        self.assertEqual([call.args[0] for call in calls], [Decision])
        self.assertEqual(response["citations"][0]["expires"], "2022-12-31")

    def test_follow_up_reuses_the_last_grounded_reading_after_a_fallback(self):
        edition = {"id": uuid4(), "outline": []}
        substitution = reading("Textbook substitution example")
        unrelated = reading("Rank–nullity")
        source_id = str(substitution["id"])
        hint = Draft(paragraphs=[Paragraph(text="What happens if you substitute the known values?", passage_ids=[source_id])])
        history = [{"question": "How do I start Example 2.3.7?", "paragraphs": [hint.paragraphs[0].model_dump()]},
                   {"question": "I could not do it.", "paragraphs": []}]
        question = "I tried it. Please tell me the final value of the remaining variable."
        with (patch.dict(os.environ, {"GEMINI_API_KEY": "mocked"}),
              patch("tutor.answers.index_for", return_value="base"), patch("tutor.answers.check_cooldown"),
              patch("tutor.answers.search", return_value=[unrelated]) as search,
              patch("tutor.answers.load_passages", return_value=[substitution]) as load,
              patch("tutor.answers.generate", side_effect=[decision(substitution), hint,
                                                           Verdict(supported=True, reason="OK")]) as generate):
            response = answer(edition, question, history, "ask")
        self.assertEqual(response["status"], "answered")
        self.assertEqual(response["citations"][0]["id"], source_id)
        self.assertIn("Example 2.3.7", search.call_args.args[1])
        load.assert_called_once_with(edition["id"], [substitution["id"]], date.today())
        self.assertEqual(generate.call_args_list[0].args[3]["evidence"][0]["id"], source_id)

    def test_explicit_historical_date_and_current_recovery(self):
        old = reading("Earlier procedure", date(2020, 1, 1), date(2022, 12, 31))
        current = reading("Updated procedure", date(2023, 1, 1))
        for title, question, search_results, decisions, chosen, day in (
            ("historical", "What was the procedure on 2021-03-03?", [[old]], [decision(old, as_of="2021-03-03")], old, "2021-03-03"),
            ("current", "What procedure applies today?", [[old], [current]], [decision(old), decision(current)], current,
             date.today().isoformat()),
        ):
            with self.subTest(title):
                draft = Draft(paragraphs=[Paragraph(text="Which step does the reading put first?", passage_ids=[str(chosen["id"])])])
                response, _, calls = self.run_turn(question, search_results, [*decisions, draft, Verdict(supported=True, reason="OK")])
                self.assertEqual(response["status"], "answered")
                self.assertEqual([row["title"] for row in response["citations"]], [chosen["title"]])
                self.assertEqual(calls[-2].args[3]["evidence_as_of"], day)
                self.assertEqual(response.get("evidence_as_of"), day if title == "historical" else None)

    def test_conflicting_readings_are_shown_without_a_definitive_answer(self):
        left, right = reading("Procedure A"), reading("Procedure B")
        response, _, calls = self.run_turn("Which procedure applies?", [[left, right]], [decision(left, right, coverage="conflicting")])
        self.assertEqual(response["status"], "conflicting_evidence")
        self.assertEqual([row["title"] for row in response["citations"]], [left["title"], right["title"]])
        self.assertEqual([call.args[0] for call in calls], [Decision])

    def test_mixed_question_verifies_only_the_syllabus_part(self):
        notes = reading("Local government")
        mixed = decision(notes, coverage="partial").model_copy(update={
            "scope": "ambiguous", "intent": "mixed", "teachable_question": "Twelfth Schedule mein kya aata hai?",
            "reply_language": "Hinglish (Latin script)",
        })
        draft = Draft(paragraphs=[Paragraph(text="Reading mein municipalities ke kaam kis heading ke neeche milte hain?",
                                            passage_ids=[str(notes["id"])])])
        response, _, calls = self.run_turn("What does the Twelfth Schedule cover? Also write an advert.", [[notes]],
                                           [mixed, decision(notes), draft, Verdict(supported=True, reason="OK")])
        self.assertEqual(response["status"], "answered")
        self.assertIn("relates to this syllabus", response["text"])
        self.assertEqual([call.args[0] for call in calls], [Decision, Decision, Draft, Verdict])
        self.assertIn("advert", calls[0].args[3]["question"])
        self.assertTrue(all(call.args[3]["question"] == mixed.teachable_question for call in calls[1:]))
        self.assertTrue(all(call.args[3]["intent"] == "mixed" for call in calls[-2:]))
        self.assertTrue(all(call.args[3]["reply_language"] == mixed.reply_language for call in calls[-2:]))

    def test_draft_can_use_a_retrieved_formula_that_the_scope_guard_omitted(self):
        independence = reading("Independence and disjoint events")
        expired = reading("Superseded formula", date(2020, 1, 1), date(2022, 12, 31))
        formula = reading("Conditional probability")
        unrelated = reading("Bayes' rule")
        required = [str(independence["id"]), str(formula["id"])]
        draft = Draft(paragraphs=[Paragraph(text=f"What does the formula [{required[1]}] use as its numerator for disjoint events?",
                                            passage_ids=required)])
        response, _, calls = self.run_turn("Apply the conditional probability formula to disjoint events.",
                                           [[independence, expired, formula, unrelated]],
                                           [decision(independence), draft, Verdict(supported=True, reason="OK")])
        self.assertEqual(response["status"], "answered")
        self.assertEqual([row["id"] for row in response["citations"]], required)
        self.assertEqual(response["paragraphs"][0]["text"],
                         "What does the formula use as its numerator for disjoint events?")
        self.assertEqual(calls[-2].args[3]["supplemental_passage_ids"], [required[1]])
        self.assertEqual([passage["id"] for passage in calls[-1].args[3]["evidence"]], required)
