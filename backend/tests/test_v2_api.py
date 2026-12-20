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
    monkeypatch.setattr(ncert, "prerequisites", lambda row, limit=2: [])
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


def test_v2_sends_no_conversation_memory(v2, monkeypatch):
    """v2 has no conversation memory: even with TUTOR_MEMORY on, the reply writer sees only the topic and the plan."""
    monkeypatch.setenv("TUTOR_MEMORY", "full")
    contexts = []

    def hosted(text, context, evidence, mode, system=None):
        contexts.append(context)
        return f"Carbon atoms share electron pairs, reply {len(contexts)}. Which atoms share them here?"
    monkeypatch.setattr(socratic, "_hosted", hosted)
    v2(f"Help me understand {HEADING}.", topic_heading=HEADING, new_topic=True)
    v2("explain that again", plan={"intent": "explain", "move": "teach", "reason": "Asked again."})
    context = contexts[-1]
    assert context.startswith("Topic: ") and "Tutor plan: " in context
    assert not any(word in context for word in ("Recent chat", "Learner so far", "Notes from earlier", "Student: "))


def test_switch_is_off_by_default(monkeypatch):
    monkeypatch.delenv("TUTOR_VERSION", raising=False)
    assert not tutor_v2.enabled()


@pytest.mark.usefixtures("output_guard_on")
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

    menu = v2("let's switch to another topic", plan={"intent": "switch", "move": "show_menu", "reason": "x"},
              reply="Sure, let's pick something new. What would you like?")
    assert menu["label"] == "on_topic" and "outside this course" not in menu["reply"]
    assert menu["reply"].startswith("Sure, let's pick something new.\n\nWhich topic would you like")

    with SessionLocal() as db:
        answers = db.scalars(select(AnswerRow.correct).where(AnswerRow.learner_id == "v2-test")
                             .order_by(AnswerRow.id)).all()
        saved = db.get(LearnerStateRow, ("v2-test", "ncert"))
    assert answers == [False, True]
    assert saved.topic["passage_id"] == "p-bonds"


def test_confident_answer_request_skips_the_planner(v2, monkeypatch):
    from app.services import guardrails
    monkeypatch.setenv("V2_TFIDF_ROUTER", "on")
    monkeypatch.setattr(guardrails, "classify_input", lambda *a: ("answer_request", "supported"))
    out = v2("just give me the answer")
    assert out["action"] == "redirect" and out["label"] == "answer_request"


def test_tfidf_router_is_off_by_default(v2, monkeypatch):
    from app.services import guardrails
    monkeypatch.delenv("V2_TFIDF_ROUTER", raising=False)

    def not_called(*a):
        raise AssertionError("the TF-IDF router ran")
    monkeypatch.setattr(guardrails, "classify_input", not_called)
    out = v2("just give me the answer", plan={"intent": "answer_request", "move": "redirect", "reason": "x"})
    assert out["action"] == "redirect"


QUESTION = "How many covalent bonds are in ethane?"
ASK = {"intent": "other", "move": "ask", "next_question": QUESTION, "expected_answer": "7",
       "reason": "The learner gave a polite compliment, so we warmly acknowledge it and ask a question."}


def test_ask_answers_the_message_before_the_question(v2, monkeypatch):
    sent = []

    def hosted(text, context, evidence, mode, system=None):
        sent.append((context, system))
        if len(sent) == 1:
            return "Carbon atoms share electron pairs to form covalent bonds."
        return "Thank you, that's kind of you! Let's put that carbon bonding to use. What do you think?"
    monkeypatch.setattr(socratic, "_hosted", hosted)
    v2(f"Help me understand {HEADING}.", topic_heading=HEADING, new_topic=True)
    out = v2("You are very nice tutor", plan=ASK)
    assert out["action"] == "probe"
    assert out["reply"] == ("Thank you, that's kind of you! Let's put that carbon bonding to use.\n\n" + QUESTION)
    context, system = sent[-1]
    assert "Planner's note: The learner gave a polite compliment" in context
    assert "Reply to the student's message naturally" in system          # the ask goal, not explain


@pytest.mark.usefixtures("output_guard_on")
def test_ask_falls_back_when_the_draft_shows_the_answer_or_the_model_is_down(v2, monkeypatch):
    drafts = ["Carbon atoms share electron pairs to form covalent bonds.", "Thanks! Ethane has 7 bonds.", None]
    monkeypatch.setattr(socratic, "_hosted", lambda *a, **kw: drafts.pop(0) if drafts else "Carbon shares electrons.")
    v2(f"Help me understand {HEADING}.", topic_heading=HEADING, new_topic=True)
    assert v2("You are very nice tutor", plan=ASK)["reply"] == "Let's try one.\n\n" + QUESTION
    assert v2("thanks again", plan=ASK)["reply"] == "Let's try one.\n\n" + QUESTION


def test_a_reason_naming_the_answer_is_not_passed_on(v2, monkeypatch):
    sent = []
    monkeypatch.setattr(socratic, "_hosted", lambda text, context, *a, **kw: sent.append(context) or "Thank you!")
    v2(f"Help me understand {HEADING}.", topic_heading=HEADING, new_topic=True)
    v2("You are very nice tutor", plan={**ASK, "reason": "Ask it; the answer is 7."})
    assert "Planner's note" not in sent[-1]


def test_asking_the_pending_question_again_keeps_its_wrong_count(v2, monkeypatch):
    monkeypatch.setattr(socratic, "_hosted", lambda *a, **kw: "Thank you!")
    v2(f"Help me understand {HEADING}.", topic_heading=HEADING, new_topic=True)
    v2("ok", plan=ASK)
    v2("8", plan={"intent": "answer", "move": "feedback", "judgement": "wrong", "reason": "x"})
    v2("You are very nice tutor", plan=ASK)
    with SessionLocal() as db:
        from app.db import SessionRow
        session = db.scalars(select(SessionRow).where(SessionRow.learner_id == "v2-test")).first()
        assert session.pending["v2"]["asked"]["wrong"] == 1


def test_clarify_and_menu_answer_the_message_first(v2, monkeypatch):
    sent = []

    def hosted(text, context, evidence, mode, system=None):
        sent.append((context, system))
        return ("Carbon atoms share electron pairs." if len(sent) == 1
                else "Thank you, that's kind of you! I'm glad this is helping. Shall we go on?")
    monkeypatch.setattr(socratic, "_hosted", hosted)
    v2(f"Help me understand {HEADING}.", topic_heading=HEADING, new_topic=True)
    out = v2("You are very nice tutor", plan={"intent": "other", "move": "clarify", "reason": "A kind remark."})
    assert out["reply"] == ("Thank you, that's kind of you! I'm glad this is helping.\n\nDo you want me to explain "
                            f"about “{ncert.topic_title(HEADING)}” again, give you a hint, or try a question?")
    context, system = sent[-1]
    assert "Planner's note: A kind remark." in context and "list of topics after your reply" in system
    menu = v2("hello! show me the topics", plan={"intent": "switch", "move": "show_menu", "reason": "x"})
    assert menu["reply"].startswith("Thank you, that's kind of you! I'm glad this is helping.\n\nWhich topic")


@pytest.mark.usefixtures("output_guard_on")
def test_clarify_is_sent_alone_when_the_lead_in_fails(v2, monkeypatch):
    drafts = ["Carbon atoms share electron pairs.", "Let's check that idea.",           # topic, then the ask
              None, "Thanks! The answer is 7.", "Is that a question?"]                  # the three lead-ins
    monkeypatch.setattr(socratic, "_hosted", lambda *a, **kw: drafts.pop(0))
    v2(f"Help me understand {HEADING}.", topic_heading=HEADING, new_topic=True)
    v2("ok", plan=ASK)                                       # pending question, key 7
    clarify = {"intent": "other", "move": "clarify", "reason": "x"}
    for _ in range(3):                                       # model down, answer shown, only a question
        assert v2("hmm", plan=clarify)["reply"].startswith("Do you want me to explain")


UNSOURCED_PLAN = {"intent": "explain", "move": "teach", "reason": "A maths question with no matching section."}


def test_study_question_with_no_topic_is_taught_without_a_passage(v2):
    out = v2("what is 1 + 1?", plan=UNSOURCED_PLAN,
             reply="Adding means putting two groups together. Hold up one finger, then one more. How many now?")
    assert out["action"] == "explain" and out["resource"] is None
    assert out["reply"].startswith("Adding means putting two groups together.")


@pytest.mark.parametrize("draft", ["1 + 1 is 2.", "How many do you think?", None])
def test_unsourced_reply_that_states_the_result_or_only_asks_gets_the_fixed_reply(v2, monkeypatch, draft):
    from app.services.v2 import policy
    monkeypatch.setenv("OUTPUT_LEAK_GUARD", "on")
    monkeypatch.setattr(socratic, "_hosted", lambda *a, **kw: draft)        # None: the model is down
    out = v2("what is 1 + 1?", plan=UNSOURCED_PLAN)
    assert out["reply"] == policy.UNSOURCED_FALLBACK


CHAT_PLAN = {"intent": "other", "move": "teach", "reason": "A greeting."}


def test_chit_chat_with_no_topic_is_answered_by_qwen(v2, monkeypatch):
    sent = []

    def hosted(text, context, evidence, mode, system=None):
        sent.append((context, evidence, system))
        return "Hello! Ask me anything from your chapter, or pick a topic to start."
    monkeypatch.setattr(socratic, "_hosted", hosted)
    out = v2("hello", plan=CHAT_PLAN)
    assert out["reply"] == "Hello! Ask me anything from your chapter, or pick a topic to start."
    assert out["action"] == "ask" and out["resource"] is None
    context, evidence, system = sent[-1]
    assert context.startswith("Topic: none open") and "No topic is open yet" in evidence
    assert "invite them to ask a question or pick a topic" in system


def test_chit_chat_gets_the_topic_menu_when_qwen_is_down(v2, monkeypatch):
    monkeypatch.setattr(socratic, "_hosted", lambda *a, **kw: None)
    assert v2("hello", plan=CHAT_PLAN)["reply"].startswith("Which topic")


MENU = ["4.0 CHAPTER INTRO", HEADING, "4.2 VERSATILE NATURE OF CARBON"]


def test_the_planner_picks_from_the_menu_it_is_shown(v2, monkeypatch):
    """A wording code does not read as a pick goes to the planner with the menu; its menu_item opens the topic
    without a textbook search."""
    from app.schemas import ChapterTopics
    from app.services.v2 import planner
    monkeypatch.setattr(ncert, "catalogue", lambda grade, subject: [
        ChapterTopics(grade=10, subject="science", book_code="jesc1", chapter=4, title="Carbon", topics=MENU)])
    monkeypatch.setattr(ncert, "rank", lambda *a, **kw: pytest.fail("searched the textbook"))
    prompts = []
    real = planner._prompt
    monkeypatch.setattr(planner, "_prompt", lambda inp, repair=None: prompts.append(real(inp, repair)) or prompts[-1])
    v2("menu please", plan={"intent": "switch", "move": "show_menu", "reason": "Menu."}, reply="Sure.")
    out = v2("hmm, I'd go for the covalent one", reply="Carbon shares electrons.",
             plan={"intent": "switch", "move": "teach", "menu_item": 2, "reason": "Picked from the menu."})
    assert '"menu": [{"n": 1' in prompts[-1]
    assert out["action"] == "explain" and out["resource"]["passage_id"] == "p-bonds"
