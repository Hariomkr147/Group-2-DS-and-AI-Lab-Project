"""Model-first tutoring controller. Decisions and verified keys are private state.

The teacher (Qwen) writes every educational reply. This controller never selects
domain-specific canned questions: it tracks the real question displayed, grades
the learner, adjusts scaffolding, and supplies a semantic instruction to Qwen.
"""
import re

from fastapi import HTTPException

from ...schemas import Action, InputLabel
from .. import guardrails, ncert, trace
from . import critic, exercise, planner, policy, state as state_mod
from .state import Asked, Exercise, Topic

_ACK = re.compile(r"^(?:ok(?:ay)?|got it|understood|thanks|thank you|i understand|makes sense|done)[.! ]*$", re.I)
_GREETING = re.compile(r"^(?:hi|hello|hey|good (?:morning|evening|afternoon))[.! ]*$", re.I)
_POLAR = re.compile(r"^\s*(?:is|are|does|do|did|will|would|should|can|has|have)\b", re.I)
_TASK = re.compile(r"\b(?:find|solve|calculate|evaluate|compute|predict|classify|prove|how many|how much|"
                   r"mean of|average of|yes or no|true or false)\b", re.I)
_HELP = {"help", "frustrated", "example", "answer_request"}

# An adaptive ladder, inspired by the working tutor. These are instructions for
# the teacher, not text shown to the learner. Never unlock the final solution.
_LADDER = (
    "Ask a concrete first step that uses the information in this exact problem.",
    "Give a more explicit relevant rule or method and narrow the question.",
    "Use a short analogy or another representation to clarify the missing idea.",
    "Use a small prediction or a different worked example with a different answer, then ask the next step in the original problem.",
    "Make the remaining step as small as possible, giving the relevant method but leaving the learner to calculate or decide the answer.",
)


def is_exercise(text, plan):
    return bool(plan.exercise or exercise.known_answer(text) is not None or planner.looks_like_maths(text)
                or _TASK.search(text) or (_POLAR.match(text) and not re.match(
                    r"^\s*can you (?:explain|describe|define|help)\b", text, re.I)))


def _new_problem(text, plan, active, pending):
    if not is_exercise(text, plan) or _ACK.fullmatch(text) or _GREETING.fullmatch(text):
        return False
    if not active and not pending:
        return plan.intent not in ("abusive", "off_course")
    # An answer, continuation, or request for the existing answer is not a new problem.
    if active and exercise.same_question(active.question, text):
        # An explicit repeat request AFTER completion is a fresh practice
        # exercise. Never silently reopen it for an acknowledgement or answer.
        return bool(active.completed and plan.intent not in ("answer", "understood", "abusive", "off_course"))
    if plan.intent in ("answer", "understood", "go_back", "abusive", "off_course"):
        return False
    explicit = bool(exercise.known_answer(text) is not None or _TASK.search(text) or (
        _POLAR.match(text) and not re.match(r"^\s*(?:is|are|does|do|will|can|has|have)\s+(?:it|that|this|you)\b", text, re.I)))
    if plan.intent in _HELP and not explicit:
        return False
    return explicit or bool(plan.exercise and text.rstrip().endswith("?") and plan.new_topic)


def _pending(st):
    return st.asked.question if st.asked else ((st.exercise.guided_question if st.exercise else None) or st.concept_question)


def _recover(st, history):
    """Migrate old sessions whose actually displayed question was never saved."""
    active = st.exercise
    if not active or active.completed or _pending(st) or active.awaiting_final:
        return
    starts = [i for i, (role, msg) in enumerate(history) if role == "learner" and exercise.same_question(msg, active.question)]
    if starts:
        for role, msg in reversed(history[starts[-1] + 1:]):
            if role == "tutor" and exercise.guided_question(msg):
                active.guided_question = exercise.guided_question(msg)
                return


def _is_attempt(text, plan, pending, active):
    if not (pending or active) or _ACK.fullmatch(text) or _GREETING.fullmatch(text) or text.rstrip().endswith("?"):
        return False
    if guardrails.numeric_answer(exercise.candidate(text)) or (active and exercise.matches(text, active.final_answer)):
        return True
    if plan.intent in _HELP or plan.intent in ("switch", "go_back", "abusive", "off_course"):
        return False
    return (plan.intent == "answer" or guardrails.numeric_answer(exercise.candidate(text))
            or planner.cue_intent(text) in ("answer_attempt", "uncertain")
            or bool(pending and plan.intent in ("other", "understood")))


def _topic_context(db, session, st, plan, gathered, *, switch=False):
    """Use approved textbook evidence when relevant; never make the student hunt a passage."""
    if st.stack and (switch or plan.move == "return"):
        st.go_back(to_main=True)
    if plan.menu_item and st.menu_chapter and 1 <= plan.menu_item <= len(st.menu):
        try:
            row = ncert.topic_passage(st.menu_chapter, st.menu[plan.menu_item - 1])
        except HTTPException:
            row = None
        if row:
            st.open_topic(Topic.from_passage(row))
            return row
    active = st.exercise
    chosen = plan.chosen(gathered.inp)
    if chosen and chosen.kind != "topic":
        chosen = None
    if chosen is None and (switch or st.topic is None or plan.new_topic):
        chosen = policy._find_topic(st, plan, state_mod.scope(session), gathered.inp.message)
    # A tentative match can be helpful evidence but is not a verified saved topic.
    if chosen:
        if not chosen.confirm and chosen.topic != st.topic:
            st.open_topic(chosen.topic)
            st.exercise = active
            trace.emit("retrieval", "Textbook topic", chosen.topic.title)
        elif chosen.confirm and switch and st.topic != chosen.topic:
            st.topic, st.stack, st.mode = None, [], "choosing"
        return policy.passage_of(chosen.topic)
    if switch and st.topic:
        # Don't ground a new, unmatched problem in the previous unrelated chapter.
        st.topic, st.stack, st.mode = None, [], "choosing"
        return None
    return gathered.passage if st.topic else None


def _teacher(action, passage, intent, brief, *, judgement=None, required=False, label=InputLabel.ON_TOPIC):
    return policy.Move(action, label=label, passage=passage, mode="guide" if required else "explain",
                       goal="guide" if required else "explain", brief=brief, intent=intent,
                       judgement=judgement, require_question=required)


def _suggestion(plan, active, st):
    """Use a diagnostic model's optional next-step idea as context only, never as the public reply."""
    question = plan.next_question
    if (not question or not exercise.guided_question(question) or len(question) > 240
            or (active and exercise.same_question(question, active.question))
            or (st.last_solved and exercise.same_question(question, st.last_solved.question))
            or (plan.expected_answer and exercise.reveals(question, plan.expected_answer))):
        return ""
    return " A possible next reasoning target from the diagnostician is: " + question + " Use it only if useful; formulate the actual reply yourself."


def _record(db, session, st, correct):
    if st.topic:
        policy._record(db, session, st.topic, correct)


def _complete(db, session, st, gathered):
    if st.main_topic:
        policy._record(db, session, st.main_topic, True)
    active = st.exercise
    st.last_solved = Asked(question=active.question, expected_answer=active.final_answer or gathered.inp.message)
    st.finish_exercise()
    trace.emit("answer_check", "Original exercise verified", "complete; no further question")
    return _teacher(Action.DONE, policy.passage_of(st.topic) if st.topic else gathered.passage, "completed",
                    "The original exercise has been verified correct. Acknowledge the student's actual reasoning in a brief statement and stop. Do not ask another question.",
                    judgement="correct")


def _grade_step(st, pending, text, active):
    if st.asked and st.asked.question == pending and st.asked.expected_answer:
        key = st.asked.expected_answer
    else:
        key = exercise.known_answer(pending)
    if exercise.matches(text, key):
        return True
    if key and guardrails.numeric_answer(key) and guardrails.numeric_answer(exercise.candidate(text)):
        return False
    if not critic.enabled():
        return None
    return critic.evaluate("step", problem=active.question if active else pending,
                           pending_question=pending, answer=text)


def _advance_hint(active):
    active.failed_attempts += 1
    if active.failed_attempts >= 2:
        active.hint_level = min(len(_LADDER), active.hint_level + 1)
        active.failed_attempts = 0
    return _LADDER[min(len(_LADDER), max(1, active.hint_level)) - 1]


def _scaffold(db, session, st, gathered, action, intent, brief, *, judgement=None, label=InputLabel.ON_TOPIC):
    """When the hint ladder escalates, use an unmastered graph prerequisite if one exists.

    The detour is committed only after Qwen generates an approved question.
    The original exercise remains the completion target throughout.
    """
    active = st.exercise
    if (active and active.hint_level > 1 and active.failed_attempts == 0 and st.topic
            and not st.in_detour and gathered.prerequisites):
        ranked = policy._weakest_first(db, session, list(gathered.prerequisites.values()))
        target = next((row for standing, _, _, row in ranked if standing != policy.KNOWN), None)
        if target:
            topic = Topic.from_passage(target)
            evidence = policy.passage_of(topic)
            if evidence:
                move = _teacher(Action.BACKTRACK, evidence, intent, brief + f" The learning graph identifies {topic.title} as a missing prerequisite. Teach the earlier idea briefly and generate one simpler check that supports the original problem.", judgement=judgement, required=True, label=label)
                move.detour_topic = topic
                trace.emit("prerequisite_check", "Prerequisite check", f"Qwen will check {topic.title}")
                return move
    return _teacher(action, gathered.passage, intent, brief, judgement=judgement, required=True, label=label)


def apply(db, session, st, plan, gathered):
    text = gathered.inp.message
    _recover(st, gathered.inp.history)
    active, pending = st.exercise, _pending(st)
    passage = gathered.passage
    if planner.wants_menu(text):
        # Catalogue is application data, not a generated educational response.
        policy._menu(state_mod.scope(session), st)
        listing = "\n".join(f"{i}. {ncert.topic_title(t)}" for i, t in enumerate(st.menu, 1))
        move = _teacher(Action.ASK, None, "navigation", "The learner explicitly asked to browse topics. Briefly acknowledge the request without inventing a list or asking a question.")
        move.navigation = listing or None
        if not listing:
            move.brief = "The learner asked for available topics, but no chapter catalogue is selected. Ask which class, subject or chapter they want; do not invent topic names."
        return move
    if plan.move == "show_menu":
        plan = planner.rules(gathered.inp)

    new = _new_problem(text, plan, active, pending)
    if active and active.completed and not new and (plan.intent in ("answer", "understood") or _ACK.fullmatch(text)):
        return _teacher(Action.DONE, passage, "acknowledgement", "The previous exercise is complete. Briefly acknowledge this message, without another question or exercise.")
    if new:
        had_previous = bool(active or pending)
        st.asked, st.retry, st.retry_depth, st.last_solved = None, None, 0, None
        st.concept_question, st.concept_attempts = None, 0
        active = Exercise(question=text, final_answer=exercise.known_answer(text))
        st.exercise = active
        if st.stack:
            st.go_back(to_main=True)
        passage = _topic_context(db, session, st, plan, gathered, switch=True)
        st.exercise = active
        trace.emit("pedagogy", "Hint ladder", "first concrete reasoning step")
        move = _teacher(Action.GUIDE, passage, "new_exercise", _LADDER[0] + _suggestion(plan, active, st), required=True)
        move.reset_history = had_previous
        return move

    if active and not active.completed:
        # Check final result independently of a pending intermediate question.
        if _is_attempt(text, plan, pending, active):
            final = exercise.matches(text, active.final_answer)
            if final:
                return _complete(db, session, st, gathered)
            ambiguous_polar = bool(pending and not exercise.same_question(pending, active.question)
                                   and _POLAR.match(pending) and re.fullmatch(r"\s*(?:yes|no|true|false)[.! ]*", text, re.I))
            verdict = False
            if active.final_answer is None and critic.enabled() and not ambiguous_polar:
                verdict = critic.evaluate("completion", problem=active.question, pending_question=pending, answer=text)
                if verdict is True:
                    return _complete(db, session, st, gathered)
            step = _grade_step(st, pending, text, active) if pending else None
            if step is True:
                _record(db, session, st, True)
                st.last_solved = Asked(question=pending, expected_answer=text)
                active.solved_questions.append(pending)
                active.guided_question = None
                st.asked = None
                active.awaiting_final = True
                active.verification_pending = False
                active.failed_attempts = 0
                active.hint_level = max(1, active.hint_level - 1)
                action = Action.PROBE
                if st.in_detour:
                    st.go_back(to_main=True)
                    passage = policy.passage_of(st.topic) if st.topic else None
                    action = Action.ADVANCE
                return _teacher(action, passage, "correct_step",
                                "The learner's answer to the pending step was independently verified correct, but the original exercise is not yet solved. Acknowledge their progress and ask one specific next unfinished step (or ask them to reach the original conclusion). Never repeat the solved step." + _suggestion(plan, active, st),
                                judgement="correct", required=True)
            if verdict is None or (pending and step is None):
                active.verification_pending = True
                move = _teacher(Action.HINT, passage, "unverified", "Verification unavailable; preserve the exact pending question and do not grade or ask a new question.")
                move.verification_unavailable = True
                return move
            active.verification_pending = False
            if pending and step is False:
                _record(db, session, st, False)
            level = _advance_hint(active)
            trace.emit("pedagogy", "Hint ladder", f"level {active.hint_level}: adapt to the learner's attempt")
            return _scaffold(db, session, st, gathered, Action.HINT, "incorrect_or_partial", level + " The attempt is not verified correct. Give a specific helpful clue without confirming or stating the answer; ask one smaller next step.",
                             judgement="wrong" if step is False else "partial")
        if plan.intent == "abusive" or plan.intent == "off_course":
            return _teacher(Action.REDIRECT, passage, "redirect", "Politely keep the discussion on school maths or science; do not answer off-topic requests.", label=InputLabel.OFF_TOPIC)
        if plan.intent == "switch" and not exercise.same_question(text, active.question):
            # Explicit topic change abandons the old exercise, not an accidental classifier menu prediction.
            st.exercise, st.asked, st.last_solved = None, None, None
            passage = _topic_context(db, session, st, plan, gathered, switch=True)
        else:
            level = _advance_hint(active) if plan.intent in _HELP else _LADDER[active.hint_level - 1]
            trace.emit("pedagogy", "Hint ladder", f"level {active.hint_level}")
            return _scaffold(db, session, st, gathered, Action.HINT, "help", level + " Address the learner's latest request directly; do not just ask for their working or tell them to read a passage. Leave the solution to them.",
                             label=InputLabel.ANSWER_REQUEST if plan.intent == "answer_request" else InputLabel.ON_TOPIC)

    # A Qwen-generated check on a general concept is also independently graded.
    if pending and not (active and active.completed) and _is_attempt(text, plan, pending, None):
        verdict = _grade_step(st, pending, text, None)
        if verdict is True:
            _record(db, session, st, True)
            st.last_solved = Asked(question=pending, expected_answer=text)
            st.asked, st.concept_question, st.concept_attempts = None, None, 0
            return _teacher(Action.DONE, passage, "concept_correct", "Acknowledge the correct concept check briefly without another question.", judgement="correct")
        if verdict is None:
            move = _teacher(Action.HINT, passage, "unverified", "Verification unavailable.")
            move.verification_unavailable = True
            return move
        _record(db, session, st, False)
        st.concept_attempts += 1
        return _teacher(Action.HINT, passage, "concept_retry", _LADDER[min(st.concept_attempts, len(_LADDER)-1)] + " Help with the actual concept check, not its answer.", judgement="wrong", required=True)

    if active and active.completed and not new and plan.intent not in ("switch", "practice"):
        followup = not plan.new_topic and bool(re.match(r"^\s*(?:why|how)\s+(?:is|was|did|does)\s+(?:it|that|this)\b|^\s*(?:explain|clarify)\s+(?:it|that|this)\b", text, re.I))
        if followup:
            return _teacher(Action.DONE, passage, "completed_followup", "Answer the learner's follow-up about the completed exercise, without another question or a new exercise.")
        # A new conceptual question must not be forced into the previous
        # completed problem's no-question feedback path.
        st.exercise, st.last_solved, st.asked = None, None, None
        passage = _topic_context(db, session, st, plan, gathered, switch=plan.new_topic)
    if plan.intent in ("off_course", "abusive"):
        return _teacher(Action.REDIRECT, None, "redirect", "Politely redirect to school maths and science.", label=InputLabel.OFF_TOPIC)
    if _ACK.fullmatch(text) and st.last_solved:
        return _teacher(Action.DONE, passage, "acknowledgement", "The previous check has been completed. Briefly acknowledge the learner's thanks and stop without another question.")
    if _ACK.fullmatch(text) or _GREETING.fullmatch(text):
        return _teacher(Action.ASK, None, "conversation", "Respond naturally and briefly to the learner's message; do not invent a teaching topic.")
    if plan.intent in ("switch", "practice") or plan.move == "teach" and (plan.new_topic or st.topic is None) or plan.menu_item:
        if active and active.completed:
            st.exercise, st.last_solved = None, None
        passage = _topic_context(db, session, st, plan, gathered, switch=plan.intent == "switch")
    if plan.intent in ("help", "frustrated", "example", "practice", "answer_request") or plan.move in ("hint", "ask", "step_back"):
        return _teacher(Action.HINT, passage, "concept_help", "Teach the relevant idea in simple words and ask one useful, specific question.", required=True)
    return _teacher(Action.EXPLAIN, passage, "concept", "Answer the student's conceptual question clearly and directly. Use a short explanation or example and at most one relevant understanding check. Do not ask them to locate a sentence in the textbook.")
