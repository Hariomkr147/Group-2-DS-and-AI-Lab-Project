"""v2 tutoring turn for NCERT sessions. Same signature as v1's tutor.handle_message; TUTOR_VERSION=v2 picks it.

    side-panel pick  -> open that topic (no planner call)
    input guard      -> TF-IDF router: a confident answer request is redirected (no planner call)
    gather -> plan -> apply -> respond   (policy.py, planner.py, responder.py)
    save             -> state, the two turns, the learner's saved place, a memory capture when due

Course-pack sessions (not NCERT) stay on v1.
"""
import logging
import os

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...db import LearnerStateRow, SessionRow, TurnRow
from ...schemas import Action, InputLabel, TutorReply
from .. import guardrails, memory, ncert, socratic, trace
from .. import tutor as v1
from . import planner, policy, responder, state as state_mod
from .policy import Move
from .state import State, Topic

log = logging.getLogger(__name__)

_ACTION_WORDS = {Action.ASK: "asking a question", Action.EXPLAIN: "explaining", Action.GUIDE: "guiding the next step",
                 Action.PROBE: "asking you to think it through", Action.HINT: "giving a hint",
                 Action.BACKTRACK: "stepping back to an earlier idea", Action.ADVANCE: "moving forward",
                 Action.DONE: "marking this question complete", Action.REDIRECT: "redirecting"}


def enabled() -> bool:
    return os.getenv("TUTOR_VERSION", "v1").strip().lower() == "v2"


def handle_message(db: Session, session: SessionRow, text: str, new_topic: bool = False,
                   selected_concept: str | None = None, *, topic_heading: str | None = None,
                   topic_chapter: dict | None = None, graph_concept: str | None = None,
                   resume: bool = False) -> TutorReply:
    if session.course_id != ncert.COURSE_ID:
        return v1.handle_message(db, session, text, new_topic, selected_concept, topic_heading=topic_heading,
                                 topic_chapter=topic_chapter, graph_concept=graph_concept, resume=resume)
    text = text.strip()
    st = State() if new_topic else state_mod.load(session)
    old_heading = st.topic.heading if st.topic else None
    trace.emit("version", "Tutor v2", f"planner: {planner.model_name()}, replies: {socratic.GROUNDED_MODEL}")

    move = _side_panel(db, session, st, text, topic_heading, topic_chapter, graph_concept, resume)
    intent = scope = None
    if move is None:
        intent, scope = guardrails.classify_input(db, session, text, None)
        move = _guard(intent)
    if move is None:
        gathered = policy.gather(db, session, st, text, router_intent=intent, router_scope=scope)
        move = policy.apply(db, session, st, planner.plan(gathered.inp, session.id), gathered)
    reply = responder.respond(st, move, text)
    _save(db, session, st, text, reply, old_heading)
    return reply


# Before the planner

def _side_panel(db: Session, session: SessionRow, st: State, text: str, topic_heading: str | None,
                topic_chapter: dict | None, graph_concept: str | None, resume: bool) -> Move | None:
    """A pick from the side panel. Only the panel's fixed wording counts; other text is an ordinary message."""
    if resume and text == v1.RESUME_TEXT:
        return _resume(db, session, st)
    passage, what = None, None
    try:
        if graph_concept:
            found = ncert.concept_passage(graph_concept)
            if found and text == f"Help me understand {found['concept']}."[:2000]:
                what = "that concept"
                passage = ncert.topic_passage(ncert.chapter_of(found).model_dump(), found["heading"]) or found
        elif topic_heading and text == f"Help me understand {topic_heading}."[:2000]:
            what = "that topic"
            passage = ncert.topic_passage(topic_chapter or state_mod.scope(session), topic_heading)
    except HTTPException:
        passage = None
    if what is None:
        return None
    if passage is None:
        return Move(Action.ASK, fixed=f"I couldn't open {what} right now. Pick a topic from the chapter list.")
    st.open_topic(Topic.from_passage(passage))
    trace.emit("lesson", "Side panel", f"opened “{st.topic.title}”")
    return Move(Action.EXPLAIN, passage=passage, mode="explain",
                brief="The learner picked this topic. Introduce it in two or three plain sentences.")


def _resume(db: Session, session: SessionRow, st: State) -> Move:
    """Reopen the topic and detour saved from the learner's earlier session."""
    saved = db.get(LearnerStateRow, (session.learner_id, session.course_id))
    if not (saved and saved.topic and saved.session_id != session.id):
        return Move(Action.ASK, fixed="There's no saved place from an earlier chat to pick up. "
                                      "Pick a topic or ask a question.")
    st.open_topic(Topic.model_validate(saved.topic))
    st.stack = [Topic.model_validate(t) for t in saved.stack or []]
    passage = policy.passage_of(st.topic)
    if passage is None:
        st.topic, st.stack, st.mode = None, [], "choosing"
        return Move(Action.ASK, fixed="I couldn't reopen that topic. Pick it from the chapter list.")
    trace.emit("lesson", "Learner state", f"resumed “{st.topic.title}” from an earlier session")
    lead = f"Picking up where you left off: “{st.topic.title}”. "
    if st.stack:
        lead += f"We stepped back here from “{st.stack[-1].title}”. "
    return Move(Action.ADVANCE, passage=passage, mode="explain", lead=lead,
                brief="The learner is back after a break. Recap the idea in two sentences.")


def _guard(intent: str) -> Move | None:
    """A confident answer request from our TF-IDF router is redirected without a planner call. Everything else,
    including abuse and off-course messages, is read by the planner, which can only redirect those three."""
    if intent in guardrails.ANSWER_REQUEST_INTENTS:
        trace.emit("guardrail", "Input guardrail", "asked for the answer: guiding instead of giving it")
        return Move(Action.REDIRECT, InputLabel.ANSWER_REQUEST, fixed=socratic.REDIRECT_ANSWER)
    trace.emit("guardrail", "Input guardrail", "passed")
    return None


# After the reply

def _save(db: Session, session: SessionRow, st: State, text: str, reply: TutorReply, old_heading: str | None) -> None:
    state_mod.save(session, st)
    trace.emit("reply", "Reply ready", _ACTION_WORDS.get(reply.action, reply.action.value))
    db.add_all([TurnRow(session_id=session.id, role="learner", text=text),
                TurnRow(session_id=session.id, role="tutor", text=reply.reply)])
    if st.topic is None:
        return
    saved = db.get(LearnerStateRow, (session.learner_id, session.course_id))
    if saved is None:
        saved = LearnerStateRow(learner_id=session.learner_id, course_id=session.course_id)
        db.add(saved)
    saved.session_id, saved.topic = session.id, st.topic.model_dump(mode="json")
    saved.stack = [t.model_dump(mode="json") for t in st.stack]
    job = memory.capture_job(db, session, st.topic.heading, st.asked.question if st.asked else st.topic.title,
                             topic_changed=bool(old_heading and old_heading != st.topic.heading))
    if job:
        db.info.setdefault(v1.PENDING_JUDGEMENTS, []).append(job)   # run after commit by v1.judge_and_record
