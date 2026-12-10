from datetime import date, datetime, timedelta, timezone
import unittest
from unittest.mock import patch
from uuid import uuid4

from tutor.answers import Decision, Draft, Verdict, answer
from tutor.api import accessible_answer, present_answer
from tutor.gemini_usage import GeminiBackoff
from tutor.reading_steps import navigate


class ReadingNavigation(unittest.TestCase):
    def setUp(self):
        self.version = {"id": uuid4(), "index_key": "test", "outline": [],
                        "pack_title": "IITM BS · Linear Algebra"}
        self.row = {"id": uuid4(), "title": "Linear Algebra", "locator": "Page 236",
                    "body": "Section: Gram-Schmidt orthonormalization\nAn orthonormal set is constructed in stages.",
                    "topics": [], "scope": "reading", "effective": None, "expires": None, "lexical_hit": True}
        self.question = "How does Gram-Schmidt orthonormalization depend on the input order?"

    def query(self, text, rows, provider=None, cooldown=None):
        with (patch.dict("os.environ", {"GEMINI_API_KEY": "configured"}),
              patch("tutor.answers.index_for", return_value=None),
              patch("tutor.answers.search", return_value=rows),
              patch("tutor.answers.check_cooldown", side_effect=cooldown),
              patch("tutor.answers.generate", side_effect=provider) as generate):
            reply = answer(self.version, text, [], "ask")
        return reply, generate

    def test_rejected_generated_hint_becomes_a_reading_step(self):
        key = str(self.row["id"])

        def generate(schema, *_):
            if schema is Decision:
                return Decision(scope="direct", coverage="sufficient", intent="explain",
                                topics=[], passage_ids=[key], query="")
            if schema is Draft:
                return Draft(paragraphs=[{"text": "What is your answer?", "passage_ids": [key]}])
            return Verdict(supported=False, reason="Draft repeats the question.")

        reply, _ = self.query(self.question, [self.row], provider=generate)
        self.assertEqual(reply["status"], "partial")
        self.assertEqual(reply["models"]["guard_strategy"], "reading-navigation")
        self.assertIn("Gram-Schmidt orthonormalization", reply["paragraphs"][0]["text"])
        self.assertEqual(reply["paragraphs"][0]["passage_ids"], [key])
        self.assertEqual(reply["citations"][0]["id"], key)
        self.assertNotIn("What is your answer?", str(reply["paragraphs"]))

    def test_cooldown_keeps_a_local_reading_step_and_retry(self):
        deadline = datetime.now(timezone.utc) + timedelta(minutes=1)
        reply, generate = self.query(self.question, [self.row], cooldown=GeminiBackoff(deadline))
        self.assertEqual(reply["status"], "partial")
        self.assertTrue(reply["retryable"])
        self.assertEqual(reply["retry_at"], deadline.isoformat())
        self.assertEqual(reply["citations"][0]["locator"], "Page 236")
        generate.assert_not_called()

    def test_provider_failure_wording_is_replaced_with_a_reading_step(self):
        key = str(self.row["id"])

        def generate(schema, *_):
            if schema is Decision:
                return Decision(scope="direct", coverage="sufficient", intent="explain",
                                topics=[], passage_ids=[key], query="")
            if schema is Draft:
                return Draft(paragraphs=[{"text": "What should we do if I’m unable to verify this?", "passage_ids": [key]}])
            self.fail("A failure message should never reach the verifier as a hint")

        reply, _ = self.query(self.question, [self.row], provider=generate)
        self.assertEqual(reply["status"], "partial")
        self.assertIn("start with under each ordering", reply["paragraphs"][0]["text"])
        self.assertNotIn("unable to verify", str(reply["paragraphs"]))

    def test_unrelated_expired_and_rubric_rows_are_not_published(self):
        deadline = datetime.now(timezone.utc) + timedelta(minutes=1)
        for row in (
            {**self.row, "body": "Section: Multiplication of matrices\nMatrix products."},
            {**self.row, "expires": date.today() - timedelta(days=1)},
            {**self.row, "scope": "rubric"},
        ):
            with self.subTest(row=row["body"], scope=row["scope"], expires=row["expires"]):
                reply, _ = self.query(self.question, [row], cooldown=GeminiBackoff(deadline))
                self.assertEqual(reply["status"], "model_unavailable")
                self.assertIn("retry this question", reply["text"])
                self.assertFalse(reply["paragraphs"])
                self.assertFalse(reply["citations"])

    def test_shared_generic_word_alone_does_not_support_navigation(self):
        candidate = {**self.row, "body": "Section: Rank of a matrix\nCounting a rank."}
        self.assertIsNone(navigate("What is the determinant of this matrix?", [], [candidate]))
        unrelated = {**self.row, "body": "Section: The dot product and the angle between two vectors\n"}
        self.assertIsNone(navigate("What is the difference between equality and similarity of two matrices?",
                                   [], [unrelated]))

    def test_saved_reading_step_is_hidden_if_the_source_is_withdrawn(self):
        key = str(self.row["id"])
        output = {"status": "partial", "text": "", "retry_token": str(uuid4()),
                  "citations": [{"id": key}], "paragraphs": [{"text": "Reading hint", "passage_ids": [key]}]}
        result = accessible_answer(output, set())
        self.assertFalse(result["paragraphs"])
        self.assertFalse(result["citations"])
        self.assertIn("retry this question", result["text"])

    def test_old_verifier_message_gets_helpful_copy_and_keeps_recheck(self):
        runner = uuid4()
        output = {"status": "unverified", "text": "I couldn’t verify a hint.", "paragraphs": [], "citations": [],
                  "models": {"prompt": "v34"}}
        reply = present_answer(output, set(), runner)
        self.assertIn("Share the full exercise", reply["text"])
        self.assertTrue(reply["recheck_available"])
        self.assertEqual(reply["retry_token"], str(runner))
