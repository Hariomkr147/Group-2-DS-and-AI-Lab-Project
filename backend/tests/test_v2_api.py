"""v2 through the API (TUTOR_VERSION=v2), with fakes for the corpus, the planner model and Qwen."""
import json

import pytest
from sqlalchemy import select

from app.db import AnswerRow, LearnerStateRow, SessionLocal
from app.services import llm, ncert, socratic
from app.services.v2 import tutor as tutor_v2

CHAPTER = {"grade": 10, "subject": "science", "book_code": "jesc1", "chapter": 4}
HEADING = "4.1 BONDING IN CARBON – THE COVALENT BOND"
BONDS = {**CHAPTER, "passage_id": "p-bonds", "heading": HEADING, "physical_page": 3, "score": 0.8,
         "source_url": "https://ncert.nic.in/textbook/pdf/jesc104.pdf",
         "content": "Carbon shares electrons with other atoms to form covalent bonds. Ethane is C2H6."}


@pytest.fixture
def v2(ncert_client, monkeypatch):
    monkeypatch.setenv("TUTOR_VERSION", "v2")
    monkeypatch.setenv("V2_PLANNER_PROVIDER", "gemini")
    monkeypatch.setattr(ncert, "topic_passage", lambda scope, heading: BONDS if heading == HEADING else None)
    monkeypatch.setattr(ncert, "cited_passage", lambda chapter, pid: BONDS)
    monkeypatch.setattr(ncert, "rank", lambda *a, **kw: [])
    monkeypatch.setattr(ncert, "graph_prerequisites", lambda row, limit=2: [])
    monkeypatch.setattr(ncert, "topic_concepts", lambda topic: [])
    monkeypatch.setattr(ncert, "catalogue", lambda grade, subject: [])
    plans, hosted = [], []

    class FakeGemini:
        model = "fake-gemini"

        def generate(self, prompt, system, max_tokens):
            return json.dumps(plans.pop(0))
    monkeypatch.setattr(llm, "get_provider", lambda name=None: FakeGemini())
    monkeypatch.setattr(socratic, "_hosted", lambda text, context, evidence, mode, system=None: hosted.pop(0))
    response = ncert_client.post("/sessions", json={"learner_id": "v2-test", "course_id": "ncert", "chapter": CHAPTER})
    path = f"/sessions/{response.json()['session_id']}/messages"

    def send(text, plan=None, reply=None, **body):
        if plan:
            plans.append(plan)
        if reply:
            hosted.append(reply)
        out = ncert_client.post(path, json={"text": text, **body})
        assert out.status_code == 200, out.text
        assert not plans, "the planner was not called"
        return out.json()
    return send


def test_switch_is_off_by_default(monkeypatch):
    monkeypatch.delenv("TUTOR_VERSION", raising=False)
    assert not tutor_v2.enabled()


def test_ethane_chat_through_v2(v2):
    first = v2(f"Help me understand {HEADING}.", reply="Carbon atoms share electron pairs. What do you know already?",
               topic_heading=HEADING, new_topic=True)
    assert first["action"] == "explain" and first["resource"]["passage_id"] == "p-bonds"

    ask = v2("explain ethane", plan={"intent": "explain", "move": "teach", "reason": "Asked about ethane.",
                                     "next_question": "How many covalent bonds are in ethane?",
                                     "expected_answer": "7"},
             reply="Ethane has two carbons and six hydrogens. What do you think?")
    assert ask["reply"].endswith("How many covalent bonds are in ethane?")

    # The planner wrongly says "correct"; the numbers are compared in code.
    wrong = v2("8", plan={"intent": "answer", "move": "feedback", "judgement": "correct", "reason": "x"},
               reply="You're on the right track! Count the bond between the two carbons once.")
    assert wrong["action"] == "hint" and wrong["reply"].startswith("Not quite yet.")
    assert "right track" not in wrong["reply"]

    right = v2("7", plan={"intent": "answer", "move": "feedback", "judgement": "correct", "reason": "x"},
               reply="Six C-H bonds and one C-C bond.")
    assert right["action"] == "done" and right["reply"].startswith("Yes, that's right.")

    menu = v2("let's switch to another topic", plan={"intent": "switch", "move": "show_menu", "reason": "x"})
    assert menu["label"] == "on_topic" and "outside this course" not in menu["reply"]

    with SessionLocal() as db:
        answers = db.scalars(select(AnswerRow.correct).where(AnswerRow.learner_id == "v2-test")
                             .order_by(AnswerRow.id)).all()
        saved = db.get(LearnerStateRow, ("v2-test", "ncert"))
    assert answers == [False, True]
    assert saved.topic["passage_id"] == "p-bonds"


def test_confident_answer_request_skips_the_planner(v2, monkeypatch):
    from app.services import guardrails
    monkeypatch.setattr(guardrails, "classify_input", lambda *a: ("answer_request", "supported"))
    out = v2("just give me the answer")
    assert out["action"] == "redirect" and out["label"] == "answer_request"
