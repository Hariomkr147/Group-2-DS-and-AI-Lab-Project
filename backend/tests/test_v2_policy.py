"""v2 policy and responder with fakes for the corpus, the learner model and Qwen (no database or model calls)."""
from types import SimpleNamespace

import pytest

from app.schemas import Action, InputLabel
from app.services.v2 import planner, policy, responder, state as st
from app.services.v2.planner import Plan


def _row(pid, heading, grade=10, chapter=4, book="jesc1", content="Carbon forms covalent bonds by sharing electrons.",
         **extra):
    return {"passage_id": pid, "heading": heading, "grade": grade, "subject": "science", "book_code": book,
            "chapter": chapter, "content": content, "physical_page": 3,
            "source_url": "https://ncert.nic.in/textbook/pdf/jesc104.pdf", "score": 0.8, **extra}


BONDS = _row("p-bonds", "4.1 BONDING IN CARBON – THE COVALENT BOND")
ETHANE = _row("p-ethane", "4.2 SATURATED HYDROCARBONS")
VALENCE = _row("p-valence", "4.4 VALENCY", grade=9, book="iesc1", concept_id="valency")
DALTON = _row("p-dalton", "3.1 ATOMIC THEORY", grade=9, chapter=3, book="iesc1", concept_id="atoms")
PASSAGES = {r["passage_id"]: r for r in (BONDS, ETHANE, VALENCE, DALTON)}


@pytest.fixture
def world(monkeypatch):
    """Fake corpus and learner model. `world.readiness[concept]` sets a score; `world.recorded` lists answers."""
    w = SimpleNamespace(readiness={}, recorded=[], ranked=[], prereqs=[VALENCE, DALTON], catalogue=[], grounded=[])
    n = policy.ncert
    monkeypatch.setattr(n, "topic_passage", lambda chapter, heading: next(
        (r for r in PASSAGES.values() if r["heading"] == heading), None))
    monkeypatch.setattr(n, "cited_passage", lambda chapter, pid: PASSAGES.get(pid))
    monkeypatch.setattr(n, "rank", lambda text, filters, limit=5, chapters=False: w.ranked)
    monkeypatch.setattr(n, "graph_enabled", lambda: True)
    monkeypatch.setattr(n, "graph_prerequisites", lambda row, limit=2: list(w.prereqs))
    monkeypatch.setattr(n, "topic_concepts", lambda topic: ["covalent_bond"])
    monkeypatch.setattr(n, "catalogue", lambda grade, subject: w.catalogue)
    lm = policy.learner_model
    monkeypatch.setattr(lm, "record", lambda db, l, c, s, concept, ok, graph=(): w.recorded.append((concept, ok, graph)))
    monkeypatch.setattr(lm, "concept_readiness", lambda db, l, c, concept: w.readiness.get(concept))
    monkeypatch.setattr(lm, "stats", lambda db, l, c, concept: (1 if concept in w.readiness else 0, 0))
    monkeypatch.setattr(lm, "readiness", lambda db, l, c, concept: w.readiness[concept])
    monkeypatch.setattr(policy.mastery_policy, "threshold", lambda db, concept: 0.7)
    monkeypatch.setattr(st, "recent_turns", lambda db, session, limit=100: [])

    def grounded(text, context, passage, *, mode="explain", previous_reply="", problem="", calculation="",
                 system=None, focus_query=None, history=None):
        w.grounded.append({"context": context, "mode": mode, "passage": passage["passage_id"], "system": system,
                           "focus_query": focus_query, "history": history})
        return w.qwen, "hosted", ""
    w.qwen = "Each carbon shares electrons. What do you notice?"
    monkeypatch.setattr(responder.socratic, "grounded", grounded)
    return w


SESSION = SimpleNamespace(id="s1", learner_id="l1", course_id="ncert", pending={"scope": {"grade": 10, "subject": "science",
                          "book_code": "jesc1", "chapter": 4}}, stack=[], current_concept=None, target_concept=None)


def _asked(question="How many covalent bonds are in ethane?", answer="7") -> st.State:
    s = st.State()
    s.open_topic(st.Topic.from_passage(BONDS))
    s.ask(question, answer)
    return s


def _turn(s, text, plan, **kw):
    g = policy.gather(None, SESSION, s, text, **kw)
    move = policy.apply(None, SESSION, s, plan, g)
    return g, move, responder.respond(s, move, text)


# Gather

def test_gather_offers_graph_prerequisites_and_searches_no_topics(world, monkeypatch):
    monkeypatch.setattr(policy.ncert, "rank", lambda *a, **k: pytest.fail("topic search before the plan"))
    s = st.State()
    s.open_topic(st.Topic.from_passage(BONDS))
    g = policy.gather(None, SESSION, s, "tell me about saturated hydrocarbons")
    kinds = [(o.kind, o.topic.passage_id) for o in g.inp.options]
    assert kinds == [("prerequisite", "p-valence"), ("prerequisite", "p-dalton")]
    assert "step_back" in g.inp.allowed and g.inp.topic_excerpt.startswith("Carbon")


def test_a_new_topic_is_searched_after_the_plan_leaving_out_poor_matches(world):
    world.ranked = [_row("p-ex", "1. Ethane, with the molecular formula C H has"), {**DALTON, "score": 0.3}, ETHANE]
    s = st.State()
    s.open_topic(st.Topic.from_passage(BONDS))
    _turn(s, "tell me about saturated hydrocarbons", Plan(intent="explain", move="teach", new_topic=True))
    assert s.topic.passage_id == "p-ethane"


def test_no_step_back_without_any_prerequisites(world, monkeypatch):
    world.prereqs = []
    monkeypatch.setattr(policy.ncert, "_query", lambda statement, scope, **extra: [])   # no embedding match either
    g = policy.gather(None, SESSION, _asked(), "no idea")
    assert "step_back" not in g.inp.allowed


def test_embedding_prerequisites_when_the_graph_has_none(world, monkeypatch):
    world.prereqs = []
    calls = []

    def query(statement, scope, **extra):
        calls.append(statement is policy.ncert._PREREQUISITES)
        return [{**DALTON, "score": 0.6}] if statement is policy.ncert._PREREQUISITES else []
    monkeypatch.setattr(policy.ncert, "_query", query)
    g = policy.gather(None, SESSION, _asked(), "no idea")
    assert calls == [True] and "step_back" in g.inp.allowed
    assert [(o.kind, o.topic.passage_id) for o in g.inp.options] == [("prerequisite", "p-dalton")]


# The chat that went wrong, through v2

@pytest.mark.usefixtures("output_guard_on")
def test_wrong_number_is_judged_in_code_recorded_and_not_praised(world):
    world.qwen = "You're on the right track! Think about the bond between the two carbons. How many are there?"
    s = _asked()
    plan = Plan(intent="answer", move="feedback", judgement="correct", misconception="counted the C-C bond twice")
    _, move, reply = _turn(s, "8", plan)
    assert world.recorded == [("10-science-jesc1-4", False, ["covalent_bond"])]   # code overrode "correct"
    assert move.action == Action.HINT and s.asked.wrong == 1
    assert reply.reply.startswith("Not quite yet.") and "right track" not in reply.reply
    assert "counted the C-C bond twice" in world.grounded[0]["context"]


@pytest.mark.usefixtures("output_guard_on")
def test_answer_key_never_shown_in_a_hint(world):
    world.qwen = "There are 7 bonds in all."
    s = _asked()
    _, _, reply = _turn(s, "8", Plan(intent="answer", move="feedback", judgement="wrong"))
    assert "7" not in reply.reply and reply.generation == "extractive"


def test_correct_answer_moves_on_with_the_planners_question_word_for_word(world):
    world.qwen = "Six C-H bonds and one C-C bond make seven. Can you think of methane?"
    s = _asked()
    plan = Plan(intent="answer", move="feedback", judgement="correct",
                next_question="How many covalent bonds are in methane?", expected_answer="4")
    _, move, reply = _turn(s, "7", plan)
    assert reply.reply.startswith("Yes, that's right.")
    assert reply.reply.endswith("How many covalent bonds are in methane?") and "Can you think" not in reply.reply
    assert s.asked.expected_answer == "4" and world.recorded[-1][1] is True


def test_second_wrong_answer_steps_back_to_a_weak_prerequisite_even_on_a_hint_plan(world):
    world.readiness = {"valency": 0.4, "atoms": 0.9}
    s = _asked()
    s.answered(False)
    _, move, reply = _turn(s, "8", Plan(intent="answer", move="feedback", judgement="wrong"))
    assert move.action == Action.BACKTRACK and s.topic.passage_id == "p-valence" and s.stack[0].passage_id == "p-bonds"
    assert "earlier idea" in reply.reply and "did not ask" in world.grounded[0]["context"]


def test_second_wrong_answer_steps_back_to_an_untried_prerequisite_on_a_hint_plan(world):
    world.readiness = {"atoms": 0.9}                                     # valency untried: checked, as in v1
    s = _asked()
    s.answered(False)
    _, move, _ = _turn(s, "8", Plan(intent="answer", move="feedback", judgement="wrong"))
    assert move.action == Action.BACKTRACK and s.topic.passage_id == "p-valence"


def test_wrong_answers_never_step_back_to_a_known_prerequisite(world):
    world.readiness = {"valency": 0.9, "atoms": 0.95}
    s = _asked()
    s.answered(False)
    _, move, _ = _turn(s, "8", Plan(intent="answer", move="step_back", option=None, judgement="wrong"))
    assert move.action == Action.HINT and not s.in_detour


# Earlier chat for the reply model (V2_HISTORY)

def test_previous_turn_is_sent_on_the_same_topic_when_on(world, monkeypatch):
    monkeypatch.setenv("V2_HISTORY", "previous")
    world.qwen = "Count the bonds around each carbon. How many does one carbon make?"
    s = _asked()
    _turn(s, "8", Plan(intent="answer", move="feedback", judgement="wrong"))
    assert "Previous turn" not in world.grounded[0]["context"]          # nothing before the first turn
    _turn(s, "i dont get it", Plan(intent="help", move="hint"))
    assert world.grounded[1]["context"].endswith(
        "Previous turn:\nStudent: 8\nTutor: Not quite yet. Count the bonds around each carbon. "
        "How many does one carbon make?")


def test_previous_turn_is_not_sent_when_off(world, monkeypatch):
    monkeypatch.delenv("V2_HISTORY", raising=False)
    s = _asked()
    _turn(s, "8", Plan(intent="answer", move="feedback", judgement="wrong"))
    _turn(s, "i dont get it", Plan(intent="help", move="hint"))
    assert "Previous turn" not in world.grounded[1]["context"] and world.grounded[1]["history"] is None


def test_previous_turn_is_not_sent_after_a_step_back(world, monkeypatch):
    monkeypatch.setenv("V2_HISTORY", "previous")
    world.readiness = {"valency": 0.4, "atoms": 0.9}
    s = _asked()
    _turn(s, "8", Plan(intent="answer", move="feedback", judgement="wrong"))
    _, move, _ = _turn(s, "9", Plan(intent="answer", move="feedback", judgement="wrong"))
    assert move.action == Action.BACKTRACK and "Previous turn" not in world.grounded[1]["context"]


HISTORY = [("learner", "what is a covalent bond?"), ("tutor", "Atoms share electrons. What do they share?"),
           ("learner", "  "), ("tutor", "x" * 1500)]


def test_chat_history_is_sent_as_chat_messages(world, monkeypatch):
    monkeypatch.setenv("V2_HISTORY", "chat")
    s = _asked()
    g = policy.gather(None, SESSION, s, "8")
    move = policy.apply(None, SESSION, s, Plan(intent="answer", move="feedback", judgement="wrong"), g)
    responder.respond(s, move, "8", HISTORY)
    sent = world.grounded[0]
    assert sent["history"][:2] == [{"role": "user", "content": "what is a covalent bond?"},
                                   {"role": "assistant", "content": "Atoms share electrons. What do they share?"}]
    assert len(sent["history"]) == 3 and sent["history"][2]["content"] == "x" * 1500   # sent whole
    assert "Previous turn" not in sent["context"]                       # one form of history at a time


@pytest.mark.parametrize("value", ["off", "previous", "bogus"])
def test_chat_history_is_not_sent_unless_chat(world, monkeypatch, value):
    monkeypatch.setenv("V2_HISTORY", value)
    s = _asked()
    g = policy.gather(None, SESSION, s, "8")
    move = policy.apply(None, SESSION, s, Plan(intent="answer", move="feedback", judgement="wrong"), g)
    responder.respond(s, move, "8", HISTORY)
    assert world.grounded[0]["history"] is None


def test_step_back_waits_until_the_learner_is_stuck(world):
    s = _asked()
    g = policy.gather(None, SESSION, s, "don't know")
    first = policy.apply(None, SESSION, s, Plan(intent="help", move="step_back", option=1), g)
    assert first.action == Action.HINT and not s.in_detour                # one help request is not stuck
    second = policy.apply(None, SESSION, s, Plan(intent="help", move="step_back", option=2), g)
    assert second.action == Action.BACKTRACK and s.topic.passage_id == "p-dalton"   # the planner's choice


def test_stuck_steps_back_even_when_the_planner_gives_a_hint(world):
    world.readiness = {"valency": 0.9, "atoms": 0.95}                    # known prerequisites still count when stuck
    s = _asked()
    g = policy.gather(None, SESSION, s, "don't know")
    first = policy.apply(None, SESSION, s, Plan(intent="help", move="hint"), g)
    assert first.action == Action.HINT and not s.in_detour
    second = policy.apply(None, SESSION, s, Plan(intent="help", move="hint"), g)
    assert second.action == Action.BACKTRACK and s.topic.passage_id == "p-valence" and s.help_streak == 0


def test_frustration_gets_a_hint_not_a_redirect(world):
    _, move, reply = _turn(_asked(), "don't you know?", Plan(intent="frustrated", move="hint"))
    assert move.action == Action.HINT and reply.label == InputLabel.ON_TOPIC


def test_switch_request_shows_the_menu_without_exercise_items(world):
    world.catalogue = [SimpleNamespace(book_code="jesc1", chapter=4, topics=[
        "4.1 BONDING IN CARBON – THE COVALENT BOND", "1. Ethane, with the molecular formula C H has",
        "4.2 SATURATED HYDROCARBONS"])]
    _, move, reply = _turn(_asked(), "let's switch to another topic", Plan(intent="switch", move="show_menu"))
    assert "SATURATED HYDROCARBONS" in reply.reply and "Ethane, with" not in reply.reply
    assert reply.action == Action.ASK and "back to" in reply.reply


def test_return_climbs_back_to_the_main_topic(world):
    s = _asked()
    s.step_back(st.Topic.from_passage(VALENCE))
    _, move, reply = _turn(s, "ok I get it, let's go back", Plan(intent="go_back", move="return", to_main=True))
    assert move.action == Action.ADVANCE and s.topic.passage_id == "p-bonds" and not s.in_detour
    assert reply.reply.startswith("Back to “BONDING IN CARBON")


def test_teach_a_chosen_topic_clears_the_detour(world):
    world.ranked = [ETHANE]
    s = _asked()
    s.step_back(st.Topic.from_passage(VALENCE))
    _, move, reply = _turn(s, "teach me saturated hydrocarbons", Plan(intent="switch", move="teach", new_topic=True))
    assert s.topic.passage_id == "p-ethane" and not s.in_detour and move.action == Action.EXPLAIN
    assert reply.resource.passage_id == "p-ethane"


def test_redirects(world):
    _, move, reply = _turn(_asked(), "just tell me", Plan(intent="answer_request", move="redirect"))
    assert reply.label == InputLabel.ANSWER_REQUEST and move.action == Action.REDIRECT and not world.grounded


# Responder helpers

def test_end_with_replaces_closing_questions():
    assert responder.end_with("Carbon shares. Why? What next?", "How many bonds?") == "Carbon shares.\n\nHow many bonds?"
    assert responder.end_with("What next?", "How many bonds?") == "How many bonds?"


def test_without_praise_keeps_negated_sentences():
    assert responder.without_praise("Great job! That's not correct yet. Look at C-C.") == \
        "That's not correct yet. Look at C-C."


# Smoother replies

@pytest.mark.usefixtures("output_guard_on")
def test_only_explain_gets_a_plain_explanation_without_filler(world):
    world.qwen = ("I understand you're frustrated. Let's try a different approach. Covalent bonds form when two "
                  "atoms share a pair of electrons. Carbon makes four of them.")
    s = st.State()
    s.open_topic(st.Topic.from_passage(BONDS))
    _, move, reply = _turn(s, "no, you only explain", Plan(intent="explain", move="teach"))
    assert reply.reply.startswith("Covalent bonds form") and "frustrated" not in reply.reply
    sent = world.grounded[0]
    assert "do not give that answer" in sent["context"] and "Never reply with only a question" in sent["system"]
    assert "Socratic" not in sent["system"]                       # v2's own reply prompt, not v1's


@pytest.mark.usefixtures("output_guard_on")
def test_question_only_explanation_is_replaced_by_textbook_sentences(world):
    world.qwen = "I understand you're frustrated. What do you think happens when two atoms share electrons?"
    s = st.State()
    s.open_topic(st.Topic.from_passage(BONDS))
    _, _, reply = _turn(s, "no, you only explain", Plan(intent="explain", move="teach"))
    assert reply.reply == "Carbon forms covalent bonds by sharing electrons." and reply.generation == "extractive"


def test_frustration_brief_never_names_feelings(world):
    s = st.State()
    s.open_topic(st.Topic.from_passage(BONDS))
    _turn(s, "this is useless", Plan(intent="frustrated", move="teach"))
    assert "frustrat" not in world.grounded[0]["context"].lower()


def test_section_topics_come_before_the_chapter_title_page(world):
    world.ranked = [_row("p-ch", "CHAPTER4 Carbon and its Compounds"), ETHANE]
    s = st.State()
    _turn(s, "teach me carbon compounds", Plan(intent="explain", move="teach", new_topic=True))
    assert s.topic.passage_id == "p-ethane"


def test_planner_prompt_reads_only_explain_as_explain():
    assert "'you only explain'" in planner.SYSTEM and "is explain, not frustrated" in planner.SYSTEM


def _searches(monkeypatch, found):
    """ncert.rank finding nothing in the class and `found` in every class; returns the filters searched."""
    searched = []

    def rank(text, filters, limit=5, chapters=False):
        searched.append(dict(filters))
        return [] if "grade" in filters else found
    monkeypatch.setattr(policy.ncert, "rank", rank)
    return searched


def test_a_new_topic_widens_to_every_class_when_the_class_has_none(world, monkeypatch):
    early = _row("p-add", "1.2 ADDITION", grade=6, book="femh1", score=0.9)
    searched = _searches(monkeypatch, [early])
    s = st.State()
    _turn(s, "what is 1 + 1?", Plan(intent="explain", move="teach", new_topic=True, source="model"))
    assert searched == [{"grade": 10, "subject": "science"}, {"subject": "science"}]
    assert s.topic.passage_id == "p-add"


@pytest.mark.parametrize("text, plan", [
    ("hi", Plan(intent="other", move="teach", source="model")),            # Qwen replies; nothing to look up
    ("ok", Plan(intent="understood", move="teach", source="model")),
    ("7", Plan(intent="answer", move="feedback", judgement="correct", source="model")),
    ("why?", Plan(intent="explain", move="teach", source="model")),        # about the open topic
    ("hint", Plan(intent="help", move="hint", source="model")),
])
def test_no_topic_search_unless_the_planner_asks_for_a_new_topic(world, monkeypatch, text, plan):
    searched = _searches(monkeypatch, [ETHANE])
    s = _asked() if plan.intent != "other" else st.State()
    _turn(s, text, plan)
    assert searched == []


def test_the_fallback_rules_search_the_class_but_never_widen(world, monkeypatch):
    searched = _searches(monkeypatch, [ETHANE])
    _turn(st.State(), "what is 1 + 1?", Plan(intent="explain", move="teach", source="rules"))
    assert searched == [{"grade": 10, "subject": "science"}]


def test_no_wider_search_when_the_class_has_a_match(world, monkeypatch):
    searched = []
    monkeypatch.setattr(policy.ncert, "rank", lambda text, filters, limit=5, chapters=False:
                        searched.append(dict(filters)) or [BONDS])
    s = st.State()
    _turn(s, "covalent bonds", Plan(intent="explain", move="teach", new_topic=True, source="model"))
    assert searched == [{"grade": 10, "subject": "science"}] and s.topic.passage_id == "p-bonds"
