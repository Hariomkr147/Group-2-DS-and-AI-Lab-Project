"""v2 policy: what the planner may choose from, and the one move that follows from its checked plan.

Per turn, around the planner:
    gathered = gather(db, session, st, text, router_intent)      # prerequisites, allowed moves, the open topic's text
    p = planner.plan(gathered.inp, session.id)
    move = apply(db, session, st, p, gathered)                    # changes `st`; the caller saves it

Rules kept in code, whatever the plan says:
- The planner sees no topic options: searching the textbook takes seconds, so it runs only after the plan, when
  the planner chose to teach a new topic (_wants_topic: new_topic, a switch, or a request to learn with no topic
  open). Its best match in the session's class and subject that ncert.band does not reject is taught; with none,
  and only for a plan from the planner model (not the fallback rules), the same subject in every class (unscoped,
  so band is stricter). A match the band marks "confirm" asks "Do you mean ...?" first (State.offered); the reply
  is read in tutor.py before the next plan. With no match, a switch gets the topic menu rather than a guess and a
  request to learn is taught without a passage (_unsourced): no topic opens and no answer is recorded. A teach with
  no topic open and nothing to study ("hi", "thanks") gets Qwen's own reply (_open_chat), with the topic menu as its
  fallback.
- Prerequisite options come from ncert.prerequisites, as in v1: the learning graph first, then earlier topics
  nearest in meaning (embeddings) when the graph has none for the topic.
- A number answer to a number key is judged in code; otherwise the planner's judgement is used. Each judged
  answer is recorded for the learner model (AKT): on the chapter and on the topic's graph concepts, like v1.
- Step back only when the learner is stuck (ncert_path.STUCK_LIMIT help requests in a row) or got the question
  wrong ncert_path.WRONG_LIMIT times, as in v1, whatever move the planner chose. When stuck, any prerequisite may be
  taught. After wrong answers, a prerequisite below its threshold or untried (to check it), never one already
  known (readiness at or above its mastery_policy threshold): the gap is then in this topic. Before either limit, a
  planner step back becomes a hint. The planner's chosen prerequisite is taken when it qualifies; else the weakest.
"""
import logging
import re
from dataclasses import dataclass, field

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...db import AnswerPredictionRow, SessionRow
from ...schemas import Action, InputLabel
from .. import guardrails, learner_model, mastery_policy, misconception, ncert, ncert_path, socratic, trace
from . import exercise, planner, state as state_mod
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
    "explain": "Teach the idea in two or three plain statements. If the learner asked a question with one "
               "specific answer, do not give that answer: explain how to work it out and let them decide. "
               "End with no question, or one very easy check.",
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
    menu_chapter: dict | None = None                       # the chapter of inp.menu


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
    goal: str = ""                  # a [v2.goals] key in place of the mode's own, e.g. "ask"
    fallback: str | None = None     # sent instead when the reply model is down or its draft is rejected
    review: bool = False           # a fixed question proposed by a model still needs review
    evidence: str = ""              # optional factual context
    intent: str = ""
    require_question: bool = False
    navigation: str | None = None   # actual catalogue, not generated topic names
    verification_unavailable: bool = False
    scope: dict = field(default_factory=dict)
    detour_topic: Topic | None = None
    reset_history: bool = False


# Gather

def gather(db: Session, session: SessionRow, st: State, text: str, router_intent: str | None = None,
           router_scope: str | None = None) -> Gathered:
    """The planner also sees the last numbered topic menu shown (State.menu, kept until a new menu replaces it) and
    sets menu_item when the learner picks from it, however many turns later."""
    passage = passage_of(st.topic) if st.topic else None
    rows = _prerequisite_rows(st, passage) if passage else []
    options = [Option(kind="prerequisite", topic=Topic.from_passage(r), concept_id=r.get("concept_id"),
                       excerpt=_excerpt(r)) for r in rows]
    inp = PlanInput(message=text, state=st, history=state_mod.recent_turns(db, session),
                    options=options, allowed=state_mod.allowed_moves(st, has_prerequisites=bool(rows)),
                    topic_excerpt=ncert.passage_text(passage) if passage else "",
                    router_intent=router_intent, router_scope=router_scope,
                    menu=list(st.menu) if st.menu_chapter else [])
    return Gathered(inp, passage, {r["passage_id"]: r for r in rows}, st.menu_chapter)


def passage_of(topic: Topic) -> dict | None:
    """The whole topic (all its chunks), else the one chunk we stored; for a comparison, the chunk each side's
    search found, one part per side. None when the corpus is unavailable."""
    try:
        if topic.compare_with:
            rows = [ncert.cited_passage(t.chapter, t.passage_id) for t in (topic, topic.compare_with)]
            return ncert.comparison_passage(rows) if all(rows) else None
        return (ncert.topic_passage(topic.chapter, topic.heading)
                or ncert.cited_passage(topic.chapter, topic.passage_id))
    except HTTPException:
        return None


def _comparison_option(text: str, filters: dict) -> Option | None:
    """For "A vs B": one search per side (ncert.rank_sides), offered as one topic holding both sides. None for
    any other message, or when a side has no match band() would open without asking."""
    sides = ncert.comparison_sides(text)
    if not sides:
        return None
    try:
        rows = ncert.rank_sides(sides, filters)
    except HTTPException:
        return None
    trace.emit("retrieval", "Comparison search", " · ".join(
        f"{side}: {ncert.topic_title(row['heading'])} (score {row['score']:.2f})" for side, row in zip(sides, rows))
        if rows else f"searched “{sides[0]}” and “{sides[1]}” separately; no confident match for both")
    if not rows:
        return None
    topic = Topic.from_passage(rows[0])
    if rows[1]["passage_id"] != rows[0]["passage_id"]:      # else one passage states both sides
        topic.compare_with = Topic.from_passage(rows[1])
    excerpt = " | ".join(f"{ncert.topic_title(r['heading'])}: {_excerpt(r)[:planner.OPTION_CHARS // 2]}" for r in rows)
    return Option(kind="topic", topic=topic, excerpt=excerpt[:planner.OPTION_CHARS])


def _wants_topic(st: State, p: Plan) -> bool:
    """Whether the plan teaches a topic that is not open yet, which code then looks up in the textbook: the planner
    set new_topic, asked to switch, or asked to learn something with no topic open."""
    return p.move == "teach" and p.option is None and p.intent != "answer" and (
        p.new_topic or p.intent == "switch" or (st.topic is None and p.intent in planner.STUDY_INTENTS))


def _find_topic(st: State, p: Plan, scope: dict, text: str) -> Option | None:
    """The best textbook section for the message: a comparison ("A vs B") first, then the session's class and
    subject, then, only for a plan from the planner model, every class and subject (a basic question may be taught
    earlier, or in another subject; unscoped, so ncert.band asks before opening a middling match). None when nothing matches. The open topic is left out."""
    filters = {k: scope[k] for k in ("grade", "subject") if scope.get(k)}
    compared = _comparison_option(text, filters)
    if compared and compared.topic != st.topic:
        return compared
    found = _search(text, filters, st)
    if not found and filters and p.source == "model":
        found = _search(text, {}, st)
        trace.emit("retrieval", "Wider search", f"nothing in {_scope_label(filters)}, so every class and subject: "
                   f"{len(found)} topic{'s' if len(found) != 1 else ''} found")
    return found[0] if found else None


def _scope_label(filters: dict) -> str:
    parts = [f"Class {filters['grade']}" if filters.get("grade") else "", (filters.get("subject") or "").title()]
    return " ".join(p for p in parts if p)


def _search(text: str, filters: dict, st: State) -> list[Option]:
    try:
        rows = ncert.rank(text, filters, limit=TOPIC_OPTIONS * 2)
    except HTTPException:
        return []
    found: list[Option] = []
    _add_topics(found, {st.topic.heading} if st.topic else set(), rows, ncert.scoped(filters))
    return found


def _add_topics(options: list[Option], seen: set[str], rows: list[dict], is_scoped: bool) -> int:
    """Add the rows ncert.band does not reject, sections before chapter title pages, up to TOPIC_OPTIONS options.
    Returns how many were added."""
    added = 0
    for row in sorted(rows, key=lambda r: bool(_CHAPTER_PAGE.match(r["heading"]))):   # sections first; stable
        if len(options) >= TOPIC_OPTIONS:
            break
        fit = ncert.band(row["score"], is_scoped)
        if fit == "none" or row["heading"] in seen or _EXERCISE_HEADING.match(row["heading"]):
            continue
        seen.add(row["heading"])
        options.append(Option(kind="topic", topic=Topic.from_passage(row), excerpt=_excerpt(row),
                              confirm=fit == "confirm"))
        added += 1
    return added


def _prerequisite_rows(st: State, passage: dict) -> list[dict]:
    try:
        rows = ncert.prerequisites(passage, PREREQUISITE_OPTIONS)   # graph first, then embeddings, as in v1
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
    if _trigger(st) == "stuck" and p.move != "return":  # still lost after help: step back whatever the plan, as in v1
        stepped = _step_back(db, session, st, p, g, "stuck")
        if stepped:
            return stepped
    if p.move == "redirect":
        reply, label = REDIRECTS[p.intent]
        return Move(Action.REDIRECT, label, fixed=reply)
    if p.move == "show_menu":
        if planner.wants_menu(g.inp.message):
            return _lead_in(st, p, g, _menu(state_mod.scope(session), st), "lists topics to choose from")
        # A model prediction alone cannot authorise navigation.
        p = planner.rules(g.inp)
        if p.move == "feedback" and st.asked:
            return _feedback(db, session, st, p, g)
    if p.move == "clarify":
        about = f" about “{st.topic.title}”" if st.topic else ""
        return _lead_in(st, p, g, f"Do you want me to explain{about} again, give you a hint, or try a question?",
                        "asks whether they want an explanation, a hint or a question")
    if p.move == "return":
        st.go_back(p.to_main)
        return _teach(st, "Back to “{title}”. ", "The learner finished the earlier idea and is back on this topic. "
                      "Link the earlier idea to this one in one sentence, then continue.", Action.ADVANCE, p)
    if p.move == "teach" and p.menu_item is not None:
        return open_menu_item(st, g.inp.menu[p.menu_item - 1], g.menu_chapter, p)
    if p.move == "teach":
        chosen = p.chosen(g.inp)
        searched = chosen is None and _wants_topic(st, p)
        if searched:
            chosen = _find_topic(st, p, state_mod.scope(session), g.inp.message)
        if chosen is not None and chosen.topic != st.topic and chosen.kind == "topic" and chosen.confirm:
            st.offered = chosen.topic                         # middling match: the learner confirms it first
            trace.emit("retrieval", "Match confidence", f"asking before opening “{chosen.topic.title}”")
            return Move(Action.ASK, fixed=confirm_question(chosen.topic))
        if chosen is None and (searched or st.topic is None):   # no textbook section for what the planner wants taught
            if p.intent == "switch":
                return Move(Action.ASK, fixed="Which topic would you like to work on?")
            if st.topic is None and not planner.study_request(p, g.inp):
                return _open_chat(p, st)
            return _unsourced(p)
        if chosen is not None and chosen.topic != st.topic:
            st.open_topic(chosen.topic)
        return _teach(st, "", _TEACH_BRIEF.get(p.intent, _TEACH_DEFAULT), Action.EXPLAIN, p)
    if p.move == "ask":
        return _ask(st, p, g)
    if p.move == "step_back":
        return (_step_back(db, session, st, p, g, _trigger(st))
                or _hint(st, p, g, "Stepping back is not needed yet: give one small clue on this topic instead."))
    return _hint(st, p, g)


def _safe_note(p: Plan, st: State) -> str:
    """The planner's reason, for the reply model, unless it names an answer key."""
    keys = [k for k in (p.expected_answer, st.asked.expected_answer if st.asked else None) if k]
    return p.reason if p.reason and not any(guardrails.leaks_answer(p.reason, k) for k in keys) else ""


def _lead_in(st: State, p: Plan, g: Gathered, then: str, does: str) -> Move:
    """Fixed text (the topic menu, the clarify question), after a short reply to what the learner said ("Thank
    you! ...") written by the reply model (responder.lead_in). The fixed text is sent unchanged, alone if the
    model is down or its draft is rejected."""
    note = _safe_note(p, st)
    return Move(Action.ASK, fixed=then, goal="lead_in",
                brief=f"Respond to the learner's message; the app then {does}." + (f" Planner's note: {note}" if note else ""),
                hidden=(st.asked.expected_answer,) if st.asked else (),
                evidence=ncert.passage_text(g.passage) if g.passage else "")


def _ask(st: State, p: Plan, g: Gathered) -> Move:
    """A planned question, after a short reply to what the learner said ("Thank you! ..."), written by the reply
    model; code adds the question word for word. The planner's reason guides that reply unless it names an
    answer key. Asking the pending question again keeps its count of wrong answers (the step-back trigger)."""
    same = st.asked and " ".join(st.asked.question.casefold().split()) == " ".join(p.next_question.casefold().split())
    if not same:
        st.ask(p.next_question, p.expected_answer)
    keys = [k for k in (p.expected_answer, st.asked.expected_answer) if k]
    note = _safe_note(p, st)
    brief =("Respond to the learner's message, then lead into a question." + (f" Planner's note: {note}" if note else ""))
    if g.passage is None:
        return Move(Action.PROBE, fixed=f"Let's try one: {st.asked.question}", review=True)
    return Move(Action.PROBE, passage=g.passage, mode="explain", goal="ask", brief=brief, question=st.asked.question,
                hidden=tuple(keys), fallback="Let's try one.", review=True)


def confirm_question(topic: Topic) -> str:
    return (f"Do you mean “{topic.title}” from Class {topic.chapter.get('grade')} {topic.chapter.get('subject')}? "
            "Say yes, or tell me the topic you mean.")


def _teach(st: State, lead: str, brief: str, action: Action, p: Plan) -> Move:
    passage = passage_of(st.topic)
    if passage is None:
        return Move(Action.ASK, fixed="I can't open that topic right now. Pick a topic from the chapter list.")
    if p.next_question and p.expected_answer:
        st.ask(p.next_question, p.expected_answer)
    return Move(action, passage=passage, mode="explain", brief=brief, lead=lead.format(title=st.topic.title),
                question=p.next_question if st.asked else None,
                hidden=(st.asked.expected_answer,) if st.asked else (), review=bool(p.next_question))


UNSOURCED_FALLBACK = ("Let's work this out together. Which idea do you think this question uses, and what would you "
                      "try first? You can also pick a topic to study.")


def _unsourced(p: Plan) -> Move:
    """Teach with no textbook passage: no topic is open and no section matched the question. The reply model
    explains from general school knowledge and leads the learner to the result without stating it; no topic opens
    and no question is tracked (there is no topic to record an answer on)."""
    note = _safe_note(p, State())
    brief = _TEACH_BRIEF.get(p.intent, _TEACH_DEFAULT) + (f" Planner's note: {note}" if note else "")
    return Move(Action.EXPLAIN, mode="explain", goal="unsourced", brief=brief, fallback=UNSOURCED_FALLBACK)


OPEN_CHAT_EVIDENCE = "No topic is open yet. The student can ask a question or pick a topic from the chapter list."


def _open_chat(p: Plan, st: State) -> Move:
    """No topic open and nothing to study ("hi", "thanks"): Qwen answers the message itself and invites a question.
    A simple conversational reply is used if generation is unavailable."""
    note = _safe_note(p, st)
    brief = ("No topic is open. Reply to the learner's message, then invite them to ask a question or pick a topic."
             + (f" Planner's note: {note}" if note else ""))
    return Move(Action.ASK, mode="explain", goal="open_chat", brief=brief, fallback="How can I help you with maths or science today?", evidence=OPEN_CHAT_EVIDENCE)


def _hint(st: State, p: Plan, g: Gathered, brief: str = "") -> Move:
    if st.topic is None or g.passage is None:
        return Move(Action.ASK, fixed="What question or step would you like help with?")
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
    if st.topic is not None:
        _record(db, session, st.topic, verdict)
    st.answered(verdict)
    if verdict:
        if p.next_question and p.expected_answer:
            st.ask(p.next_question, p.expected_answer)
        return Move(Action.DONE if st.asked is None else Action.PROBE, passage=g.passage, mode="explain",
                    lead="Yes, that's right. ", question=p.next_question if st.asked else None, judgement="correct",
                    review=bool(p.next_question),
                    brief="The learner answered correctly. In one or two sentences, say why it is right.")
    if _trigger(st) == "wrong_answers":
        stepped = _step_back(db, session, st, p, g, "wrong_answers")
        if stepped:
            return stepped
    slip = f" The likely mistake: {p.misconception}." if p.misconception else ""
    return Move(Action.HINT, passage=g.passage, mode="hint", lead="Not quite yet. ", judgement="wrong",
                misconception=p.misconception, hidden=(asked.expected_answer,),
                brief=f"The learner answered “{text[:200]}” to “{asked.question}”, which is not right.{slip} "
                      "Do not praise the answer. Give one clue that targets the mistake, without the answer.")


def _judge(text: str, expected: str, judgement: str | None) -> bool | None:
    """True or False for an answer; None for partial or unknown. A number to a number key is compared in code."""
    if exercise.matches(text, expected):
        return True
    text = exercise.candidate(text)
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


def _step_back(db: Session, session: SessionRow, st: State, p: Plan, g: Gathered, trigger: str | None) -> Move | None:
    """Step back to a prerequisite, or None to stay, as v1 does (tutor._step_back, one level). After wrong answers,
    only to one below its threshold or untried; when stuck, to any."""
    if trigger is None or st.topic is None:
        return None
    ranked = _weakest_first(db, session, list(g.prerequisites.values()))
    if trigger == "wrong_answers":
        ranked = [r for r in ranked if r[0] != KNOWN]   # the gap is in this topic, not below it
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


def open_menu_item(st: State, heading: str, chapter: dict | None, p: Plan) -> Move:
    """Open the menu topic the planner picked (Plan.menu_item), by its heading: no textbook search, which cannot
    resolve "the 5th topic" and ranks even an exact title too low."""
    try:
        passage = ncert.topic_passage(chapter or {}, heading)
    except HTTPException:
        passage = None
    if passage is None:
        return Move(Action.ASK, fixed="I couldn't open that topic right now. Pick a topic from the chapter list.")
    st.open_topic(Topic.from_passage(passage))
    trace.emit("lesson", "Topic menu", f"the learner picked “{st.topic.title}”")
    return _teach(st, "", "The learner picked this topic. Introduce it in two or three plain sentences.",
                  Action.EXPLAIN, p)


def _menu(scope: dict, st: State) -> str:
    """Topics of the session's chapter (or the open topic's), without exercise items."""
    where = st.topic.chapter if st.topic else scope
    headings: list[str] = []
    if where.get("grade") and where.get("subject"):
        try:
            for chapter in ncert.catalogue(where["grade"], where["subject"]):
                if (chapter.book_code, chapter.chapter) == (where.get("book_code"), where.get("chapter")):
                    headings = [t for t in chapter.topics if not _EXERCISE_HEADING.match(t)][:MENU_TOPICS]
        except HTTPException:
            headings = []
    if not headings:
        return "Which topic would you like to work on? Pick one from the chapter list or name it."
    st.menu, st.menu_chapter = headings, dict(where)      # the planner sees it until a new menu replaces it
    listed = "\n".join(f"{i}. {ncert.topic_title(t)}" for i, t in enumerate(headings, 1))
    back = f"\n\nOr say “back to {st.topic.title}” to carry on." if st.topic else ""
    title = ncert.chapter_title(where)
    label = (f"Class {where['grade']} {str(where['subject']).capitalize()}, Chapter {where.get('chapter')}"
             + (f" ({title})" if title else ""))
    return f"Here are topics from {label}. Which one would you like?\n{listed}{back}"
