from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from tutor.answers import Draft, Verdict, answer
from tutor.api import recheck_token
from tutor.follow_up import needs_smaller_step, study_question


class TutorFollowUp(TestCase):
    def setUp(self):
        self.edition = {"id": uuid4(), "outline": []}
        self.row = {"id": uuid4(), "title": "Course reading", "locator": "Page 75", "topics": [], "scope": "reading",
                    "body": "Section: The row echelon form\nFind the leading entry in the first nonzero row.",
                    "effective": None, "expires": None}
        self.question = "What is the row echelon form?"
        self.middle = "How do the leading entries line up after row reduction?"
        self.previous = {"question": self.question, "paragraphs": [
            {"text": self.middle, "passage_ids": [str(self.row["id"])]}]}

    def test_stuck_message_reuses_the_original_exercise_and_cited_reading(self):
        next_hint = "In the top nonzero row, which entry is the first that differs from zero?"
        draft = Draft(paragraphs=[{"text": next_hint, "passage_ids": [str(self.row["id"])]}])
        with (patch.dict("os.environ", {"GEMINI_API_KEY": "fixture"}), patch("tutor.answers.index_for", return_value=None),
              patch("tutor.answers.load_passages", return_value=[self.row]) as load, patch("tutor.answers.search") as search,
              patch("tutor.answers.check_cooldown"), patch("tutor.answers.generate", side_effect=[draft, Verdict(supported=True, reason="Checked")]) as model):
            response = answer(self.edition, "I don't know", [self.previous], "ask")
        self.assertEqual(response["status"], "answered")
        self.assertEqual(response["study_question"], self.question)
        self.assertEqual(response["paragraphs"][0]["text"], next_hint)
        self.assertEqual(model.call_args_list[-1].args[3]["question"], self.question)
        self.assertEqual(model.call_args_list[-1].args[3]["learner_follow_up"], "I don't know")
        self.assertEqual(load.call_args.args[1], [self.row["id"]])
        search.assert_not_called()

    def test_offline_follow_up_and_repetition_keep_the_same_reading(self):
        with (patch.dict("os.environ", {"GEMINI_API_KEY": ""}), patch("tutor.answers.index_for", return_value=None),
              patch("tutor.answers.load_passages", return_value=[self.row]), patch("tutor.answers.generate") as provider):
            first = answer(self.edition, "I don't know.", [self.previous], "ask")
            following = {"question": "I don't know.", "paragraphs": first["paragraphs"], "study_question": first["study_question"]}
            second = answer(self.edition, "I'm still stuck", [self.previous, following], "ask")
        provider.assert_not_called()
        self.assertEqual(first["citations"], second["citations"])
        self.assertEqual(second["study_question"], self.question)
        self.assertNotEqual(first["paragraphs"][0]["text"], second["paragraphs"][0]["text"])

    def test_an_empty_chat_asks_for_the_exercise_and_a_new_question_is_preserved(self):
        with patch("tutor.answers.index_for", return_value=None), patch("tutor.answers.generate") as provider:
            response = answer(self.edition, "IDK", [], "ask")
        self.assertEqual(response["status"], "clarify")
        self.assertIn("Which exercise", response["text"])
        provider.assert_not_called()
        self.assertFalse(needs_smaller_step("I don't know how to calculate this determinant"))

    def test_old_stuck_reply_can_be_rechecked_without_enabling_unrelated_clarifications(self):
        runner = uuid4()
        previous = {"status": "clarify", "models": {"prompt": "old-release"}}
        self.assertEqual(recheck_token(previous, runner, "I don't know"), str(runner))
        self.assertIsNone(recheck_token(previous, runner, "Which prime minister?"))

    def test_existing_stuck_replies_can_recover_the_earlier_exercise(self):
        legacy = {"question": "I don't know", "paragraphs": self.previous["paragraphs"]}
        self.assertEqual(study_question([self.previous, legacy]), self.question)
        self.assertIn(self.middle, study_question([legacy]))
