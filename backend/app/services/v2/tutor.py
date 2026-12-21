"""v2 tutoring turn for NCERT sessions. Same signature as v1's tutor.handle_message; TUTOR_VERSION=v2 picks it.

    side-panel pick  -> open that topic (no planner call)
    input guard      -> TF-IDF router, only when V2_TFIDF_ROUTER=on: a confident answer request is redirected
    gather -> plan -> apply -> respond   (policy.py, planner.py, responder.py)
    save             -> state, the two turns and the learner's saved place

The writer sees the current exercise and, when configured, recent conversation history.

Course-pack sessions (not NCERT) stay on v1.
"""
import logging
import os

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...db import LearnerStateRow, SessionRow, TurnRow
from ...schemas import Action, InputLabel, TutorReply
from .. import guardrails, ncert, socratic, trace
from .. import tutor as v1
from . import planner, policy, practice, responder, state as state_mod
from .policy import Move
from .state import State, Topic

log = logging.getLogger(__name__)

_ACTION_WORDS = {Action.ASK: "asking a question", Action.EXPLAIN: "explaining", Action.GUIDE: "guiding the next step",
                 Action.PROBE: "asking you to think it through", Action.HINT: "giving a hint",
                 Action.BACKTRACK: "stepping back to an earlier idea", Action.ADVANCE: "moving forward",
                 Action.DONE: "marking this question complete", Action.REDIRECT: "redirecting"}


def enabled() -> bool:
    return os.getenv("TUTOR_VERSION", "v1").strip().lower() == "v2"


def router_enabled() -> bool:
    """V2_TFIDF_ROUTER=on runs the TF-IDF intent router before the planner. Off by default: its labels were not
    reliable enough, so the planner reads every message itself (it can still redirect answer requests)."""
    return os.getenv("V2_TFIDF_ROUTER", "off").strip().lower() in ("on", "1", "true", "yes")


def handle_message(db: Session, session: SessionRow, text: str, new_topic: bool = False,
                   selected_concept: str | None = None, *, topic_heading: str | None = None,
                   topic_chapter: dict | None = None, graph_concept: str | None = None,
                   resume: bool = False) -> TutorReply:
    if session.course_id != ncert.COURSE_ID:
        return v1.handle_message(db, session, text, new_topic, selected_concept, topic_heading=topic_heading,
                                 topic_chapter=topic_chapter, graph_concept=graph_concept, resume=resume)
    text = text.strip()
    st = State() if new_topic else state_mod.load(session)
    offered, st.offered = st.offered, None                 # a "Do you mean ...?" is answered now or dropped
    trace.emit("version", "Tutor v2", f"Classifier: {planner.model_name()}, replies: {socratic.GROUNDED_MODEL}")

    move = _side_panel(db, session, st, text, topic_heading, topic_chapter, graph_concept, resume)
    intent = scope = None
    if move is None and router_enabled():
        intent, scope = guardrails.classify_input(db, session, text, None)
        # A diagnostic signal, never a source of canned replies.
    history = ()                                           # the recent chat, read once for the planner and the reply
    if move is None:
        move = _offered_reply(st, offered, text)
        if move is not None:                               # a confirmed topic skips the planner, so read the chat here
            history = state_mod.recent_turns(db, session)
    if move is None:
        gathered = policy.gather(db, session, st, text, router_intent=intent, router_scope=scope)
        history = gathered.inp.history
        plan = planner.plan(gathered.inp, session.id)
        move = practice.apply(db, session, st, plan, gathered)
    elif not history and not new_topic:
        history = state_mod.recent_turns(db, session)
    move.scope = state_mod.scope(session)
    reply = responder.respond(st, move, text, history)
    _save(db, session, st, text, reply)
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
        return Move(Action.ASK, intent="retrieval_unavailable", brief=f"The selected {what} could not be retrieved. Offer to help with the topic directly; do not invent a source.")
    st.open_topic(Topic.from_passage(passage))
    trace.emit("lesson", "Side panel", f"opened “{st.topic.title}”")
    return Move(Action.EXPLAIN, passage=passage, mode="explain", intent="concept",
                brief="The learner picked this topic. Introduce it in two or three plain sentences.")


def _resume(db: Session, session: SessionRow, st: State) -> Move:
    """Reopen the topic and detour saved from the learner's earlier session."""
    saved = db.get(LearnerStateRow, (session.learner_id, session.course_id))
    if not (saved and saved.topic and saved.session_id != session.id):
        return Move(Action.ASK, intent="conversation", brief="No earlier topic is saved. Briefly explain that the learner can start a topic or ask a question.")
    st.open_topic(Topic.model_validate(saved.topic))
    st.stack = [Topic.model_validate(t) for t in saved.stack or []]
    passage = policy.passage_of(st.topic)
    if passage is None:
        st.topic, st.stack, st.mode = None, [], "choosing"
        return Move(Action.ASK, intent="retrieval_unavailable", brief="The previous topic could not be retrieved. Ask the learner which idea to continue.")
    trace.emit("lesson", "Learner state", f"resumed “{st.topic.title}” from an earlier session")
    lead = f"Picking up where you left off: “{st.topic.title}”. "
    if st.stack:
        lead += f"We stepped back here from “{st.stack[-1].title}”. "
    return Move(Action.ADVANCE, passage=passage, mode="explain", intent="resume",
                brief="The learner is back after a break. Recap the idea in two sentences.")


def _offered_reply(st: State, offered: Topic | None, text: str) -> Move | None:
    """The reply to "Do you mean ...?" (`offered`, from State.offered set by policy.apply). Yes opens the topic, no
    asks which one; anything else goes to the planner as a new message."""
    if offered is None:
        return None
    if v1.DECLINE.fullmatch(text):
        return Move(Action.ASK, intent="clarify", brief="The previous topic suggestion was declined; ask which topic the learner means.")
    if v1.AGREE.fullmatch(text) or socratic.choose_option(text, st.last_reply, [offered.title]) == 1:
        passage = policy.passage_of(offered)
        if passage is None:
            return Move(Action.ASK, intent="retrieval_unavailable", brief="The confirmed topic could not be retrieved. Offer to explain it from general school knowledge.")
        st.open_topic(offered)
        trace.emit("lesson", "Match confidence", f"the learner confirmed “{offered.title}”")
        return Move(Action.EXPLAIN, passage=passage, mode="explain", intent="concept",
                    brief="The learner confirmed this topic. Introduce it in two or three plain sentences.")
    return None


def _guard(intent: str) -> Move | None:
    """A confident answer request from our TF-IDF router is redirected without a planner call. Everything else,
    including abuse and off-course messages, is read by the planner, which can only redirect those three."""
    if intent in guardrails.ANSWER_REQUEST_INTENTS:
        trace.emit("guardrail", "Input guardrail", "asked for the answer: guiding instead of giving it")
        return Move(Action.GUIDE, InputLabel.ANSWER_REQUEST, intent="help", require_question=True,
                    brief="The learner requested the final answer. Provide a relevant clue and one concrete step instead.")
    trace.emit("guardrail", "Input guardrail", "passed")
    return None


# After the reply

def _save(db: Session, session: SessionRow, st: State, text: str, reply: TutorReply) -> None:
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
