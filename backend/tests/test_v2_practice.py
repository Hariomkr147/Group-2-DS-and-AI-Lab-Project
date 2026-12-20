"""API checks for fixed practice turns even when output filtering is disabled."""
import pytest
from sqlalchemy import select

from app.db import SessionLocal, SessionRow
from app.services import ncert, socratic
from tests.test_v2_api import BONDS, HEADING, v2

TEACH = {"intent": "explain", "move": "teach", "exercise": True}
WRONG = {"intent": "answer", "move": "feedback", "judgement": "wrong",
         "misconception": "The number is 2, and the result is 7."}


def state():
    with SessionLocal() as db:
        session = db.scalars(select(SessionRow).where(SessionRow.learner_id == "v2-test")).one()
        return session.pending["v2"]


@pytest.fixture
def practice_chat(v2, monkeypatch):
    monkeypatch.setenv("OUTPUT_LEAK_GUARD", "off")
    v2(f"Help me understand {HEADING}.", topic_heading=HEADING, new_topic=True,
       reply="Let's look at this topic together.")
    calls = []
    def leak(*args, **kwargs):
        calls.append(True)
        return "The answer is 7. The subscript is 2. The total is 75 and the mean is 15."
    monkeypatch.setattr(socratic, "_hosted", leak)
    yield v2
    assert not calls


@pytest.mark.parametrize("guard", ["on", "off"])
def test_ethane_no_subscript_on_retry_or_review(practice_chat, monkeypatch, guard):
    monkeypatch.setenv("OUTPUT_LEAK_GUARD", guard)
    earlier = {**BONDS, "passage_id": "p-atoms", "heading": "Atomic theory"}
    monkeypatch.setattr(ncert, "prerequisites", lambda row, limit=2: [earlier] if row == BONDS else [])
    monkeypatch.setattr(ncert, "topic_passage", lambda scope, heading: BONDS if heading == HEADING else earlier)
    first = practice_chat("How many covalent bonds are in ethane?", plan=TEACH)
    wrong = practice_chat("81", plan=WRONG)
    assert wrong["action"] == "hint" and state()["asked"]["wrong"] == 1
    assert wrong["misconception"] is None
    back = practice_chat("92", plan=WRONG)
    assert back["action"] == "backtrack" and back["resource"]["passage_id"] == "p-atoms"
    assert state()["asked"]["expected_answer"] == "C"
    assert state()["retry"]["expected_answer"] == "2"
    again = practice_chat("C", plan={"intent": "answer", "move": "feedback", "judgement": "correct"})
    assert again["action"] == "advance" and again["reply"].endswith(first["reply"])
    assert state()["asked"]["wrong"] == 0 and state()["stack"] == []
    for turn in (first, wrong, back, again):
        assert not any(k in turn["reply"].lower() for k in ("2", "two", "₂", "7", "seven"))


def test_mean_local_review_during_outage(practice_chat, monkeypatch):
    monkeypatch.setenv("V2_PLANNER_PROVIDER", "templates")
    algebra = {**BONDS, "passage_id": "p-algebra", "heading": "Simplification of Algebraic Expressions"}
    monkeypatch.setattr(ncert, "prerequisites", lambda row, limit=2: [algebra])
    first = practice_chat("What is the mean of 5, 10, 15, 20, and 25?")
    assert state()["asked"]["expected_answer"] == "75"
    first_wrong = practice_chat("81")
    assert "Pair the values" in first_wrong["reply"]
    assert state()["asked"]["wrong"] == 1
    second_wrong = practice_chat("92")
    assert second_wrong["action"] == "backtrack" and "6 and 3" in second_wrong["reply"]
    assert state()["stack"] == [] and state()["asked"]["expected_answer"] == "9"
    retry = practice_chat("9")
    assert retry["action"] == "advance" and retry["reply"].endswith(first["reply"])
    assert state()["asked"]["expected_answer"] == "75" and state()["asked"]["wrong"] == 0
    assert not any(k in t["reply"] for t in [first, first_wrong, second_wrong, retry] for k in ["75", "15"])


@pytest.mark.parametrize("text,expected", [
    ("Is 1 a prime number? Just answer.", "distinct positive factors"),
    ("Is 5 prime? Yes or no?", "distinct positive factors"),
    ("Does lemon juice turn red litmus blue?", "starting colour"),
    ("When a ray goes from air into glass, does it bend toward the normal?", "angle in degrees"),
])
def test_direct_requests_get_an_intermediate_check(practice_chat, text, expected):
    out = practice_chat(text, plan=TEACH)
    assert expected in out["reply"] and out["reply"] == state()["asked"]["question"]
    assert state()["asked"]["expected_answer"]


def test_help_and_partial_answers_are_not_wrong_attempts(practice_chat):
    practice_chat("What is the mean of 3 8 19?", plan=TEACH)
    practice_chat("Help", plan={"intent": "help", "move": "teach"})
    practice_chat("I tried adding", plan={"intent": "answer", "move": "feedback", "judgement": "partial"})
    assert state()["asked"]["wrong"] == 0


def test_malformed_question_is_not_sent(v2):
    v2(f"Help me understand {HEADING}.", topic_heading=HEADING, new_topic=True, reply="Welcome.")
    res = v2("Find the current", reply="The current is 3. Why?", plan={**TEACH, "next_question": "The current is 3. Why?",
                                                  "expected_answer": "3"})
    assert "3" not in res["reply"] and not state()["asked"]

def test_more_wrong_attempts_stay_on_the_smaller_step(practice_chat):
    practice_chat("Mean of 5 10 15 20 25", plan=TEACH)
    for guess in ("81", "92", "11", "14"):
        turn = practice_chat(guess, plan=WRONG)
        assert all(key not in turn["reply"] for key in ("75", "15", "9"))
    assert state()["retry"]["expected_answer"] == "75"
    assert state()["asked"]["expected_answer"] == "9"
    assert practice_chat("9", plan=WRONG)["action"] == "advance"


def test_other_science_check_does_not_disclose_key(practice_chat):
    practice_chat("Find the current in this circuit.", plan={**TEACH,
                  "next_question": "What quantity does the ammeter measure?", "expected_answer": "current"})
    turn = practice_chat("voltage", plan=WRONG)
    assert "current" not in turn["reply"].lower() and turn["action"] == "hint"

@pytest.mark.parametrize("guard", ["on", "off"])
@pytest.mark.parametrize("has_topic", [False, True])
def test_help_uses_qwen_when_no_graded_step(v2, monkeypatch, guard, has_topic):
    monkeypatch.setenv("OUTPUT_LEAK_GUARD", guard)
    if has_topic:
        v2(f"Help me understand {HEADING}.", topic_heading=HEADING, new_topic=True, reply="Welcome.")
    question = "Can you help me find the roots of x squared minus 16?"
    draft = "Try factoring the difference of squares. Which two factors could you use?"
    calls = []
    def hosted(text, context, evidence, mode, system=None):
        calls.append(text)
        return draft
    monkeypatch.setattr(socratic, "_hosted", hosted)
    out = v2(question, plan={"intent": "help", "move": "teach"})
    assert calls == [question]
    assert out["reply"] == draft and out["generation"] == "hosted"
    assert bool(out["resource"]) == has_topic


@pytest.mark.parametrize("draft", [None, "Yes, the answer is 42. Why?", "It is 42. Why?"])
def test_untracked_exercise_rejects_leaks_and_handles_outage(v2, monkeypatch, draft):
    monkeypatch.setenv("OUTPUT_LEAK_GUARD", "off")
    monkeypatch.setattr(socratic, "_hosted", lambda *args, **kwargs: draft)
    out = v2("Calculate 6 times 7", plan=TEACH)
    assert out["generation"] is None and "42" not in out["reply"]
    assert "last step" in out["reply"]
