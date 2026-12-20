"""V2 exercise replies. A hint must not depend on whether free-form text leaks a key.

The usual policy still judges attempts and chooses a graph prerequisite. For
practice we use fixed hints and a separate, graded task, even with the optional
output guard off. General concept explanations still use the reply writer.
"""
import re
import unicodedata
from dataclasses import replace

from ...schemas import Action
from .. import guardrails, ncert_path
from . import policy
from .state import Asked

_EXERCISE = re.compile(
    r"^\s*(?:is|are|does|do|did|will|would|should|can|has|have)\b|"
    r"\b(?:find|solve|calculate|predict|classify|how many|how much|yes or no|true or false|"
    r"mean of|average of|prime number\?|does it|what current|which is greater)\b", re.I)

# The check uses a separate example. Never use an answer to the failed question as the hint.
_SKILLS = (
    (r"\b(sum|total|add|adding|average|mean)\b",
     "Pair the values from opposite ends of the list. Include each value exactly once.",
     "What is the sum of 6 and 3?", "9"),
    (r"\b(carbon|ethane|atoms?|subscript|molecular formula|bonds?|valency)\b",
     "Sketch the molecule. Label each atom before counting the items the question asks for.",
     "Which chemical symbol represents carbon?", "C"),
    (r"\b(prime|composite|factors?|divis\w*|divide\w*|remainder)\b",
     "Try each possible divisor in order. Keep only those that leave no remainder.",
     "What remainder do you get when you divide 8 by 3?", "2"),
    (r"\b(litmus|acids?|bases?|ph)\b",
     "Keep separate notes for the starting colour, the substance tested and the observed colour.",
     "What is the pH of neutral water at room temperature?", "7"),
    (r"\b(ray|refract\w*|angle|glass|normal)\b",
     "Draw the boundary and the normal before you compare angles.",
     "How many degrees are in a right angle?", "90"),
    (r"\b(current|voltage|resistance|circuit|charge)\b",
     "Label what is known and what is missing on a circuit diagram.",
     "What instrument measures potential difference?", "voltmeter"),
)


def _skill(question):
    return next((row[1:] for row in _SKILLS if re.search(row[0], question, re.I)), (None, None, None))


def _retry(asked):
    clue, _, _ = _skill(asked.question)
    if not clue:
        return asked.question
    if guardrails.leaks_answer(clue.casefold(), asked.expected_answer.casefold()):
        clue = "Try drawing the problem and marking what you know."
    return clue + "\n\n" + asked.question


def _fixed(move, message, **changes):
    # Remove planner-supplied explanations and any automatically appended question.
    return replace(move, fixed=message, goal="", misconception=None, question=None, **changes)


def _check(st, move, old):
    # A local mini-check is also available if the graph has no eligible earlier topic.
    _, question, answer = _skill(old.question)
    if answer and answer.casefold() == old.expected_answer.casefold():
        question, answer = {
            "2": ("What remainder do you get when you divide 9 by 4?", "1"),
            "90": ("How many degrees are in a straight angle?", "180"),
            "9": ("What is the sum of 4 and 3?", "7"),
        }.get(answer, (None, None))
    if st.retry:
        return _fixed(move, "Let's try the smaller step again. " + _retry(old))
    if not question or guardrails.leaks_answer(question.casefold(), old.expected_answer.casefold()):
        if move.action == Action.BACKTRACK:
            st.retry = old.model_copy(update={"wrong": 0})
            st.retry_depth = len(st.stack) - 1
            return _fixed(move, "Let's check an earlier idea. What rule from this section could help with the step you tried?")
        return _fixed(move, "Think about which rule applies, then try the same step again.\n\n" + old.question)
    st.retry = old.model_copy(update={"wrong": 0})
    st.retry_depth = len(st.stack) - int(move.action == Action.BACKTRACK)
    st.ask(question, answer)
    return _fixed(move, "Let's practise a smaller step first.\n\n" + question, action=Action.BACKTRACK)


def _resume(st, move):
    previous = st.retry
    if len(st.stack) > st.retry_depth:
        st.go_back()
    st.retry, st.retry_depth = None, 0
    st.ask(previous.question, previous.expected_answer)
    return _fixed(move, "Let's return to your earlier step.\n\n" + previous.question,
                  action=Action.ADVANCE, passage=policy.passage_of(st.topic))


def _valid(question, key):
    q = unicodedata.normalize("NFKC", question).casefold().strip()
    return (q.count("?") == 1 and q.endswith("?") and len(q) <= 240
            and not re.search(r"[!;:=\n]|\.\s|^(?:yes|no|since|given that|the answer)\b", q)
            and not guardrails.leaks_answer(q, unicodedata.normalize("NFKC", key).casefold()))


def _first_step(text):
    """Verified, checkable starting points, also usable when the planner is offline."""
    t = text.lower().strip()
    mean = re.search(r"\b(?:mean|average)\s+of\s+(.+)", t)
    if mean:
        values = re.sub(r"\band\b", " ", mean[1]).rstrip("?. ")
        if re.fullmatch(r"-?\d{1,8}(?:[ ,]+-?\d{1,8}){1,49}", values):
            return Asked(question="What is the sum of all the values in your list?",
                         expected_answer=str(sum(map(int, re.findall(r"-?\d+", values)))))
    if "ethane" in re.findall(r"\w+", t) and "bond" in t and "how many" in t:
        return Asked(question="Using ethane's molecular formula, how many carbon atoms do you count?",
                     expected_answer="2")
    if "prime" in t and re.search(r"\bis\s+\d+\b", t):
        return Asked(question="How many distinct positive factors must a prime number have?", expected_answer="2")
    if "litmus" in t and ("red" in t or "blue" in t):
        colour = re.search(r"\b(red|blue)\s+litmus", t)
        if colour:
            return Asked(question="What is the starting colour of the litmus paper?", expected_answer=colour[1])
    if "glass" in t and "air" in t and ("ray" in t or "light" in t):
        return Asked(question="What angle in degrees does the normal make with the surface?", expected_answer="90")
    return None


def apply(db, session, st, plan, gathered):
    text = gathered.inp.message
    old = st.asked
    start = _first_step(text)
    if start and old and old.question == start.question and old.expected_answer == start.expected_answer:
        return _fixed(policy.Move(Action.HINT, passage=gathered.passage), _retry(old))
    if start and plan.intent not in ("off_course", "abusive") and plan.move != "return":
        option = plan.chosen(gathered.inp)
        target = plan.option if option and option.kind == "topic" else None
        if not st.topic and not target:
            target = next((i for i, o in enumerate(gathered.inp.options, 1) if o.kind == "topic"), None)
        plan = plan.model_copy(update={"intent": "explain", "move": "teach", "option": target,
                                      "exercise": True, "next_question": start.question,
                                      "expected_answer": start.expected_answer})
    # A bare numeric attempt must reach the judge even during a planner outage.
    if old and guardrails.numeric_answer(text) and guardrails.numeric_answer(old.expected_answer):
        plan = plan.model_copy(update={"intent": "answer", "move": "feedback", "option": None})
    if old and text.casefold().strip(" .") == old.expected_answer.casefold().strip(" ."):
        plan = plan.model_copy(update={"intent": "answer", "move": "feedback", "option": None})
    if old and (plan.intent == "answer" or plan.move == "feedback"):
        plan = plan.model_copy(update={"move": "feedback", "next_question": None, "expected_answer": None})
    if st.retry and plan.move == "return":
        return _resume(st, policy.Move(Action.ADVANCE))
    if old and plan.intent in ("help", "frustrated", "example", "answer_request") and plan.move != "redirect":
        plan = plan.model_copy(update={"move": "hint", "option": None})
    # Avoid nested detours while a check is pending. Do not credit an
    # unrelated chapter (e.g. algebra) for a basic addition mini-check.
    if st.retry:
        gathered = replace(gathered, prerequisites={})
    elif old and re.search(r"\b(sum|total|add|adding|average|mean)\b", old.question, re.I):
        relevant = {pid: row for pid, row in gathered.prerequisites.items()
                    if re.search(r"\b(addition|adding|arithmetic|sums?|averages?|mean|whole numbers)\b",
                                 row["heading"], re.I)}
        gathered = replace(gathered, prerequisites=relevant)
    move = policy.apply(db, session, st, plan, gathered)
    if st.retry and st.asked and st.asked is not old and move.action != Action.BACKTRACK:
        st.retry, st.retry_depth = None, 0
    if start and move.action == Action.EXPLAIN and not st.asked:
        return _fixed(move, start.question)
    if old and move.action == Action.BACKTRACK:
        return _check(st, move, old)
    if old and move.judgement == "correct":
        if st.retry:
            return _resume(st, move)
        return _fixed(move, "Yes, that's right. What does that tell you about the original question?")
    if old and st.asked is old and move.action in (Action.HINT, Action.EXPLAIN):
        if move.judgement == "wrong" and old.wrong >= ncert_path.WRONG_LIMIT:
            return _check(st, move, old)
        return _fixed(move, move.lead + _retry(old))
    if move.fixed is not None:
        return _fixed(move, move.fixed) if old else move
    probe = move.action == Action.PROBE and st.asked and (plan.exercise or plan.intent != "other")
    exercise = move.action in (Action.EXPLAIN, Action.HINT) and (
        st.asked or plan.exercise or _EXERCISE.search(text))
    if not (probe or exercise):
        return move
    if st.asked and _valid(st.asked.question, st.asked.expected_answer):
        return _fixed(move, st.asked.question)

    # Without a usable graded step, let Qwen guide the actual exercise.
    # Never append a rejected planner question or expose its answer key.
    hidden = move.hidden
    if st.asked:
        hidden = (*hidden, st.asked.expected_answer)
        st.asked, st.mode = None, "teaching"
    return replace(move, action=Action.HINT if probe else move.action,
                   goal="guide", mode="guide", question=None, hidden=hidden,
                   brief="Give a concrete clue for this problem and ask about one smaller step. Leave it unsolved.",
                   fallback="Which part of the problem are you stuck on? Share your last step so we can check it.")
