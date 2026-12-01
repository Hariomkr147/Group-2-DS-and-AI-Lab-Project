"""v2 planner: reads the learner's message and proposes one move.

One model call (V2_PLANNER_PROVIDER, default gemini; "gemini:<model id>" picks a Gemini model) returns a Plan
as JSON. `check` then tests the plan against the state: the move must be allowed now, a chosen topic must be one
we offered, a question must come with its answer key, and redirect is kept for abuse, answer requests and
off-course messages. A maths expression, or a message the TF-IDF router confidently scopes as supported, is never
off course. A plan that fails the check, or no model (V2_PLANNER_PROVIDER=templates), falls back to
`rules`, which maps the TF-IDF router's intent to a move.

The planner only proposes. The caller (policy) still asks the controller and AKT whether a step back is allowed,
and step_finder judges any answer it can compute, whatever the plan says.

The provider goes through llm.get_provider, so the same prompt can later run on our own fine-tuned planner.
Training data for it: every plan is emitted to the trace (saved with the turn in turn_steps) without the answer
key, and, when V2_PLAN_LOG names a file, written there in full as JSON lines. That file holds learner messages:
keep it out of git.
"""
import json
import logging
import os
import re
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from ... import prompts
from .. import guardrails, llm, trace
from .state import Move, State, Topic

log = logging.getLogger(__name__)

ENV = "V2_PLANNER_PROVIDER"
DEFAULT_PROVIDER = "gemini"
OFF = ("", "templates", "none")
SYSTEM = prompts.get("v2", "planner")
MAX_TOKENS = 1024                      # room for the JSON after a thinking model's reasoning
EXCERPT_CHARS = 1500                   # topic text sent to the planner
OPTION_CHARS = 240                     # text per offered option
TURN_CHARS = 400                       # text per chat turn

Intent = Literal["answer", "help", "explain", "example", "practice", "switch", "go_back", "understood",
                 "frustrated", "abusive", "answer_request", "off_course", "other"]
REDIRECT_INTENTS = ("abusive", "answer_request", "off_course")


class Option(BaseModel):
    """A topic the planner may choose: a retrieved passage for teach, or a prerequisite for step_back."""
    kind: Literal["topic", "prerequisite"]
    topic: Topic
    excerpt: str = ""
    concept_id: str | None = None      # learning-graph concept a prerequisite teaches, for its readiness


class PlanInput(BaseModel):
    message: str
    state: State
    history: list[tuple[str, str]] = Field(default_factory=list)   # (learner|tutor, text), oldest first
    options: list[Option] = Field(default_factory=list)
    allowed: tuple[str, ...]
    topic_excerpt: str = ""            # text of the open topic, so questions and answer keys are grounded
    numeric: bool = False              # the message is just a number
    router_intent: str | None = None   # TF-IDF intent, for the rule planner
    router_scope: str | None = None    # TF-IDF scope label (supported, unsupported or uncertain), for `check`


class Plan(BaseModel):
    intent: Intent
    move: Move
    option: int | None = None          # 1-based index into PlanInput.options
    to_main: bool = False              # return: straight to the main topic
    judgement: Literal["correct", "partial", "wrong"] | None = None
    misconception: str | None = None
    next_question: str | None = None
    expected_answer: str | None = None
    reason: str = ""
    source: Literal["model", "rules"] = "rules"

    def chosen(self, inp: PlanInput) -> Option | None:
        return inp.options[self.option - 1] if self.option else None


def plan(inp: PlanInput, session_id: str = "") -> Plan:
    """The checked plan for this message: the model's when it passes `check`, else the rule planner's."""
    proposed, problem = _propose(inp), None
    if proposed is not None:
        problem = check(proposed, inp)
        if problem:
            log.warning("v2 plan rejected: %s", problem)
    result = proposed if proposed is not None and not problem else rules(inp)
    _report(result, inp, problem)
    _log(result, inp, session_id, problem, proposed)
    return result


def check(p: Plan, inp: PlanInput) -> str | None:
    """Why the plan cannot be used, or None when it can."""
    if p.move not in inp.allowed:
        return f"move {p.move} is not allowed now"
    chosen = None
    if p.option is not None:
        if not 1 <= p.option <= len(inp.options):
            return f"option {p.option} was not offered"
        chosen = inp.options[p.option - 1]
    if p.move == "step_back" and (chosen is None or chosen.kind != "prerequisite"):
        return "step_back needs a prerequisite option"
    if p.move == "teach" and chosen is not None and chosen.kind != "topic":
        return "teach needs a topic option"
    if p.move == "teach" and chosen is None and inp.state.topic is None:
        return "teach needs a topic option when no topic is open"
    if p.move == "redirect" and p.intent not in REDIRECT_INTENTS:
        return f"redirect is only for {', '.join(REDIRECT_INTENTS)}"
    if p.move == "redirect" and p.intent == "off_course" and (inp.router_scope == "supported" or looks_like_maths(inp.message)):
        return "off_course for a message the router or a maths pattern places in the course"
    if p.move == "ask" and not (p.next_question and p.expected_answer):
        return "ask needs next_question and expected_answer"
    if bool(p.next_question) != bool(p.expected_answer):
        return "a question needs its answer key, and an answer key its question"
    return None


# Two numbers joined by an operator ("1+1", "3 x 4", "2^3", "2x = 6"). Such a message is maths, however simple.
_MATHS = re.compile(r"\d\s*[a-z]?\s*[-+*/x×÷^=]\s*\(?\s*-?\d", re.I)


def looks_like_maths(text: str) -> bool:
    return bool(_MATHS.search(text or ""))


def rules(inp: PlanInput) -> Plan:
    """The fallback planner: the TF-IDF router's intent mapped to a move. Never redirects a request to learn."""
    state, allowed = inp.state, inp.allowed
    intent = inp.router_intent or "uncertain"
    first_topic = next((n for n, o in enumerate(inp.options, 1) if o.kind == "topic"), None)

    def move(intent_: str, move_: str, reason: str, option: int | None = None) -> Plan:
        if move_ not in allowed:       # e.g. hint with no topic open
            move_, option = "show_menu", None
        return Plan(intent=intent_, move=move_, option=option, reason=reason)

    if intent in guardrails.ANSWER_REQUEST_INTENTS:
        return move("answer_request", "redirect", "Asked for the answer, so guiding instead.")
    if state.mode == "asked" and (inp.numeric or intent == "answer_attempt"):
        return move("answer", "feedback", "Looks like an answer to the question.")
    if intent in ("doubt", "hint_request"):
        return move("help", "hint", "Asked for help on the open topic.")
    if intent == "explanation_request":
        if state.topic is not None:
            return move("explain", "teach", "Asked for an explanation of the open topic.")
        if first_topic:
            return move("explain", "teach", "Asked about a topic in this chapter.", first_topic)
    if intent == "topic_switch" and first_topic:
        return move("switch", "teach", "Asked to move to another topic.", first_topic)
    if intent == "topic_switch" or state.topic is None:
        return move("switch" if intent == "topic_switch" else "other", "show_menu", "Showing the topics to choose from.")
    return move("other", "clarify", "Not sure what the message asks, so checking.")


def _provider() -> str:
    return os.environ.get(ENV, DEFAULT_PROVIDER).strip().lower()


def model_name() -> str:
    """The planner model, for trace labels."""
    return llm.model_name(ENV, DEFAULT_PROVIDER)


def _propose(inp: PlanInput) -> Plan | None:
    provider = _provider()
    if provider in OFF:
        return None
    try:
        reply = llm.get_provider(provider).generate(_prompt(inp), SYSTEM, MAX_TOKENS)
    except Exception as error:         # down, quota, bad key, not configured
        log.warning("v2 planner unavailable (%s): %s", provider, type(error).__name__)
        return None
    return parse(reply)


def parse(reply: str) -> Plan | None:
    """The Plan in a model reply: the outermost JSON object, with or without a ```json fence around it."""
    match = re.search(r"\{.*\}", reply or "", re.S)
    if not match:
        log.warning("v2 planner reply had no JSON object")
        return None
    try:
        data = json.loads(match.group(0))
        data.pop("source", None)       # set here, never by the model
        return Plan.model_validate({**data, "source": "model"})
    except (json.JSONDecodeError, ValidationError, TypeError) as error:
        log.warning("v2 planner reply rejected (%s)", type(error).__name__)
        return None


def _prompt(inp: PlanInput) -> str:
    s = inp.state
    state = {
        "mode": s.mode,
        "topic": s.topic.title if s.topic else None,
        "in_detour": s.in_detour,
        "main_topic": s.main_topic.title if s.in_detour and s.main_topic else None,
        "pending_question": s.asked.question if s.asked else None,
        "expected_answer": s.asked.expected_answer if s.asked else None,
        "wrong_answers_to_it": s.asked.wrong if s.asked else 0,
        "help_streak": s.help_streak,
        "topic_excerpt": inp.topic_excerpt[:EXCERPT_CHARS],
    }
    data = {
        "state": state,
        "recent_chat": [{"role": role, "text": text[-TURN_CHARS:]} for role, text in inp.history],
        "message": inp.message[:2000],
        "options": [{"n": n, "kind": o.kind, "title": o.topic.title,
                     "class": o.topic.chapter.get("grade"), "subject": o.topic.chapter.get("subject"),
                     "excerpt": o.excerpt[:OPTION_CHARS]} for n, o in enumerate(inp.options, 1)],
        "allowed_moves": list(inp.allowed),
    }
    return json.dumps(data, ensure_ascii=False)


def _public(p: Plan, inp: PlanInput) -> dict:
    """The plan without the answer key, for the trace the learner sees."""
    data = p.model_dump(exclude={"expected_answer"})
    keys = [k for k in (p.expected_answer, inp.state.asked.expected_answer if inp.state.asked else None) if k]
    if any(guardrails.leaks_answer(data["reason"], key) for key in keys):
        data["reason"] = ""            # the model was told not to, but the log is shown to the learner
    return data


def _report(p: Plan, inp: PlanInput, problem: str | None) -> None:
    title = f"Planner ({model_name()})" if p.source == "model" else "Planner (rules)"
    detail = f"intent: {p.intent.replace('_', ' ')}, move: {p.move.replace('_', ' ')}"
    if p.source == "rules" and problem:
        detail += "; the model's plan failed a check, so the rules decided"
    elif p.source == "rules" and _provider() not in OFF:
        detail += "; the model was unavailable, so the rules decided"
    public = _public(p, inp)
    if public["reason"]:
        detail += f". {public['reason']}"
    trace.emit("planner", title, detail, data=public)


def _log(p: Plan, inp: PlanInput, session_id: str, problem: str | None, proposed: Plan | None) -> None:
    path = os.environ.get("V2_PLAN_LOG", "").strip()
    if not path:
        return
    row = {"time": datetime.now(timezone.utc).isoformat(), "session_id": session_id, "provider": _provider(),
           "input": json.loads(_prompt(inp)), "router_intent": inp.router_intent,
           "proposed": proposed.model_dump() if proposed else None, "rejected_because": problem,
           "plan": p.model_dump()}
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as error:           # a log that cannot be written must never break the turn
        log.warning("v2 plan log not written (%s)", type(error).__name__)
