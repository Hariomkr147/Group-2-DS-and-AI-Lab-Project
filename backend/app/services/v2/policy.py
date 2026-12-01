"""v2 policy: what the planner may choose from, and the one move that follows from its checked plan.

Per turn, around the planner:
    gathered = gather(db, session, st, text, router_intent)      # options, allowed moves, the open topic's text
    p = planner.plan(gathered.inp, session.id)
    move = apply(db, session, st, p, gathered)                    # changes `st`; the caller saves it

Rules kept in code, whatever the plan says:
- Topic options are passages in the session's class and subject at or above ncert.MIN_SCORE. With none, a request
  to switch gets the topic menu rather than a guess.
- Prerequisite options come from the learning graph only. V2_EMBEDDING_PREREQUISITES=1 also allows v1's
  nearest-in-meaning fallback.
- A number answer to a number key is judged in code; otherwise the planner's judgement is used. Each judged
  answer is recorded for the learner model (AKT): on the chapter and on the topic's graph concepts, like v1.
- Step back only when the learner is stuck (ncert_path.STUCK_LIMIT help requests in a row) or got the question
  wrong ncert_path.WRONG_LIMIT times. After wrong answers, never to a prerequisite already known (readiness at or
  above its mastery_policy threshold). When wrong answers reach the limit and an answered prerequisite is below its
  threshold, code steps back even if the planner chose a hint. Otherwise a planner step back becomes a hint.
"""
import logging
import os
import re
from dataclasses import dataclass, field

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...db import AnswerPredictionRow, SessionRow
from ...schemas import Action, InputLabel
from .. import guardrails, learner_model, mastery_policy, misconception, ncert, ncert_path, socratic, trace
from . import planner, state as state_mod
from .planner import Option, Plan, PlanInput
from .state import State, Topic

log = logging.getLogger(__name__)

TOPIC_OPTIONS = 3
PREREQUISITE_OPTIONS = 3            # room to pick the weakest
MENU_TOPICS = 8
_EXERCISE_HEADING = re.compile(r"^\s*\d+\s*[.)]\s")   # "1. Ethane, with ...": an exercise item, not a topic

GAP, UNTRIED, KNOWN = 0, 1, 2       # how a prerequisite stands for this learner, in the order to teach them
_STANDING = {GAP: "gap", UNTRIED: "untried", KNOWN: "known"}

ABUSE_REPLY = ("Let's keep it respectful so we can keep learning. Tell me which part is confusing, "
               "or pick a topic, and we'll take it step by step.")
REDIRECTS = {"abusive": (ABUSE_REPLY, InputLabel.OFF_TOPIC),
             "answer_request": (socratic.REDIRECT_ANSWER, InputLabel.ANSWER_REQUEST),
             "off_course": (socratic.REDIRECT_OFF_TOPIC, InputLabel.OFF_TOPIC)}

# What the reply model is told for each intent when it teaches. It writes the words; code writes verdicts.
# Briefs say what to do, never how the learner feels: the model repeats such words back ("I understand you're
# frustrated").
_TEACH_BRIEF = {
    "explain": "The learner asked for an explanation, not questions. Teach the idea in two or three plain "
               "statements. End with no question, or one very easy check.",
    "example": "Give one short everyday example of the idea and say how the idea shows up in it.",
    "frustrated": "The last replies did not help. Explain the idea again more simply, with a familiar example, "
                  "in plain statements. Do not ask a question.",
    "help": "The learner could not answer. Explain the missing piece plainly in two or three statements.",
    "understood": "The learner is ready to go on. Teach the next small step of this topic in two or three statements.",
    "switch": "The learner chose this topic. Introduce it in two or three plain sentences.",
}
_TEACH_DEFAULT = "Explain the idea plainly in two or three sentences."
_CHAPTER_PAGE = re.compile(r"^\s*CHAPTER\s*\d+", re.I)   # a chapter's title page: little to teach from


@dataclass
class Gathered:
    inp: PlanInput
    passage: dict | None                                   # the open topic's text
    prerequisites: dict[str, dict] = field(default_factory=dict)   # passage_id -> graph row, for readiness


@dataclass
class Move:
    """What the responder does. `fixed` is sent as is; otherwise the reply model writes from `passage`."""
    action: Action
    label: InputLabel = InputLabel.ON_TOPIC
    passage: dict | None = None
    mode: socratic.TeachingMode = "explain"
    brief: str = ""                 # what is happening, for the reply model
    lead: str = ""                  # code-written opening: a verdict or a step back
    question: str | None = None     # the question the reply must end on (its key is in State.asked)
    fixed: str | None = None
    hidden: tuple[str, ...] = ()    # answers the reply must not show
    judgement: str | None = None
    misconception: str | None = None


# Gather

def gather(db: Session, session: SessionRow, st: State, text: str, router_intent: str | None = None,
           router_scope: str | None = None) -> Gathered:
    passage = passage_of(st.topic) if st.topic else None
    numeric = guardrails.numeric_answer(text)
    options = [] if numeric else _topic_options(text, state_mod.scope(session), st)
    rows = _prerequisite_rows(st, passage) if passage else []
    options += [Option(kind="prerequisite", topic=Topic.from_passage(r), concept_id=r.get("concept_id"),
                       excerpt=_excerpt(r)) for r in rows]
    inp = PlanInput(message=text, state=st, history=state_mod.recent_turns(db, session),
                    options=options, allowed=state_mod.allowed_moves(st, has_prerequisites=bool(rows)),
                    topic_excerpt=ncert.passage_text(passage) if passage else "",
                    numeric=numeric, router_intent=router_intent, router_scope=router_scope)
    return Gathered(inp, passage, {r["passage_id"]: r for r in rows})


def passage_of(topic: Topic) -> dict | None:
    """The whole topic (all its chunks), else the one chunk we stored. None when the corpus is unavailable."""
    try:
        return (ncert.topic_passage(topic.chapter, topic.heading)
                or ncert.cited_passage(topic.chapter, topic.passage_id))
    except HTTPException:
        return None


def _topic_options(text: str, scope: dict, st: State) -> list[Option]:
    filters = {k: scope[k] for k in ("grade", "subject") if scope.get(k)}
    try:
        rows = ncert.rank(text, filters, limit=TOPIC_OPTIONS * 2)
    except HTTPException:
        return []
    seen, options = {st.topic.heading} if st.topic else set(), []
    rows = sorted(rows, key=lambda r: bool(_CHAPTER_PAGE.match(r["heading"])))   # sections first; stable otherwise
    for row in rows:
        if row["score"] < ncert.MIN_SCORE or row["heading"] in seen or _EXERCISE_HEADING.match(row["heading"]):
            continue
        seen.add(row["heading"])
        options.append(Option(kind="topic", topic=Topic.from_passage(row), excerpt=_excerpt(row)))
        if len(options) == TOPIC_OPTIONS:
            break
    return options


def _prerequisite_rows(st: State, passage: dict) -> list[dict]:
    try:
        rows = ncert.graph_prerequisites(passage, PREREQUISITE_OPTIONS) if ncert.graph_enabled() else []
        if not rows and os.getenv("V2_EMBEDDING_PREREQUISITES", "").strip() == "1":
            rows = ncert.prerequisites(passage, PREREQUISITE_OPTIONS)
    except HTTPException:
        return []
    return ncert_path.new_ones(rows, passage, [t.model_dump() for t in st.stack])


def _excerpt(row: dict) -> str:
    return ncert.passage_text(row)[:planner.OPTION_CHARS] if row.get("content") else ""


# Apply

def apply(db: Session, session: SessionRow, st: State, p: Plan, g: Gathered) -> Move:
    st.help_streak = st.help_streak + 1 if p.intent in ("help", "frustrated") and st.topic else 0
    if st.asked and (p.move == "feedback" or (p.intent == "answer" and p.move in ("hint", "step_back"))):
        return _feedback(db, session, st, p, g)        # an answer is judged and recorded whatever the move
    if p.move == "redirect":
        reply, label = REDIRECTS[p.intent]
        return Move(Action.REDIRECT, label, fixed=reply)
    if p.move == "show_menu":
        return Move(Action.ASK, fixed=_menu(state_mod.scope(session), st))
    if p.move == "clarify":
        about = f" about “{st.topic.title}”" if st.topic else ""
        return Move(Action.ASK, fixed=f"Do you want me to explain{about} again, give you a hint, or try a question?")
    if p.move == "return":
        st.go_back(p.to_main)
        return _teach(st, "Back to “{title}”. ", "The learner finished the earlier idea and is back on this topic. "
                      "Link the earlier idea to this one in one sentence, then continue.", Action.ADVANCE, p)
    if p.move == "teach":
        chosen = p.chosen(g.inp)
        if chosen is not None and chosen.topic != st.topic:
            st.open_topic(chosen.topic)
        return _teach(st, "", _TEACH_BRIEF.get(p.intent, _TEACH_DEFAULT), Action.EXPLAIN, p)
    if p.move == "ask":
        st.ask(p.next_question, p.expected_answer)
        return Move(Action.PROBE, passage=g.passage, fixed=f"Let's try one: {p.next_question}")
    if p.move == "step_back":
        return (_step_back(db, session, st, p, g, _trigger(st))
                or _hint(st, p, g, "Stepping back is not needed yet: give one small clue on this topic instead."))
    return _hint(st, p, g)


def _teach(st: State, lead: str, brief: str, action: Action, p: Plan) -> Move:
    passage = passage_of(st.topic)
    if passage is None:
        return Move(Action.ASK, fixed="I can't open that topic right now. Pick a topic from the chapter list.")
    if p.next_question and p.expected_answer:
        st.ask(p.next_question, p.expected_answer)
    return Move(action, passage=passage, mode="explain", brief=brief, lead=lead.format(title=st.topic.title),
                question=p.next_question if st.asked else None)


def _hint(st: State, p: Plan, g: Gathered, brief: str = "") -> Move:
    if st.topic is None or g.passage is None:
        return Move(Action.ASK, fixed=_menu({}, st))
    hidden = (st.asked.expected_answer,) if st.asked else ()
    on = f"the question “{st.asked.question}”" if st.asked else f"the topic “{st.topic.title}”"
    return Move(Action.HINT, passage=g.passage, mode="hint", hidden=hidden,
                brief=brief or f"Give one small clue on {on}, without the answer.")


def _trigger(st: State) -> str | None:
    if st.asked and st.asked.wrong >= ncert_path.WRONG_LIMIT:
        return "wrong_answers"
    if st.help_streak >= ncert_path.STUCK_LIMIT:
        return "stuck"
    return None


def _feedback(db: Session, session: SessionRow, st: State, p: Plan, g: Gathered) -> Move:
    asked, text = st.asked, g.inp.message
    verdict = _judge(text, asked.expected_answer, p.judgement)
    if verdict is None:                                   # partial, or nothing we can judge: help, record nothing
        return _hint(st, p, g, "The learner's answer is partly there. Say which part is right, "
                               "then give one clue for the rest, without the answer.")
    _record(db, session, st.topic, verdict)
    st.answered(verdict)
    if verdict:
        if p.next_question and p.expected_answer:
            st.ask(p.next_question, p.expected_answer)
        return Move(Action.DONE if st.asked is None else Action.PROBE, passage=g.passage, mode="explain",
                    lead="Yes, that's right. ", question=p.next_question if st.asked else None, judgement="correct",
                    brief="The learner answered correctly. In one or two sentences, say why it is right.")
    if _trigger(st) == "wrong_answers":
        stepped = _step_back(db, session, st, p, g, "wrong_answers", forced_only=p.move != "step_back")
        if stepped:
            return stepped
    slip = f" The likely mistake: {p.misconception}." if p.misconception else ""
    return Move(Action.HINT, passage=g.passage, mode="hint", lead="Not quite yet. ", judgement="wrong",
                misconception=p.misconception, hidden=(asked.expected_answer,),
                brief=f"The learner answered “{text[:200]}” to “{asked.question}”, which is not right.{slip} "
                      "Do not praise the answer. Give one clue that targets the mistake, without the answer.")


def _judge(text: str, expected: str, judgement: str | None) -> bool | None:
    """True or False for an answer; None for partial or unknown. A number to a number key is compared in code."""
    if guardrails.numeric_answer(text) and guardrails.numeric_answer(expected):
        verdict = misconception.to_value(text) == misconception.to_value(expected)
        if judgement in ("correct", "wrong") and verdict != (judgement == "correct"):
            trace.emit("answer_check", "Answer check", "the numbers were compared in code, overriding the planner")
        return verdict
    if " ".join(text.lower().split()).strip(" .") == " ".join(expected.lower().split()).strip(" ."):
        return True
    return {"correct": True, "wrong": False}.get(judgement)


def _record(db: Session, session: SessionRow, topic: Topic, correct: bool) -> None:
    graph = ncert.topic_concepts({"book_code": topic.chapter["book_code"], "chapter": topic.chapter["chapter"],
                                  "heading": topic.heading})
    try:                               # before recording: the prediction uses earlier answers only
        predicted = learner_model.predict_answer(db, session.learner_id, session.course_id, topic.concept_id, graph)
    except Exception as error:         # the prediction log must never stop the answer being recorded
        log.warning("Answer prediction not logged (%s)", type(error).__name__)
        predicted = None
    answer_id = learner_model.record(db, session.learner_id, session.course_id, session.id, topic.concept_id,
                                     correct, graph)
    if predicted and answer_id is not None:
        db.add(AnswerPredictionRow(answer_id=answer_id, learner_id=session.learner_id, correct=correct, **predicted))
    trace.emit("learner_model", "Learner model (AKT)",
               f"answer recorded as {'right' if correct else 'not right yet'} on “{topic.title}”")


def _step_back(db: Session, session: SessionRow, st: State, p: Plan, g: Gathered, trigger: str | None,
               forced_only: bool = False) -> Move | None:
    """Step back to a prerequisite, or None to stay. `forced_only`: the planner did not ask for it, so step back
    only to a prerequisite the learner has answered and is below its threshold."""
    if trigger is None or st.topic is None:
        return None
    ranked = _weakest_first(db, session, list(g.prerequisites.values()))
    if trigger == "wrong_answers":
        ranked = [r for r in ranked if r[0] != KNOWN]   # the gap is in this topic, not below it
    if forced_only:
        ranked = [r for r in ranked if r[0] == GAP]
    chosen = p.chosen(g.inp)
    pick = next((r for r in ranked if chosen and chosen.kind == "prerequisite"
                 and r[3]["passage_id"] == chosen.topic.passage_id), ranked[0] if ranked else None)
    _check_event(st.topic, ranked, trigger, pick)
    if pick is None:
        return None
    came_from = st.topic
    st.step_back(Topic.from_passage(pick[3]))
    passage = passage_of(st.topic)
    if passage is None:
        st.go_back()
        return None
    why = "you've been stuck on it" if trigger == "stuck" else "the last answers weren't right yet"
    return Move(Action.BACKTRACK, passage=passage, mode="explain",
                lead=f"Since {why}, let's look at an earlier idea first: “{st.topic.title}”, "
                     f"which “{came_from.title}” builds on. ",
                brief=f"You are stepping back from “{came_from.title}” to the earlier idea “{st.topic.title}” "
                      "because the learner is stuck. The learner did not ask about it. Teach it simply.")


def _weakest_first(db: Session, session: SessionRow, rows: list[dict]) -> list[tuple[int, float | None, float, dict]]:
    """(standing, readiness, threshold, row): answered and below threshold first (weakest first), then untried,
    then known. Ties keep the graph's order. Same order as v1."""
    scored = []
    for i, row in enumerate(rows):
        p = _readiness(db, session, row)
        threshold = mastery_policy.threshold(db, row.get("concept_id") or ncert.concept_id(row))
        standing = UNTRIED if p is None else GAP if p < threshold else KNOWN
        scored.append((standing, -1.0 if p is None else p, i, p, threshold, row))
    return [(s, p, t, row) for s, _, _, p, t, row in sorted(scored, key=lambda x: x[:3])]


def _readiness(db: Session, session: SessionRow, row: dict) -> float | None:
    """On the graph concept when the learner answered it, else on the chapter; None when untried."""
    if row.get("concept_id"):
        p = learner_model.concept_readiness(db, session.learner_id, session.course_id, row["concept_id"])
        if p is not None:
            return p
    chapter = ncert.concept_id(row)
    if not learner_model.stats(db, session.learner_id, session.course_id, chapter)[0]:
        return None
    return learner_model.readiness(db, session.learner_id, session.course_id, chapter)


def _check_event(topic: Topic, ranked: list, trigger: str, pick) -> None:
    name = ncert.topic_title(pick[3]["heading"]) if pick else topic.title
    trace.emit("prerequisite_check", "Prerequisite check",
               f"{'step back to' if pick else 'stay on'} {name} ({trigger.replace('_', ' ')})",
               data={"course": "ncert", "version": "v2", "trigger": trigger, "topic": topic.heading,
                     "prerequisites": [{"heading": r["heading"], "concept_id": r.get("concept_id"),
                                        "score": None if p is None else round(p, 3), "threshold": t,
                                        "standing": _STANDING[s]} for s, p, t, r in ranked],
                     "decision": "step_back" if pick else "stay",
                     "target": pick[3]["heading"] if pick else None})


def _menu(scope: dict, st: State) -> str:
    """Topics of the session's chapter (or the open topic's), without exercise items."""
    where = st.topic.chapter if st.topic else scope
    topics: list[str] = []
    if where.get("grade") and where.get("subject"):
        try:
            for chapter in ncert.catalogue(where["grade"], where["subject"]):
                if (chapter.book_code, chapter.chapter) == (where.get("book_code"), where.get("chapter")):
                    topics = [ncert.topic_title(t) for t in chapter.topics if not _EXERCISE_HEADING.match(t)]
        except HTTPException:
            topics = []
    if not topics:
        return "Which topic would you like to work on? Pick one from the chapter list or name it."
    listed = "\n".join(f"- {t}" for t in topics[:MENU_TOPICS])
    back = f"\n\nOr say “back to {st.topic.title}” to carry on." if st.topic else ""
    return f"Here are topics from this chapter. Which one would you like?\n{listed}{back}"
