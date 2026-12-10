from datetime import datetime, timezone
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx

from tutor.answers import Draft, Verdict, answer, ask_decisions, checked_draft, generate
from tutor.decision_guard import InvalidDecisionResponse, yes_no
from tutor.gemini_usage import GeminiBackoff
from tutor.linear_steps import reviewed_step_for, step_for
from tutor.polity_steps import step_for as polity_step_for


class HostedWriter(unittest.TestCase):
    def test_verification_retries_an_incomplete_response_or_read_timeout(self):
        questions = {'supported': yes_no('Check the source.'), 'actionable_hint': yes_no('Check the next step.')}
        complete = {'answers': {name: {'type': 'noul', 'noul': 0.97} for name in questions}}
        incomplete = {'answers': {'supported': {'type': 'noul', 'noul': 0.99}}}
        for first in (httpx.ReadTimeout('Temporary timeout'), httpx.Response(200, json=incomplete)):
            with (self.subTest(first=type(first).__name__), patch('tutor.answers.reserve_call'), patch('tutor.answers.sleep'),
                  patch('tutor.answers.decisions_client') as client):
                client.return_value.post.side_effect = [first, httpx.Response(200, json=complete)]
                self.assertEqual(set(ask_decisions({}, questions)), set(questions))
                self.assertEqual(client.return_value.post.call_count, 2)

        with (patch('tutor.answers.reserve_call'), patch('tutor.answers.sleep'),
              patch('tutor.answers.decisions_client') as client):
            client.return_value.post.return_value = httpx.Response(200, json=incomplete)
            with self.assertRaises(InvalidDecisionResponse):
                ask_decisions({}, questions)
            self.assertEqual(client.return_value.post.call_count, 2)

    def test_reviewed_linear_step_requires_a_well_formed_request(self):
        self.assertIn("all-zero rows", reviewed_step_for("What is the row echelon form").question)
        self.assertIsNone(reviewed_step_for("What is the row echelon form? Also tell me a joke."))
        self.assertIn("diagonal entries", reviewed_step_for(r"Find the eigenvalues of the matrix A = \begin{pmatrix} 4 & 1 \\ 2 & 3 \end{pmatrix}.").question)
        self.assertIn("diagonal entries", reviewed_step_for("Find the eigenvalues of A = [[4,1],[2,3]].").question)
        self.assertIsNone(reviewed_step_for("Find the eigenvalues of A = [[4,1,2],[2,3,6]]."))
        self.assertIsNone(reviewed_step_for("Find the eigenvalues of A = []."))
        self.assertIsNone(reviewed_step_for("What should I write next to the original matrix before row reduction?"))

    def test_reviewed_hint_works_when_verification_is_rate_limited(self):
        version = {"id": uuid4(), "index_key": "test", "outline": [], "pack_title": "IITM BS · Linear Algebra"}
        row = {"id": uuid4(), "title": "Linear Algebra", "locator": "Page 75", "body": "Checked definition", "topics": [],
               "scope": "reading", "effective": None, "expires": None}
        with (patch.dict("os.environ", {"GEMINI_API_KEY": "configured"}),
              patch("tutor.answers.index_for", return_value=None),
              patch("tutor.reading_steps.find_reading", return_value=row),
              patch("tutor.answers.check_cooldown", side_effect=GeminiBackoff(datetime.now(timezone.utc))),
              patch("tutor.answers.generate") as provider):
            reply = answer(version, "What is the row echelon form", [], "ask")
        provider.assert_not_called()
        self.assertEqual(reply['status'], 'answered')
        self.assertIn('first nonzero entry', reply['paragraphs'][0]['text'])
        self.assertEqual(reply['citations'][0]['locator'], 'Page 75')
        self.assertEqual(reply['models']['guard_strategy'], 'reviewed-reading')

    def test_identical_rejected_draft_does_not_spend_another_verification_call(self):
        rejected = Draft.model_validate({'paragraphs': [{'text': 'What answer do you get?', 'passage_ids': ['source']}]})
        calls = []

        def verify(*_):
            calls.append('verify')
            return Verdict(supported=False, reason='Give a concrete step.')

        result = checked_draft({'question': 'How do I start?', 'evidence': [{'id': 'source'}]}, 'test-writer',
                               lambda *_: rejected, verifier=verify)
        self.assertIsNone(result)
        self.assertEqual(calls, ['verify'])

    def test_reviewed_step_rejects_a_draft_that_drops_the_concrete_clue(self):
        generic = Draft.model_validate({'paragraphs': [{'text': 'What expression would you write?', 'passage_ids': ['source']}]})
        with patch('tutor.answers.generate', return_value=generic) as provider:
            draft = checked_draft({'question': 'How do I find the norm?', 'evidence': [{'id': 'source'}]}, 'test-writer',
                                  lambda _stage, call, *args: call(*args), max_attempts=1, required_phrases=('square root',))
        self.assertIsNone(draft)
        provider.assert_called_once()
        self.assertIs(provider.call_args.args[0], Draft)

    def test_focused_math_hint_uses_the_fine_tuned_writer_and_checked_reading(self):
        step = step_for("A matrix has seven columns and rank four. How do I find its nullity?")
        self.assertIn("rank 4 and column count 7", step.question)
        rewritten = "What equation would you write after substituting the given rank and column count?"
        with patch("tutor.space_writer.predict", return_value=rewritten) as predict:
            draft = generate(Draft, "space:example/student-tutor", "Give a hint", {
                "evidence": [{"id": "other"}, {"id": "theorem"}],
                "reading_step": {"question": step.question, "citation": "theorem"},
            })
        self.assertEqual(predict.call_args.args[1], step.question)
        self.assertEqual(draft.paragraphs[0].text, rewritten)
        self.assertEqual(draft.paragraphs[0].passage_ids, ["theorem"])
        self.assertIsNone(step_for("State the rank-nullity theorem."))
        self.assertIsNone(step_for("How do I clear entries above the pivot?"))
        self.assertIn("each original equation", step_for("How do I check my pair in x + y = 3 and 2x + y = 5?").question)

    def test_focused_clues_leave_the_result_for_the_learner(self):
        self.assertIn("homogeneous system", step_for("How do I tell whether two vectors are linearly independent?").question)
        self.assertIn("homogeneous system", step_for("Are (1, 2) and (2, 4) linearly independent?").question)
        self.assertIn("crossing out", step_for("Which row should I use for a determinant when it has two zeros?").question)
        self.assertIn("right-hand side", step_for("What equation do I use to find the kernel of this matrix?").question)
        self.assertIn("‘However’", polity_step_for("What happens after the President returns an ordinary bill?").question)
        self.assertIn("ordinary legal right", polity_step_for("Compare the scope of Articles 32 and 226.").question)
        self.assertIn("denominator", polity_step_for("What majority does Article 368 require?").question)
        self.assertIsNone(polity_step_for("Can the President return a Money Bill?"))

    def test_repair_changes_the_prompt_but_keeps_the_same_cited_reading(self):
        step = step_for("How do I tell whether two vectors are linearly independent?")
        with patch("tutor.space_writer.predict", return_value="What system would you form from the coefficient columns? [1]") as predict:
            draft = generate(Draft, "space:example/student-tutor", "Give a hint", {
                "question": "How do I tell whether two vectors are linearly independent?",
                "evidence": [{"id": "source", "text": "Set up a homogeneous system.", "locator": "Page 130"}],
                "reading_step": {"question": step.question, "citation": "source"},
                "repair": "Give one specific action.",
            })
        system, user = predict.call_args.args
        self.assertIn("Revise", system)
        self.assertEqual(json.loads(user)["suggested_clue"], step.question)
        self.assertEqual(json.loads(user)["fix_for_this_hint"], "Give one specific action.")
        self.assertEqual(draft.paragraphs[0].passage_ids, ["source"])

    def test_a_timed_out_prediction_only_retries_the_fine_tuned_model(self):
        title = "space:example/student-tutor"
        backup = "hf:example/backup:auto"
        reply = {"paragraphs": [{"text": "What do you see after substitution?", "passage_ids": ["source"]}]}
        for retry in (reply, httpx.ReadTimeout("still busy")):
            with self.subTest(retry=type(retry).__name__):
                with patch.dict("os.environ", {"HF_TUTOR_FALLBACK_MODEL": backup}), \
                        patch("tutor.space_writer.draft_hint", side_effect=[httpx.ReadTimeout("busy"), retry]) as hosted, \
                        patch("tutor.answers.hf_writer") as alternate:
                    if isinstance(retry, httpx.ReadTimeout):
                        with self.assertRaises(httpx.ReadTimeout):
                            checked_draft({"question": "How do I start?", "evidence": [{"id": "source"}]}, title,
                                          lambda _stage, action, *args: action(*args))
                    else:
                        draft = checked_draft({"question": "How do I start?", "evidence": [{"id": "source"}]}, title,
                                              lambda _stage, action, *args: action(*args),
                                              verifier=lambda *_: Verdict(supported=True, reason="Verified"))
                        self.assertEqual(draft.model_dump(), reply)
                self.assertEqual(hosted.call_count, 2)
                alternate.assert_not_called()

    def test_tutor_space_returns_a_draft_with_a_real_selected_citation(self):
        def route(request):
            if request.method == "POST":
                data = json.loads(request.content)["data"]
                self.assertIn("one short, open question", data[0])
                self.assertEqual(json.loads(data[1])["readings"][1]["source"], 2)
                self.assertNotIn("actual-id", data[1])
                return httpx.Response(200, json={"event_id": "a" * 32})
            self.assertTrue(request.url.path.endswith("/" + "a" * 32))
            return httpx.Response(200, text='event: complete\ndata: ["What changes after substitution? [2]"]\n\n')

        with httpx.Client(base_url="https://fixture.example", transport=httpx.MockTransport(route)) as session:
            with patch("tutor.space_writer.client", return_value=session):
                draft = generate(Draft, "space:Example/fine-tune", "Give a hint", {
                    "question": "Where do I start?", "evidence": [
                        {"locator": "Page 1", "text": "First example", "id": "first"},
                        {"locator": "Page 2", "text": "Substitution example", "id": "actual-id"},
                    ],
                })
        self.assertEqual(draft.paragraphs[0].text, "What changes after substitution?")
        self.assertEqual(draft.paragraphs[0].passage_ids, ["actual-id"])

    def test_router_preserves_pinned_provider_and_strict_draft_schema(self):
        paragraphs = [{"text": "Condition on event B.", "passage_ids": ["source-id"]}]

        def complete(request):
            self.assertEqual(str(request.url), "https://router.huggingface.co/v1/chat/completions")
            payload = json.loads(request.content)
            self.assertEqual(payload["model"], "Qwen/Qwen3.6-35B-A3B:coreweave")
            self.assertEqual(payload["reasoning_effort"], "none")
            self.assertEqual(payload["response_format"], {"type": "json_schema", "json_schema": {
                "name": "Draft", "schema": Draft.model_json_schema(), "strict": True,
            }})
            return httpx.Response(200, json={
                "id": "test-completion", "created": 0, "model": "Qwen/Qwen3.6-35B-A3B",
                "choices": [{"index": 0, "finish_reason": "stop", "message": {
                    "role": "assistant", "content": json.dumps({"paragraphs": paragraphs}),
                }}],
            })

        with httpx.Client(base_url="https://router.huggingface.co/v1", transport=httpx.MockTransport(complete)) as router:
            with patch("tutor.answers.hf_router", return_value=router), patch.dict("os.environ", {"HF_ANSWER_REASONING_EFFORT": "none"}):
                draft = generate(Draft, "hf:Qwen/Qwen3.6-35B-A3B:coreweave", "Cite the reading.", {"question": "Which group?"})
        self.assertEqual(draft.model_dump(), {"paragraphs": paragraphs})
