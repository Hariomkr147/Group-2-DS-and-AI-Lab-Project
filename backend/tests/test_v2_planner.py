"""v2 state and planner, with a fake model: no database, network or Gemini key needed."""
import json
from types import SimpleNamespace

import pytest

from app.services import llm
from app.services.v2 import planner, state as st

CH4 = {"grade": 10, "subject": "science", "book_code": "jesc1", "chapter": 4}
CH9 = {"grade": 9, "subject": "science", "book_code": "iesc1", "chapter": 4}
BONDS = st.Topic(passage_id="p-bonds", heading="4.1 BONDING IN CARBON – THE COVALENT BOND", chapter=CH4)
VALENCE = st.Topic(passage_id="p-valence", heading="4.4 VALENCY", chapter=CH9)


def _asked() -> st.State:
    s = st.State()
    s.open_topic(BONDS)
    s.ask("How many covalent bonds are in ethane?", "7")
    return s


def _input(message, s, options=(), **kw) -> planner.PlanInput:
    options = list(options)
    has_pre = any(o.kind == "prerequisite" for o in options)
    return planner.PlanInput(message=message, state=s, options=options,
                             allowed=st.allowed_moves(s, has_prerequisites=has_pre), **kw)


class FakeModel:
    def __init__(self, reply):
        self.reply, self.prompts = reply, []
        self.model = "fake"

    def generate(self, prompt, system, max_tokens):
        self.prompts.append(prompt)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply)


@pytest.fixture
def model(monkeypatch):
    def use(reply):
        fake = FakeModel(reply)
        monkeypatch.setenv(planner.ENV, "gemini")
        monkeypatch.setattr(llm, "get_provider", lambda name=None: fake)
        return fake
    return use


# State

def test_state_transitions_keep_detour_and_answer_key():
    s = _asked()
    assert s.mode == "asked" and s.asked.expected_answer == "7"
    s.answered(False)
    assert s.asked.wrong == 1 and s.mode == "asked"
    s.step_back(VALENCE)
    assert s.topic == VALENCE and s.stack == [BONDS] and s.asked is None and s.in_detour
    assert s.main_topic == BONDS
    s.go_back()
    assert s.topic == BONDS and not s.in_detour and s.mode == "teaching"


def test_ask_needs_a_topic():
    with pytest.raises(ValueError):
        st.State().ask("q", "a")


def test_allowed_moves_follow_the_state():
    assert set(st.allowed_moves(st.State())) == {"teach", "show_menu", "clarify", "redirect"}
    s = _asked()
    assert "feedback" in st.allowed_moves(s) and "return" not in st.allowed_moves(s)
    assert "step_back" in st.allowed_moves(s, has_prerequisites=True)
    s.step_back(VALENCE)
    assert "return" in st.allowed_moves(s) and "feedback" not in st.allowed_moves(s)


def test_save_and_load_mirror_session_columns():
    session = SimpleNamespace(pending={"scope": {"grade": 10}}, stack=[], current_concept=None, target_concept=None)
    s = _asked()
    s.step_back(VALENCE)
    st.save(session, s)
    assert session.pending["scope"] == {"grade": 10}                # v1 keys are left alone
    assert session.stack == [BONDS.model_dump()]                    # same shape as a v1 stack entry
    assert session.current_concept == VALENCE.concept_id and session.target_concept == BONDS.concept_id
    assert st.load(session) == s
    session.pending = {"v2": {"mode": "nonsense"}}
    assert st.load(session) == st.State()                           # an unreadable state starts clean


# Plan check

def test_check_rejects_moves_not_allowed_and_options_not_offered():
    inp = _input("hello", st.State())
    assert "not allowed" in planner.check(planner.Plan(intent="answer", move="feedback"), inp)
    assert "not offered" in planner.check(planner.Plan(intent="switch", move="teach", option=3), inp)
    assert planner.check(planner.Plan(intent="switch", move="show_menu"), inp) is None


def test_check_needs_an_answer_key_with_every_question():
    s = st.State()
    s.open_topic(BONDS)
    bad = planner.Plan(intent="practice", move="ask", next_question="How many bonds in methane?")
    assert planner.check(bad, _input("quiz me", s))
    good = bad.model_copy(update={"expected_answer": "4"})
    assert planner.check(good, _input("quiz me", s)) is None


def test_check_keeps_redirect_for_abuse_answer_requests_and_off_course():
    s = _asked()
    switch = planner.Plan(intent="switch", move="redirect")
    assert "redirect is only" in planner.check(switch, _input("let's switch topic", s))


@pytest.mark.parametrize("message", ["what is 1+1?", "what is 1 + 3 + 5?", "3 x 4", "solve 2x = 6"])
def test_check_never_redirects_maths_as_off_course(message):
    off = planner.Plan(intent="off_course", move="redirect")
    assert "off_course" in planner.check(off, _input(message, st.State()))


def test_check_never_redirects_a_message_the_router_scopes_as_supported():
    off = planner.Plan(intent="off_course", move="redirect")
    assert planner.check(off, _input("tell me about magnets", st.State(), router_scope="supported"))
    assert planner.check(off, _input("who won the match yesterday?", st.State(), router_scope="unsupported")) is None
    assert planner.check(off, _input("who won the match yesterday?", st.State())) is None


def test_maths_redirected_as_off_course_falls_back_to_the_menu(model):
    model({"intent": "off_course", "move": "redirect", "reason": "x"})
    p = planner.plan(_input("what is 1+1?", st.State()))
    assert p.source == "rules" and p.move == "show_menu"


def test_step_back_only_to_an_offered_prerequisite():
    s = _asked()
    options = [planner.Option(kind="topic", topic=VALENCE), planner.Option(kind="prerequisite", topic=VALENCE)]
    inp = _input("don't know", s, options)
    assert planner.check(planner.Plan(intent="help", move="step_back", option=1), inp)
    assert planner.check(planner.Plan(intent="help", move="step_back", option=2), inp) is None


# Model planner and fallback

def test_parse_reads_fenced_json_and_ignores_a_model_set_source():
    p = planner.parse('```json\n{"intent": "help", "move": "hint", "source": "rules"}\n```')
    assert p.move == "hint" and p.source == "model"
    assert planner.parse("I think it's a hint") is None
    assert planner.parse('{"intent": "dance", "move": "hint"}') is None


def test_model_judges_wrong_answer_and_prompt_carries_the_answer_key(model):
    fake = model({"intent": "answer", "move": "feedback", "judgement": "wrong",
                  "misconception": "counted the C-C bond twice", "reason": "The count is off by one."})
    p = planner.plan(_input("8", _asked(), numeric=True))
    assert (p.source, p.move, p.judgement) == ("model", "feedback", "wrong")
    sent = json.loads(fake.prompts[0])
    assert sent["state"]["expected_answer"] == "7" and sent["message"] == "8"


def test_frustration_is_not_answered_as_abuse(model):
    model({"intent": "frustrated", "move": "hint", "reason": "Learner is frustrated; give a simpler step."})
    p = planner.plan(_input("don't you know?", _asked()))
    assert p.intent == "frustrated" and p.move == "hint"


def test_switch_without_a_topic_redirected_by_the_model_falls_back_to_the_menu(model):
    model({"intent": "switch", "move": "redirect", "reason": "x"})
    s = st.State()
    s.open_topic(BONDS)
    p = planner.plan(_input("I am not comfortable with this topic. let's switch to another topic", s,
                            router_intent="topic_switch"))
    assert p.source == "rules" and p.move == "show_menu"


def test_model_down_uses_rules(model):
    model(RuntimeError("quota"))
    p = planner.plan(_input("8", _asked(), numeric=True))
    assert (p.source, p.intent, p.move) == ("rules", "answer", "feedback")


def test_rules_only_when_planner_is_off(monkeypatch):
    monkeypatch.setenv(planner.ENV, "templates")
    monkeypatch.setattr(llm, "get_provider", lambda name=None: pytest.fail("no model call when off"))
    p = planner.plan(_input("give me the answer", _asked(), router_intent="answer_request"))
    assert p.move == "redirect" and p.intent == "answer_request"


def test_trace_never_shows_the_answer_key(model, monkeypatch):
    model({"intent": "answer", "move": "feedback", "judgement": "wrong", "reason": "The answer is 7, not 8.",
           "next_question": "How many C-H bonds?", "expected_answer": "6"})
    events = []
    monkeypatch.setattr(planner.trace, "emit", lambda *a, **kw: events.append((a, kw)))
    planner.plan(_input("8", _asked(), numeric=True))
    (args, kw), = [e for e in events if e[0][0] == "planner"]
    assert "7" not in args[2] and kw["data"]["reason"] == "" and "expected_answer" not in kw["data"]


def test_plan_log_writes_one_json_line(model, monkeypatch, tmp_path):
    model({"intent": "help", "move": "hint", "reason": "Stuck."})
    path = tmp_path / "plans.jsonl"
    monkeypatch.setenv("V2_PLAN_LOG", str(path))
    planner.plan(_input("no idea", _asked()), session_id="s1")
    row = json.loads(path.read_text(encoding="utf-8"))
    assert row["session_id"] == "s1" and row["plan"]["move"] == "hint" and row["input"]["message"] == "no idea"
