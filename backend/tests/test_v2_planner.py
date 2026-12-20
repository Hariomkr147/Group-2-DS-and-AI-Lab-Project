"""v2 state and planner, with a fake model: no database, network or Gemini key needed."""
import json
from pathlib import Path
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
        reply = self.reply
        if isinstance(reply, list):    # one reply per call, the last one repeating
            reply = reply[min(len(self.prompts), len(reply)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply)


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


def test_maths_redirected_as_off_course_falls_back_to_teaching_it(model):
    model({"intent": "off_course", "move": "redirect", "reason": "x"})
    p = planner.plan(_input("what is 1+1?", st.State()))
    assert (p.source, p.intent, p.move, p.option) == ("rules", "explain", "teach", None)


# Rules with the router off: cues in the message, and teaching before the menu

@pytest.mark.parametrize("message, intent", [
    ("just give me the answer", "answer_request"), ("let's switch to another topic", "topic_switch"),
    ("I don't understand", "hint_request"), ("can I get a hint?", "hint_request"),
    ("give an example", "example_request"), ("ok got it", "understood"),
    ("what is a covalent bond?", "explanation_request"), ("explain valency", "explanation_request"),
    ("hello", "uncertain"), ("carbon shares electrons", "uncertain")])
def test_cue_intent(message, intent):
    assert planner.cue_intent(message) == intent


def test_rules_teach_a_matched_topic_rather_than_the_menu():
    options = [planner.Option(kind="topic", topic=VALENCE)]
    p = planner.rules(_input("tell me about valency", st.State(), options))
    assert (p.move, p.option) == ("teach", 1)


def test_rules_teach_a_study_question_with_no_match_and_menu_only_for_nothing_to_go_on():
    assert planner.rules(_input("why is the sky blue?", st.State())).move == "teach"
    assert planner.rules(_input("hello", st.State())).move == "show_menu"


def test_rules_with_a_topic_open():
    s = st.State()
    s.open_topic(BONDS)
    assert planner.rules(_input("I'm stuck", s)).move == "hint"
    assert planner.rules(_input("why does carbon share electrons?", s)).move == "teach"
    assert (planner.rules(_input("next", s)).intent, planner.rules(_input("next", s)).move) == ("understood", "teach")
    assert planner.rules(_input("hmm", s)).move == "clarify"


def test_rules_read_a_text_reply_to_a_question_as_an_answer():
    p = planner.rules(_input("seven bonds", _asked()))
    assert (p.intent, p.move) == ("answer", "feedback")
    assert planner.rules(_input("give me a hint", _asked())).move == "hint"


def test_step_back_to_a_topic_option_is_only_a_warning():
    s = _asked()
    options = [planner.Option(kind="topic", topic=VALENCE), planner.Option(kind="prerequisite", topic=VALENCE)]
    inp = _input("don't know", s, options)
    problem = planner.check(planner.Plan(intent="help", move="step_back", option=1), inp)
    assert problem and not problem.blocking
    assert planner.check(planner.Plan(intent="help", move="step_back", option=2), inp) is None


def test_redirect_and_unrunnable_plans_stay_blocking():
    s = _asked()
    assert planner.check(planner.Plan(intent="switch", move="redirect"), _input("let's switch", s)).blocking
    assert planner.check(planner.Plan(intent="off_course", move="redirect"), _input("3 x 4", s)).blocking
    assert planner.check(planner.Plan(intent="practice", move="ask"), _input("quiz me", s)).blocking


# Model planner and fallback

def test_parse_reads_fenced_json_and_ignores_a_model_set_source():
    p = planner.parse('```json\n{"intent": "help", "move": "hint", "source": "rules"}\n```')
    assert p.move == "hint" and p.source == "model"
    assert planner.parse("I think it's a hint") is None
    assert planner.parse('{"intent": "dance", "move": "hint"}') is None


def test_model_judges_wrong_answer_and_prompt_carries_the_answer_key(model):
    fake = model({"intent": "answer", "move": "feedback", "judgement": "wrong",
                  "misconception": "counted the C-C bond twice", "reason": "The count is off by one."})
    p = planner.plan(_input("8", _asked()))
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


def test_a_blocked_plan_is_sent_back_and_the_repaired_plan_is_used(model):
    fake = model([{"intent": "switch", "move": "redirect", "reason": "x"},
                  {"intent": "switch", "move": "show_menu", "reason": "No topic matched; show the list."}])
    p = planner.plan(_input("hello", st.State()))
    assert (p.source, p.intent, p.move) == ("model", "switch", "show_menu")
    assert len(fake.prompts) == 2 and "repair" not in json.loads(fake.prompts[0])
    repair = json.loads(fake.prompts[1])["repair"]
    assert repair["previous_plan"]["move"] == "redirect" and "redirect is only" in repair["rejected_because"]


def test_rules_decide_when_the_repair_is_blocked_too(model):
    fake = model({"intent": "switch", "move": "redirect", "reason": "x"})
    p = planner.plan(_input("hello", st.State()))
    assert p.source == "rules" and len(fake.prompts) == 2


def test_no_repair_when_the_plan_passes_or_only_has_warnings(model):
    s = _asked()
    options = [planner.Option(kind="prerequisite", topic=VALENCE)]
    fake = model({"intent": "help", "move": "step_back", "reason": "Stuck twice."})
    p = planner.plan(_input("no idea", s, options))
    assert (p.source, p.move, p.option) == ("model", "step_back", None) and len(fake.prompts) == 1


def test_a_question_without_its_key_is_dropped_but_the_move_kept(model):
    s = _asked()
    model({"intent": "help", "move": "hint", "next_question": "What does carbon share?", "reason": "x"})
    p = planner.plan(_input("no idea", s))
    assert (p.source, p.move, p.next_question, p.expected_answer) == ("model", "hint", None, None)


def test_model_down_uses_rules(model):
    model(RuntimeError("quota"))
    p = planner.plan(_input("8", _asked()))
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
    planner.plan(_input("8", _asked()))
    (args, kw), = [e for e in events if e[0][0] == "planner"]
    assert "7" not in args[2] and kw["data"]["reason"] == "" and "expected_answer" not in kw["data"]


def test_plan_log_writes_one_json_line(model, monkeypatch, tmp_path):
    model({"intent": "help", "move": "hint", "reason": "Stuck."})
    path = tmp_path / "plans.jsonl"
    monkeypatch.setenv("V2_PLAN_LOG", str(path))
    planner.plan(_input("no idea", _asked()), session_id="s1")
    row = json.loads(path.read_text(encoding="utf-8"))
    assert row["session_id"] == "s1" and row["plan"]["move"] == "hint" and row["input"]["message"] == "no idea"


# Debug trace of the plan stage

def _planner_events(monkeypatch):
    events = []
    monkeypatch.setattr(planner.trace, "emit", lambda stage, title, detail="", data=None:
                        events.append({"stage": stage, "title": title, "detail": detail, "data": data}))
    return events


def test_trace_shows_input_model_call_and_a_failed_check(model, monkeypatch):
    model({"intent": "switch", "move": "redirect", "reason": "x"})
    events = _planner_events(monkeypatch)
    s = st.State()
    s.open_topic(BONDS)
    planner.plan(_input("let's switch topic", s, router_intent="topic_switch"))
    stages = [e["stage"] for e in events]
    assert stages == ["planner_input", "planner_model", "planner_check", "planner_model", "planner_check", "planner"]
    assert events[0]["data"]["mode"] == "teaching" and "router_intent" not in events[0]["data"]
    assert events[0]["detail"].startswith("mode: teaching, prerequisites: 0, allowed: ")
    assert events[1]["data"]["ok"] and events[1]["data"]["elapsed_ms"] >= 0 and events[3]["data"]["repair"]
    assert not events[2]["data"]["passed"] and "sent back to the model" in events[2]["detail"]
    assert events[4]["title"] == "Classifier check (repair)" and "the rules decide" in events[4]["detail"]
    assert "failed a check twice (redirect is only for" in events[-1]["detail"]


def test_trace_names_the_bad_fields_of_an_unusable_reply(model, monkeypatch):
    model({"intent": "dance", "move": "hint"})
    events = _planner_events(monkeypatch)
    planner.plan(_input("8", _asked()))
    stages = [e["stage"] for e in events]
    assert "planner_check" not in stages
    (call,) = [e for e in events if e["stage"] == "planner_model"]
    assert not call["data"]["ok"] and "intent" in call["data"]["failure"]
    assert "no usable plan" in events[-1]["detail"]


def test_trace_reports_a_failed_call_and_the_planner_being_off(model, monkeypatch):
    model(RuntimeError("quota"))
    events = _planner_events(monkeypatch)
    planner.plan(_input("8", _asked()))
    assert "RuntimeError" in next(e for e in events if e["stage"] == "planner_model")["detail"]
    monkeypatch.setenv(planner.ENV, "templates")
    events.clear()
    planner.plan(_input("8", _asked()))
    assert next(e for e in events if e["stage"] == "planner_model")["data"]["failure"] == "off"
    assert "rules decided" not in events[-1]["detail"]


def test_debug_events_never_show_the_answer_key(model, monkeypatch):
    model({"intent": "help", "move": "step_back", "reason": "The answer is 7, not 8.",   # no prerequisite: fails
           "next_question": "How many C-H bonds are there in methane?", "expected_answer": "4231"})
    events = _planner_events(monkeypatch)
    planner.plan(_input("8", _asked()))
    checked = [e for e in events if e["stage"] == "planner_check"]
    assert len(checked) == 2 and not checked[0]["data"]["passed"]
    assert all("expected_answer" not in e["data"]["proposed"] for e in checked)
    text = json.dumps(events, ensure_ascii=False)
    assert "The answer is 7" not in text and "4231" not in text


def _line(ref):
    """The source line a `file:line function()` reference points at."""
    path, rest = ref.split(" ")[0].rsplit(":", 1)
    return (Path(__file__).parents[2] / path).read_text(encoding="utf-8").splitlines()[int(rest) - 1]


def test_references_point_at_the_code_that_decided(model, monkeypatch):
    model({"intent": "switch", "move": "redirect", "reason": "x"})
    events = _planner_events(monkeypatch)
    planner.plan(_input("hello", st.State()))
    checked = [e for e in events if e["stage"] == "planner_check"][0]
    assert checked["data"]["ref"].endswith("check()") and "rejected: " in checked["detail"] and ".py" not in checked["detail"]
    assert "redirect is only for" in _line(checked["data"]["ref"])
    final = events[-1]
    assert final["data"]["source"] == "rules" and "return move(" in _line(final["data"]["ref"])
    assert "decided by the rules" in final["detail"] and ".py" not in final["detail"]


def test_a_study_question_may_be_taught_with_no_topic_open():
    inp = _input("what is 1 + 1?", st.State())
    assert planner.check(planner.Plan(intent="explain", move="teach"), inp) is None


@pytest.mark.parametrize("message", ["hello", "ok", "42", "thanks"])
def test_teach_with_no_topic_open_is_not_rejected_for_chit_chat(message):
    """Qwen answers it instead (policy._open_chat)."""
    plan = planner.Plan(intent="other", move="teach")
    inp = _input(message, st.State())
    assert planner.check(plan, inp) is None and not planner.study_request(plan, inp)


@pytest.mark.parametrize("message, kw", [
    ("tell me about atoms", {}), ("3 x 4", {}), ("give an example of a metal", {}),
    ("I don't understand valency", {}), ("magnets", {"router_scope": "supported"})])
def test_a_study_message_is_a_study_request_whatever_its_intent(message, kw):
    assert planner.study_request(planner.Plan(intent="other", move="teach"), _input(message, st.State(), **kw))


def test_menu_item_must_be_on_the_menu():
    inp = _input("the 5th topic", st.State(), menu=["3.1 Zero", "3.2 Integers"])
    assert planner.check(planner.Plan(intent="switch", move="teach", menu_item=2), inp) is None
    assert planner.check(planner.Plan(intent="switch", move="teach", menu_item=5), inp).blocking
    assert planner.check(planner.Plan(intent="switch", move="show_menu", menu_item=1), inp).blocking
    assert planner.check(planner.Plan(intent="switch", move="teach", menu_item=1), _input("1", st.State())).blocking
