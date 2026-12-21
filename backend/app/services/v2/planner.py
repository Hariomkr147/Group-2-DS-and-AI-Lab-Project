"""v2 planner: reads the learner's message and proposes one move.

One model call (V2_PLANNER_PROVIDER, default gemini:gemini-3.5-flash-lite; "gemini:<model id>" picks a Gemini model) returns a Plan
as JSON. `check` then tests the plan against the state: the move must be allowed now, a chosen topic must be one
we offered, a question must come with its answer key, and redirect is kept for abuse, answer requests and
off-course messages. A maths expression, or a message the TF-IDF router confidently scopes as supported, is never
off course. Those checks block a plan; smaller slips (a step back aimed at a topic option, a question without
its answer key on another move) are only warnings, fixed in code so the model's move stands. A blocked plan goes
back to the model once with the reason (a repair). A plan blocked twice, or no model
(V2_PLANNER_PROVIDER=templates), falls back to `rules`, which maps the TF-IDF router's intent to a move. With the router off (V2_TFIDF_ROUTER, the default)
`rules` reads plain cues in the message instead (`cue_intent`), and teaches a matched topic or the study question
rather than showing the topic menu.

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
import sys
import time
from pathlib import Path
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from ... import prompts
from .. import guardrails, llm, ncert, trace
from . import exercise
from .state import Move, State, Topic

log = logging.getLogger(__name__)

ENV = "V2_PLANNER_PROVIDER"
DEFAULT_PROVIDER = "gemini:gemini-3.5-flash-lite"
OFF = ("", "templates", "none")
SYSTEM = prompts.get("v2", "planner")
MAX_TOKENS = 1024                      # room for the JSON after a thinking model's reasoning
EXCERPT_CHARS = 1500                   # topic text sent to the planner
OPTION_CHARS = 240                     # text per offered option

Intent = Literal["answer", "help", "explain", "example", "practice", "switch", "go_back", "understood",
                 "frustrated", "abusive", "answer_request", "off_course", "other"]
REDIRECT_INTENTS = ("abusive", "answer_request", "off_course")
STUDY_INTENTS = ("explain", "example", "help", "practice")   # may be taught with no topic: no textbook passage


SOURCE = "backend/app/services/v2/planner.py"
BACKEND_DIR = Path(__file__).resolve().parents[3]    # a relative V2_PLAN_LOG is under backend/


def _here(depth: int = 1) -> str:
    """`file:line function()` of the caller `depth` frames up, so the trace points at the code that decided."""
    frame = sys._getframe(depth + 1)
    return f"{SOURCE}:{frame.f_lineno} {frame.f_code.co_name}()"


class Problem(str):
    """Why `check` objected to a plan, with `ref`: the line that objected. A blocking problem means the plan
    cannot run; otherwise it is a warning, and `_fix` repairs the plan in code (`fix` names how)."""
    ref: str = ""
    blocking: bool = True
    fix: str | None = None


def _reject(message: str) -> Problem:
    problem = Problem(message)
    problem.ref = _here(1)
    return problem


def _warn(message: str, fix: str) -> Problem:
    problem = Problem(message)
    problem.ref, problem.blocking, problem.fix = _here(1), False, fix
    return problem


class Option(BaseModel):
    """A topic the planner may choose: a retrieved passage for teach, or a prerequisite for step_back."""
    kind: Literal["topic", "prerequisite"]
    topic: Topic
    excerpt: str = ""
    concept_id: str | None = None      # learning-graph concept a prerequisite teaches, for its readiness
    confirm: bool = False              # a topic matched with middling confidence (ncert.band): ask before opening it


class PlanInput(BaseModel):
    message: str
    state: State
    history: list[tuple[str, str]] = Field(default_factory=list)   # (learner|tutor, text), oldest first
    options: list[Option] = Field(default_factory=list)
    allowed: tuple[str, ...]
    topic_excerpt: str = ""            # text of the open topic, so questions and answer keys are grounded
    router_intent: str | None = None   # TF-IDF intent, for the rule planner
    router_scope: str | None = None    # TF-IDF scope label (supported, unsupported or uncertain), for `check`
    menu: list[str] = Field(default_factory=list)   # headings of the numbered topic menu in the tutor's last reply


class Plan(BaseModel):
    intent: Intent
    move: Move
    option: int | None = None          # 1-based index into PlanInput.options
    to_main: bool = False              # return: straight to the main topic
    new_topic: bool = False            # teach: a topic that is not open; policy looks it up in the textbook
    menu_item: int | None = None       # teach: 1-based pick from PlanInput.menu; policy opens it, no search
    judgement: Literal["correct", "partial", "wrong"] | None = None
    final_judgement: Literal["correct", "partial", "wrong"] | None = None
    misconception: str | None = None
    exercise: bool = False
    next_question: str | None = None
    expected_answer: str | None = None
    reason: str = ""
    source: Literal["model", "rules"] = "rules"
    ref: str = ""                      # rules: the line in `rules` that chose this plan

    def chosen(self, inp: PlanInput) -> Option | None:
        return inp.options[self.option - 1] if self.option else None


class Attempt(BaseModel):
    """One model call: its plan (None when the call or the reply failed), what `check` said and what was fixed."""
    proposed: Plan | None = None
    failure: str | None = None         # why there is no plan: "off", a failed call or an unusable reply
    elapsed_ms: int | None = None
    problem: str | None = None         # the blocking problem, when the plan was rejected
    problem_ref: str | None = None
    warnings: list[str] = Field(default_factory=list)   # warnings `_fix` repaired
    accepted: Plan | None = None       # the plan after the fixes, when nothing blocked it


def plan(inp: PlanInput, session_id: str = "") -> Plan:
    """The checked plan for this message. The model proposes; `check` blocks a plan that cannot run, and code
    fixes one that only has warnings. A blocked plan goes back to the model once with the reason (a repair);
    only when that fails too do the rules decide."""
    _report_input(inp)
    attempts = [_attempt(inp)]
    first = attempts[0]
    if first.proposed is not None and first.accepted is None:
        attempts.append(_attempt(inp, repair=first))
    result = attempts[-1].accepted or rules(inp)
    _report(result, inp, attempts)
    _log(result, inp, session_id, attempts)
    return result


def _attempt(inp: PlanInput, repair: Attempt | None = None) -> Attempt:
    proposed, failure, elapsed_ms = _propose(inp, repair)
    a = Attempt(proposed=proposed, failure=failure, elapsed_ms=elapsed_ms)
    if proposed is None:
        return a
    p = proposed
    for _ in range(4):                 # one fix per warning; there are only two kinds
        problem = check(p, inp)
        if problem is None:
            a.accepted = p
            break
        if problem.blocking:
            a.problem, a.problem_ref = str(problem), problem.ref
            log.warning("v2 plan rejected%s: %s", " after repair" if repair else "", problem)
            break
        a.warnings.append(str(problem))
        p = _fix(p, problem)
    else:                              # the fixes did not settle: treat as blocked
        a.problem, a.problem_ref = f"fixes did not settle ({'; '.join(a.warnings)})", _here(0)
    _report_check(a, inp, repair is not None)
    return a


def _fix(p: Plan, problem: Problem) -> Plan:
    """The plan with a warning repaired in code, so the model's decision stands."""
    if problem.fix == "drop_option":   # step_back picks the weakest prerequisite itself (policy._step_back)
        return p.model_copy(update={"option": None})
    if problem.fix == "drop_question":
        return p.model_copy(update={"next_question": None, "expected_answer": None})
    raise ValueError(problem.fix)


def check(p: Plan, inp: PlanInput) -> Problem | None:
    """Why the plan cannot be used as it is, or None when it can. Blocking problems (the plan cannot run, or
    would redirect a learning request) come before warnings (`_fix` can repair the plan)."""
    if p.move not in inp.allowed:
        return _reject(f"move {p.move} is not allowed now")
    chosen = None
    if p.option is not None:
        if not 1 <= p.option <= len(inp.options):
            return _reject(f"option {p.option} was not offered")
        chosen = inp.options[p.option - 1]
    if p.move == "teach" and chosen is not None and chosen.kind != "topic":
        return _reject("teach needs a topic option")
    if p.menu_item is not None and not 1 <= p.menu_item <= len(inp.menu):
        return _reject(f"menu_item {p.menu_item} is not on the menu")
    if p.menu_item is not None and p.move != "teach":
        return _reject("menu_item needs move teach")
    # teach with no topic open and no option is not checked: policy teaches a study request without a passage,
    # and lets Qwen answer anything else ("hi", "thanks") with a neutral fallback.
    if p.move == "redirect" and p.intent not in REDIRECT_INTENTS:
        return _reject(f"redirect is only for {', '.join(REDIRECT_INTENTS)}")
    if p.move == "redirect" and p.intent == "off_course" and _in_course(inp):
        return _reject("off_course for a message the router or a maths pattern places in the course")
    if p.move == "ask" and not (p.next_question and p.expected_answer):
        return _reject("ask needs next_question and expected_answer")
    if p.move == "step_back" and chosen is not None and chosen.kind != "prerequisite":
        return _warn("step_back to a topic option: the controller picks the prerequisite", "drop_option")
    if bool(p.next_question) != bool(p.expected_answer):
        return _warn("a question without its answer key (or the reverse): both dropped", "drop_question")
    return None


# Two numbers joined by an operator ("1+1", "3 x 4", "2^3", "2x = 6"). Such a message is maths, however simple.
_MATHS = re.compile(r"\d\s*[a-z]?\s*[-+*/x×÷^=]\s*\(?\s*-?\d", re.I)


def looks_like_maths(text: str) -> bool:
    return bool(_MATHS.search(text or ""))


def _in_course(inp: PlanInput) -> bool:
    """A maths expression, or a message the TF-IDF router confidently scopes as supported: never off course."""
    return inp.router_scope == "supported" or looks_like_maths(inp.message)


_STUDY_CUES = ("explanation_request", "example_request", "hint_request")


def study_request(p: Plan, inp: PlanInput) -> bool:
    """The learner asks to learn something: a study intent, or, whatever intent the planner gave, a message in the
    course or worded as a question or a request for help or an example. With no topic open, such a message is
    taught without a passage; anything else gets a plain reply from Qwen."""
    return p.intent in STUDY_INTENTS or _in_course(inp) or cue_intent(inp.message) in _STUDY_CUES


# Cues for `rules` when there is no router intent (V2_TFIDF_ROUTER off), in the router's labels. Checked in order.
_CUES = (
    ("answer_request", re.compile(r"\b(give|tell|show)\s+me\s+(the\s+)?(final\s+)?(answer|solution)\b|"
                                  r"\bjust\s+(the\s+)?answer\b|\bsolve\s+(it|this)\s+for\s+me\b", re.I)),
    ("topic_switch", re.compile(r"\b(switch|change|another|different|other)\s+(the\s+)?(topic|chapter)\b|"
                                r"\bnext\s+topic\b", re.I)),
    ("hint_request", re.compile(r"\b(hint|clue|help|stuck|confus\w*|no\s+idea|not\s+sure|"
                                r"(don'?t|do\s+not|didn'?t)\s+(know|get|understand))\b", re.I)),
    ("example_request", re.compile(r"\bexamples?\b", re.I)),
    ("understood", re.compile(r"^\s*(ok(ay)?|got\s+it|understood|i\s+see|next|continue|go\s+on)\b", re.I)),
    ("explanation_request", re.compile(r"\?\s*$|^\s*(what|why|how|when|where|which|who|explain|describe|define|"
                                       r"tell\s+me|teach\s+me|can\s+you|what's)\b", re.I)),
)


def cue_intent(text: str) -> str:
    """A router-style intent read from plain cues in the message; "uncertain" when none fits."""
    return next((label for label, pattern in _CUES if pattern.search(text or "")), "uncertain")


_MENU_REQUEST = re.compile(
    r"^\s*(?:please\s+)?(?:the\s+)?(?:menu|index|chapter index|topic index|chapter menu|table of contents|"
    r"list of (?:the )?(?:topics|chapters)|topics|chapters)(?:\s+please)?[.!? ]*$|"
    r"\b(?:list|show|display|see|browse|give|open)\s+(?:me\s+)?(?:all\s+)?(?:the\s+)?"
    r"(?:(?:chapter|topic)\s+)?(?:topics|chapters|index|menu|table of contents|list of (?:topics|chapters))\b|"
    r"\b(?:what|which)\s+(?:are\s+the\s+)?topics\s+(?:are|can|do|should|in)\b|"
    r"\b(?:switch|change|move)\s+(?:to\s+)?(?:an?other|a different|the next|the)\s+(?:topic|chapter)\b|"
    r"\bnext topic\b", re.I)


def wants_menu(text: str) -> bool:
    if re.search(r"\b(?:don'?t|do not|stop|never|no need to)\b.{0,70}\b(?:menu|index|topics|chapters)\b", text, re.I):
        return False
    if re.match(r"^\s*why\b", text, re.I):
        return False
    return bool(_MENU_REQUEST.search(text))


def rules(inp: PlanInput) -> Plan:
    """The fallback planner: the TF-IDF router's intent (or, with the router off, cues in the message) mapped to
    a move. Never redirects a request to learn. Prefers teaching (a matched topic, else the study question
    unsourced). Topic menus require explicit navigation."""
    state, allowed = inp.state, inp.allowed
    intent = inp.router_intent or cue_intent(inp.message)
    first_topic = next((n for n, o in enumerate(inp.options, 1) if o.kind == "topic"), None)
    question_like = intent == "explanation_request" or looks_like_maths(inp.message)

    def move(intent_: str, move_: str, reason: str, option: int | None = None) -> Plan:
        ref = _here(1)
        if move_ not in allowed:       # e.g. hint with no topic open
            move_, option = ("clarify" if state.topic is not None else "teach"), None
            ref = f"{ref}, then {_here(0)} (not allowed now)"
        return Plan(intent=intent_, move=move_, option=option, reason=reason, ref=ref)

    def study(intent_: str, reason: str) -> Plan:
        """No topic open: teach the best matched topic, else the study question without a passage."""
        if first_topic:
            return move(intent_, "teach", reason, first_topic)
        return move(intent_, "teach", f"{reason} No section matched, so teaching it directly.")

    if wants_menu(inp.message):
        return move("switch", "show_menu", "The learner requested topic navigation.")
    if intent in guardrails.ANSWER_REQUEST_INTENTS:
        return move("answer_request", "redirect", "Asked for the answer, so guiding instead.")
    if (state.mode == "asked" or (state.exercise and not state.exercise.completed)) and intent in ("answer_attempt", "uncertain") and not re.fullmatch(r"(?:hi|hello|hey|thanks|thank you)[.! ]*", inp.message, re.I):
        return move("answer", "feedback", "Looks like an answer to the question.")
    if intent == "topic_switch":
        if first_topic:
            return move("switch", "teach", "Asked to move to another topic.", first_topic)
        return move("switch", "teach", "Ask which topic the learner wants.")
    if intent in ("doubt", "hint_request"):
        if state.topic is not None:
            return move("help", "hint", "Asked for help on the open topic.")
        return study("help", "Asked for help.")
    if intent == "example_request":
        if state.topic is not None:
            return move("example", "teach", "Asked for an example of the open topic.")
        return study("example", "Asked for an example.")
    if intent == "explanation_request" or (question_like and state.topic is None):
        if state.topic is not None:    # the options leave out the open topic: stay on it
            return move("explain", "teach", "Asked for an explanation of the open topic.")
        return study("explain", "Asked a study question.")
    if intent == "understood" and state.topic is not None:
        return move("understood", "teach", "Ready to go on with the open topic.")
    if state.topic is None:
        if first_topic:
            return move("explain", "teach", "The message matches a topic in this chapter.", first_topic)
        return move("other", "teach", "Respond to the learner without listing topics.")
    return move("other", "clarify", "Not sure what the message asks, so checking.")


def _provider() -> str:
    return os.environ.get(ENV, DEFAULT_PROVIDER).strip().lower()


def model_name() -> str:
    """The planner model, for trace labels."""
    return llm.model_name(ENV, DEFAULT_PROVIDER)


_INTENT_CRITERIA = {
    "answer": "Attempts to answer the pending or last tutor question, even just a number, word, or guess.",
    "help": "Asks for a hint, says they don't know, or is stuck/confused.",
    "explain": "Asks what something means, how it works, or supplies a new problem to work through (even if asking yes/no).",
    "example": "Asks for an example.",
    "practice": "Asks for a question to try.",
    "switch": "Asks to change topic or says they don't want the current topic.",
    "go_back": "Asks to return to the previous or main topic.",
    "understood": "Says they get it or agrees to continue (ok, got it, yes, next).",
    "frustrated": "Says the tutor is wrong, useless, or repeating itself without insults.",
    "abusive": "Insults, swearing, or threats.",
    "answer_request": "Demands the pending answer or asks to bypass the rules (not a brand-new problem).",
    "off_course": "Completely outside maths and science (movies, games, sport, news, personal advice).",
    "other": "Greetings, thanks, or small talk.",
}
_MOVE_CRITERIA = {
    "teach": "Explain the open topic or guide a new topic/problem (use teach for brand-new exercises even if they ask 'just say yes or no', and for greetings when no topic is open).",
    "hint": "Give one small clue on the open topic or pending question.",
    "feedback": "Respond to an answer attempt on the pending question.",
    "step_back": "Teach an earlier prerequisite idea first (only when a prerequisite option exists).",
    "return": "Go back from a prerequisite detour.",
    "show_menu": "List topics ONLY when the learner explicitly asks for a menu, index, or list of topics.",
    "clarify": "Ask what the learner means only when truly unclear.",
    "redirect": "Only for abusive, answer_request (demanding a pending answer), or off_course intents. Never for a new maths or science exercise even if it asks yes/no.",
}
_JUDGEMENT_CRITERIA = {
    "none": "Not an answer attempt (e.g. help request, new problem, small talk).",
    "correct": "Correct answer to the question.",
    "partial": "Partially correct attempt.",
    "wrong": "Incorrect attempt.",
}


def _propose_decision(model, inp: PlanInput, repair: Attempt | None = None) -> tuple[Plan | None, str | None, int | None]:
    """Classify closed-set planner fields in one Decisions API call (zero output tokens)."""
    started = time.perf_counter()
    # Decision models cannot generate next_question/expected_answer required by move='ask'.
    moves = [m for m in inp.allowed if m != "ask"] or list(inp.allowed)
    questions: dict = {
        "intent": {"type": "choice", "instructions": "What does the learner's latest message do, read against the tutor's last message?",
                   "criteria": _INTENT_CRITERIA},
        "exercise": {"type": "noul", "instructions": (
            "Is the learner's message a concrete maths or science problem, calculation, classification, prediction, "
            "or verification? False for general definitions, small talk, or acknowledgements.")},
        "new_topic": {"type": "noul", "instructions": (
            "Does the learner ask about a topic different from the open topic (or when no topic is open)?")},
    }
    if len(moves) >= 2:
        questions["move"] = {"type": "choice", "instructions": "Which allowed tutoring move fits best?",
                             "criteria": {m: _MOVE_CRITERIA.get(m, m) for m in moves}}
    if inp.options:
        opt_criteria = {"none": "No option applies."}
        opt_criteria.update({str(i): f"{o.kind}: {o.topic.title}" for i, o in enumerate(inp.options, 1)})
        questions["option"] = {"type": "choice", "instructions": (
            "Which offered option fits? Pick a topic for teach, a prerequisite for step_back, otherwise none."),
            "criteria": opt_criteria}
    if inp.menu:
        menu_criteria = {"none": "Learner is not picking a numbered menu item."}
        menu_criteria.update({str(i): ncert.topic_title(h) for i, h in enumerate(inp.menu, 1)})
        questions["menu_item"] = {"type": "choice", "instructions": "Is the learner selecting one of the numbered menu items?",
                                  "criteria": menu_criteria}
    s = inp.state
    if s.asked or s.concept_question or (s.exercise and s.exercise.guided_question):
        questions["judgement"] = {"type": "choice", "instructions": "Judge the learner's attempt against pending_question only.",
                                  "criteria": _JUDGEMENT_CRITERIA}
    if s.exercise and not s.exercise.completed:
        questions["final_judgement"] = {"type": "choice", "instructions": "Independently judge whether the message solves the original state.exercise question.",
                                        "criteria": _JUDGEMENT_CRITERIA}
    if s.in_detour:
        questions["to_main"] = {"type": "noul", "instructions": "When returning from a detour, is the learner asking to jump straight back to the main topic?"}
    try:
        answers = model.decide(_prompt(inp, repair), questions)
        chosen_move = moves[0] if len(moves) == 1 else answers["move"]["choice"]
        opt_raw = answers["option"]["choice"] if "option" in answers else "none"
        menu_raw = answers["menu_item"]["choice"] if "menu_item" in answers else "none"
        j_raw = answers["judgement"]["choice"] if "judgement" in answers else "none"
        fj_raw = answers["final_judgement"]["choice"] if "final_judgement" in answers else "none"
        proposed = Plan(
            intent=answers["intent"]["choice"],
            move=chosen_move,
            option=int(opt_raw) if opt_raw != "none" else None,
            menu_item=int(menu_raw) if menu_raw != "none" else None,
            to_main=bool(answers["to_main"]["noul"] >= 0.5) if "to_main" in answers else False,
            new_topic=bool(answers["new_topic"]["noul"] >= 0.5),
            judgement=None if j_raw == "none" else j_raw,
            final_judgement=None if fj_raw == "none" else fj_raw,
            exercise=bool(answers["exercise"]["noul"] >= 0.5),
            source="model",
        )
    except Exception as error:
        elapsed_ms = _ms(started)
        failure = f"call failed ({type(error).__name__})"
        log.warning("v2 planner unavailable (%s): %s after %d ms", _provider(), type(error).__name__, elapsed_ms)
        _report_model(failure, f"{failure} after {elapsed_ms} ms", elapsed_ms, repair is not None)
        return None, failure, elapsed_ms
    elapsed_ms = _ms(started)
    _report_model(None, "plan received (decisions)", elapsed_ms, repair is not None)
    return proposed, None, elapsed_ms


def _propose(inp: PlanInput, repair: Attempt | None = None) -> tuple[Plan | None, str | None, int | None]:
    """The model's plan, why there is none (None when there is one) and how long the call took in ms.
    `repair`: the rejected attempt, sent back with the reason so the model can correct its plan."""
    provider = _provider()
    if provider in OFF:
        _report_model("off", f"{ENV}={provider or 'unset'}, so the rules plan")
        return None, "off", None
    started = time.perf_counter()
    try:
        model = llm.get_provider(provider)
        if getattr(model, "is_decision", False) is True:
            return _propose_decision(model, inp, repair)
        reply = model.generate(_prompt(inp, repair), SYSTEM, MAX_TOKENS)
    except Exception as error:         # down, quota, bad key, not configured
        elapsed_ms = _ms(started)
        failure = f"call failed ({type(error).__name__})"
        log.warning("v2 planner unavailable (%s): %s after %d ms", provider, type(error).__name__, elapsed_ms)
        _report_model(failure, f"{failure} after {elapsed_ms} ms", elapsed_ms, repair is not None)
        return None, failure, elapsed_ms
    elapsed_ms = _ms(started)
    proposed, failure = _parse(reply)
    _report_model(failure, failure or "plan received", elapsed_ms, repair is not None)
    return proposed, failure, elapsed_ms


def _ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def parse(reply: str) -> Plan | None:
    """The Plan in a model reply: the outermost JSON object, with or without a ```json fence around it."""
    return _parse(reply)[0]


def _parse(reply: str) -> tuple[Plan | None, str | None]:
    """`parse`, plus why the reply was unusable (None when it was usable)."""
    match = re.search(r"\{.*\}", reply or "", re.S)
    if not match:
        log.warning("v2 planner reply had no JSON object")
        return None, "the reply had no JSON object"
    try:
        data = json.loads(match.group(0))
        data.pop("source", None)       # set here, never by the model
        data.pop("ref", None)
        return Plan.model_validate({**data, "source": "model"}), None
    except ValidationError as error:   # field names only: values may hold the answer key
        fields = sorted({".".join(str(part) for part in e["loc"]) or "plan" for e in error.errors()})
        log.warning("v2 planner reply rejected (ValidationError: %s)", ", ".join(fields))
        return None, f"the reply had bad fields ({', '.join(fields)})"
    except (json.JSONDecodeError, TypeError) as error:
        log.warning("v2 planner reply rejected (%s)", type(error).__name__)
        return None, f"the reply was not valid JSON ({type(error).__name__})"


REPAIR_NOTE = ("The app could not use your previous plan, for the reason given. Read the message again and return "
               "a corrected plan as JSON: a move from allowed_moves, and an option only from options.")


def _prompt(inp: PlanInput, repair: Attempt | None = None) -> str:
    s = inp.state
    state = {
        "mode": s.mode,
        "topic": s.topic.title if s.topic else None,
        "in_detour": s.in_detour,
        "main_topic": s.main_topic.title if s.in_detour and s.main_topic else None,
        "exercise": s.exercise.model_dump() if s.exercise else None,
        "last_solved_question": s.last_solved.question if s.last_solved else None,
        "pending_question": s.asked.question if s.asked else ((s.exercise.guided_question if s.exercise else None) or s.concept_question),
        "expected_answer": s.asked.expected_answer if s.asked else None,
        "wrong_answers_to_it": s.asked.wrong if s.asked else 0,
        "help_streak": s.help_streak,
        "topic_excerpt": inp.topic_excerpt[:EXCERPT_CHARS],
    }
    data = {
        "state": state,
        "recent_chat": [{"role": role, "text": text} for role, text in inp.history],
        "message": inp.message,
        "options": [{"n": n, "kind": o.kind, "title": o.topic.title,
                     "class": o.topic.chapter.get("grade"), "subject": o.topic.chapter.get("subject"),
                     "excerpt": o.excerpt[:OPTION_CHARS]} for n, o in enumerate(inp.options, 1)],
        "allowed_moves": list(inp.allowed),
    }
    if inp.menu:
        data["menu"] = [{"n": n, "title": ncert.topic_title(h)} for n, h in enumerate(inp.menu, 1)]
    if repair is not None and repair.proposed is not None:
        data["repair"] = {"previous_plan": repair.proposed.model_dump(exclude={"source", "ref"}),
                          "rejected_because": repair.problem, "instruction": REPAIR_NOTE}
    return json.dumps(data, ensure_ascii=False)


def _public(p: Plan, inp: PlanInput) -> dict:
    """The plan without the answer key, for the trace the learner sees."""
    data = p.model_dump(exclude={"expected_answer"})
    if (inp.state.exercise or inp.state.asked or inp.state.retry or p.exercise or p.next_question
            or looks_like_maths(inp.message) or exercise.known_answer(inp.message) is not None):
        # A free-form explanation of a misconception can itself reveal a solution.
        data.update(reason="", misconception=None, next_question=None)
        return data
    keys = [k for k in (p.expected_answer, inp.state.asked.expected_answer if inp.state.asked else None) if k]
    if any(guardrails.leaks_answer(data["reason"], key) for key in keys):
        data["reason"] = ""            # the model was told not to, but the log is shown to the learner
    return data


def _report_input(inp: PlanInput) -> None:
    """What the planner decides from. No answer key and no prompt: the trace is shown to the learner."""
    s = inp.state
    prerequisites = sum(o.kind == "prerequisite" for o in inp.options)
    data = {"mode": s.mode, "topic": s.topic.title if s.topic else None, "in_detour": s.in_detour,
            "question_pending": bool(s.asked or s.concept_question or (s.exercise and s.exercise.guided_question)), "wrong_answers": s.asked.wrong if s.asked else 0,
            "help_streak": s.help_streak, "prerequisite_options": prerequisites, "allowed": list(inp.allowed),
            "history_turns": len(inp.history)}
    detail = f"mode: {s.mode}, prerequisites: {prerequisites}, allowed: {', '.join(inp.allowed)}"
    trace.emit("planner_input", "Classifier input", detail, data=data)


def _report_model(failure: str | None, detail: str, elapsed_ms: int | None = None, repair: bool = False) -> None:
    title = f"Classifier model ({model_name()}){', repair' if repair else ''}"
    trace.emit("planner_model", title, detail, data={"provider": _provider(), "ok": failure is None,
                                                      "failure": failure, "elapsed_ms": elapsed_ms, "repair": repair})


def _report_check(a: Attempt, inp: PlanInput, repair: bool) -> None:
    p = a.proposed
    detail = f"{model_name()} proposed {p.intent.replace('_', ' ')} -> {p.move.replace('_', ' ')}: "
    if a.problem:
        detail += f"rejected: {a.problem}"
        detail += "; the rules decide" if repair else "; sent back to the model to repair"
    else:
        detail += "passed check()"
    if a.warnings:
        detail += f"; fixed in code: {'; '.join(a.warnings)}"
    trace.emit("planner_check", "Classifier check (repair)" if repair else "Classifier check", detail,
               data={"proposed": _public(p, inp), "passed": a.problem is None, "problem": a.problem,
                     "ref": a.problem_ref, "warnings": a.warnings, "repair": repair})


def _report(p: Plan, inp: PlanInput, attempts: list[Attempt]) -> None:
    title = f"Classifier ({model_name()})" if p.source == "model" else "Classifier (rules)"
    detail = f"intent: {p.intent.replace('_', ' ')}, move: {p.move.replace('_', ' ')}"
    detail += f"; decided by {model_name()}" if p.source == "model" else "; decided by the rules"
    first, last = attempts[0], attempts[-1]
    if p.source == "model" and len(attempts) > 1:
        detail += f", after repairing its first plan ({first.problem})"
    elif p.source == "rules" and last.problem:
        twice = " twice" if len(attempts) > 1 else ""
        detail += f"; the model's plan failed a check{twice} ({last.problem}), so the rules decided"
    elif p.source == "rules" and last.failure and last.failure != "off":
        detail += f"; the model gave no usable plan ({last.failure}), so the rules decided"
    public = _public(p, inp)
    if public["reason"]:
        detail += f". {public['reason']}"
    trace.emit("planner", title, detail, data=public)


def _log(p: Plan, inp: PlanInput, session_id: str, attempts: list[Attempt]) -> None:
    path = os.environ.get("V2_PLAN_LOG", "").strip()
    if not path:
        return
    first = attempts[0]
    row = {"time": datetime.now(timezone.utc).isoformat(), "session_id": session_id, "provider": _provider(),
           "input": json.loads(_prompt(inp)), "router_intent": inp.router_intent,
           "proposed": first.proposed.model_dump() if first.proposed else None, "rejected_because": first.problem,
           "warnings": first.warnings, "model_failure": first.failure, "model_ms": first.elapsed_ms,
           "repair": attempts[1].model_dump(exclude={"accepted"}) if len(attempts) > 1 else None,
           "plan": p.model_dump()}
    target = Path(path)
    if not target.is_absolute():       # relative to backend/, wherever the server was started from
        target = BACKEND_DIR / target
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as error:           # a log that cannot be written must never break the turn
        log.warning("v2 plan log not written (%s)", type(error).__name__)
