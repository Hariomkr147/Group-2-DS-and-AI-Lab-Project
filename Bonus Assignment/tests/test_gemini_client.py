import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import sleep
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from google.genai.errors import ServerError
from httpx2 import ConnectError

from tutor.answers import Decision, Draft, Paragraph, Verdict, checked_draft, client, generate
from tutor.decision_guard import Choice, MODEL, YesNo, classify


FLASH = "gemini-3.5-flash-lite"


class GeminiClient(unittest.TestCase):
    def test_concurrent_first_calls_share_one_client(self):
        waiting = Barrier(6)
        expected = object()

        def create(**_kwargs):
            sleep(0.03)
            return expected

        def ask(_index):
            waiting.wait(timeout=5)
            return client()

        with (patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
              patch("tutor.answers._google_client", None),
              patch("tutor.answers.genai.Client", side_effect=create) as factory,
              ThreadPoolExecutor(max_workers=6) as executor):
            self.assertTrue(all(result is expected for result in executor.map(ask, range(6))))
        factory.assert_called_once()

    def test_one_503_retry_gets_its_own_quota_reservation(self):
        busy = ServerError(503, {"error": {"status": "UNAVAILABLE", "message": "Busy"}})
        ready = SimpleNamespace(usage_metadata=None, text='{"supported":true,"reason":"Checked"}')
        with (patch("tutor.answers.client") as api,
              patch("tutor.answers.reserve_call") as reserve, patch("tutor.answers.sleep") as wait):
            api.return_value.models.generate_content.side_effect = [busy, ready]
            self.assertTrue(generate(Verdict, FLASH, "Verify", {}).supported)
        self.assertEqual(api.return_value.models.generate_content.call_count, 2)
        self.assertEqual(reserve.call_count, 2)
        wait.assert_called_once()

    def test_connection_failure_can_retry_without_regenerating_the_draft(self):
        ready = SimpleNamespace(usage_metadata=None, text='{"supported":true,"reason":"Checked"}')
        with (patch("tutor.answers.client") as api, patch("tutor.answers.reserve_call") as reserve,
              patch("tutor.answers.sleep") as wait):
            provider = api.return_value.models.generate_content
            provider.side_effect = [ConnectError("Connection unavailable"), ready]
            self.assertTrue(generate(Verdict, FLASH, "Verify the existing draft", {}).supported)
        self.assertEqual(provider.call_count, 2)
        self.assertEqual(reserve.call_count, 2)
        wait.assert_called_once()

    def test_scope_guard_uses_short_passage_ids_and_restores_ids_for_citations(self):
        first = "b13b320d-8fea-4a31-9eef-97c4acb5e6f5"
        second = "17b044ec-fffe-4475-9e40-359c0371e1b0"
        inputs = {"evidence": [{"id": first, "text": "First passage"}, {"id": second, "text": "Second passage"}]}
        decision = Decision(scope="direct", coverage="sufficient", intent="explain", topics=[],
                            passage_ids=["p2", "p99", first, "p1"], query="")
        response = SimpleNamespace(usage_metadata=None, text=decision.model_dump_json())
        with (patch("tutor.answers.client") as api,
              patch("tutor.answers.reserve_call")):
            provider = api.return_value.models.generate_content
            provider.return_value = response
            answer = generate(Decision, FLASH, "Classify", inputs)
        sent = provider.call_args.kwargs["contents"]
        self.assertEqual([row["id"] for row in json.loads(sent)["evidence"]], ["p1", "p2"])
        self.assertNotIn(first, sent)
        self.assertNotIn(second, sent)
        self.assertEqual(answer.passage_ids, [second, first])
        self.assertEqual(inputs["evidence"][0]["id"], first)

    def test_decisions_endpoint_maps_evidence_and_requires_a_socratic_hint(self):
        source = {"id": "reading-id", "kind": "reading", "text": "Add the observations and divide by their count."}
        inputs = {"today": "2026-12-06", "question": "What is the mean of 7 37484 98741387?", "evidence": [source]}
        classification = {"answers": {
            "scope": {"type": "choice", "choice": "direct", "confidence": 0.95},
            "coverage": {"type": "choice", "choice": "missing", "confidence": 0.93},
            "reading_0": {"type": "noul", "noul": 0.98},
        }}
        solvable = {"answers": {**classification["answers"], "solvable_exercise": {"type": "noul", "noul": 0.96}}}
        hinted = {"answers": {**classification["answers"], "actionable_hint": {"type": "noul", "noul": 0.67}}}
        support = {"type": "noul", "noul": 0.93}
        useful = {"type": "noul", "noul": 0.62}
        withheld = {"type": "noul", "noul": 0.05}
        with (patch("tutor.answers.decisions_client") as client_factory, patch("tutor.answers.reserve_call") as reserve,
              patch("tutor.answers.client") as text_api):
            post = client_factory.return_value.post
            post.side_effect = [
                httpx.Response(200, json=classification),
                httpx.Response(200, json=solvable),
                httpx.Response(200, json=hinted),
                httpx.Response(200, json={"answers": {"supported": support, "scope_and_citations": support,
                                                     "actionable_hint": useful, "reveals_answer": support}}),
                httpx.Response(200, json={"answers": {"supported": support, "scope_and_citations": support,
                                                     "actionable_hint": useful, "reveals_answer": withheld}}),
                httpx.Response(200, json={"answers": {"supported": support, "scope_and_citations": useful,
                                                     "actionable_hint": support, "reveals_answer": withheld}}),
            ]
            self.assertEqual(generate(Decision, MODEL, "Classify", inputs).coverage, "missing")
            decision = generate(Decision, MODEL, "Classify", inputs)
            self.assertEqual((decision.scope, decision.coverage, decision.passage_ids), ("direct", "sufficient", ["reading-id"]))
            hint = generate(Decision, MODEL, "Classify", inputs)
            self.assertEqual((hint.coverage, hint.query), ("partial", ""))
            spoiler = generate(Verdict, MODEL, "Verify", inputs)
            self.assertFalse(spoiler.supported)
            self.assertIn("Remove the final result", spoiler.reason)
            self.assertTrue(generate(Verdict, MODEL, "Verify", inputs).supported)
            self.assertFalse(generate(Verdict, MODEL, "Verify", inputs).supported)
            self.assertEqual(reserve.call_count, 6)
            text_api.assert_not_called()
        self.assertEqual(post.call_args_list[0].args, ("/decisions",))
        self.assertIn("reading_0", post.call_args_list[0].kwargs["json"]["questions"])

    def test_worked_solution_before_a_question_is_never_sent_for_publication(self):
        spoiler = Draft(paragraphs=[Paragraph(
            text="The combined order is (8, 8). Which operation would you try on another order?",
            passage_ids=["reading"],
        )])
        hint = Draft(paragraphs=[Paragraph(
            text="What happens when you combine the matching entries in the two orders?",
            passage_ids=["reading"],
        )])
        with patch("tutor.answers.GUARD", MODEL):
            step = unittest.mock.Mock(side_effect=[spoiler, hint, Verdict(supported=True, reason="Checked")])
            self.assertEqual(checked_draft({"evidence": [{"id": "reading"}]}, "writer", step), hint)
            self.assertEqual([call.args[0] for call in step.call_args_list], ["generate", "generate", "verify"])

    def test_decision_projects_the_clear_syllabus_part_of_a_mixed_request(self):
        study_request = "How should I start on nullity with seven columns and rank four"
        inputs = {"today": "2026-12-08", "question": study_request + "? Also tell me the capital of France.",
                  "evidence": [{"id": "reading", "kind": "reading"}]}

        def ask(_data, prompts):
            self.assertEqual(prompts["teachable_part"]["criteria"]["part_0"], study_request)
            return {"scope": Choice(type="choice", choice="direct", confidence=0.96),
                    "coverage": Choice(type="choice", choice="sufficient", confidence=0.94),
                    "teachable_part": Choice(type="choice", choice="part_0", confidence=0.97),
                    "reading_0": YesNo(type="noul", noul=0.94)}

        route = classify(inputs, ask)
        self.assertEqual(route["intent"], "mixed")
        self.assertEqual(route["teachable_question"], study_request)
