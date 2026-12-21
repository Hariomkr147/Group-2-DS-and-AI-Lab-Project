"""Private exercise keys and deterministic checks for common school maths problems."""
import re
from fractions import Fraction

from .. import guardrails, misconception, step_finder

_NUMBER = r"[+-]?\d+(?:\.\d+)?(?:\s*/\s*\d+)?%?"
_MEAN = re.compile(r"\b(?:arithmetic\s+)?(?:mean|average)\s+of\s+(.+)", re.I)
_ARITHMETIC = re.compile(r"(?:[\d\s.()+*/^-]|[×÷−]){3,120}")
_WORDS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
          "fifteen sixteen seventeen eighteen nineteen twenty").split()


def mean_values(problem: str) -> list[Fraction]:
    match = _MEAN.search(problem)
    if not match:
        return []
    values = re.sub(r"\band\b", " ", match[1], flags=re.I).rstrip("?. ")
    number = r"-?\d{1,8}(?:\.\d{1,8})?"
    if re.fullmatch(number + r"(?:[ ,]+" + number + r"){1,49}", values):
        return [Fraction(n) for n in re.findall(number, values)]
    return []


def known_answer(problem: str) -> str | None:
    """Only store a final key if code can compute it without guessing."""
    values = mean_values(problem)
    if values:
        return str(Fraction(sum(values), len(values)))
    expression = re.sub(r"^(?:what is|calculate|evaluate|compute|find)\s+", "", problem.strip(), flags=re.I)
    expression = expression.rstrip("?. ")
    expression = re.sub(r"\b(?:times|multiplied by)\b", "*", expression, flags=re.I)
    expression = re.sub(r"\bdivided by\b", "/", expression, flags=re.I)
    expression = re.sub(r"\bplus\b", "+", expression, flags=re.I)
    expression = re.sub(r"\bminus\b", "-", expression, flags=re.I)
    expression = expression.translate(str.maketrans("×÷−", "*/-")).replace("^", "**")
    if _ARITHMETIC.fullmatch(expression) and re.search(r"[+*/-]", expression):
        value = step_finder.arithmetic_value(expression)
        if value is not None:
            return str(value)
    return None


def candidate(text: str) -> str:
    """Accept standalone answers and clear numeric conclusions, not questions or guesses embedded in prose."""
    text = text.strip().rstrip(".").strip()
    if "?" in text:
        return text
    if guardrails.numeric_answer(text):
        return text
    match = re.fullmatch(
        r"(?:i (?:think|got|get|found)\s+(?:it is\s+)?|(?:the\s+)?(?:final\s+)?"
        r"(?:answer|result|mean|average|total|sum|value|solution)\s*(?:is|=|:)\s*)"
        r"(" + _NUMBER + "|" + "|".join(_WORDS) + r")", text, re.I)
    if match:
        return match[1]
    # A worked solution may end with an explicit conclusion in a new sentence.
    # Only accept the terminal labelled result, never a number from intermediate
    # working, a question, or a conditional/alternative answer.
    conclusion = re.search(
        r"(?:[.!]\s+|\n\s*)(?:therefore[, ]+|so[, ]+)?(?:the\s+)?(?:final\s+)?"
        r"(?:answer|result|mean|average|value|solution)\s*(?:is|=|:)\s*"
        r"(" + _NUMBER + "|" + "|".join(_WORDS) + r")$", text, re.I)
    if conclusion and not re.search(r"\b(?:if|assuming|suppose|maybe|either|or)\b", text[:conclusion.start()], re.I):
        return conclusion[1]
    if "=" in text and len(text) < 160:
        lhs, rhs = text.rsplit("=", 1)
        if _ARITHMETIC.fullmatch(lhs.strip()) and guardrails.numeric_answer(rhs.strip()):
            if step_finder.arithmetic_value(lhs.strip()) == misconception.to_value(rhs.strip()):
                return rhs.strip()
    return text


def matches(text: str, key: str | None) -> bool:
    if not key or "?" in text:
        return False
    value = candidate(text)
    if guardrails.numeric_answer(value) and guardrails.numeric_answer(key):
        return misconception.to_value(value) == misconception.to_value(key)
    if guardrails.numeric_answer(key) and value.casefold() in _WORDS:
        return Fraction(_WORDS.index(value.casefold())) == misconception.to_value(key)
    return normalize(value) == normalize(key)


def normalize(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def guided_question(reply: str) -> str | None:
    """Extract the single specific question actually shown, not a generic fallback."""
    if reply.count("?") != 1:
        return None
    question = re.split(r"(?<=[.!?])\s+|\n+", reply.split("?", 1)[0] + "?")[-1].strip()
    if len(question.split()) < 3 or re.search(
            r"\b(?:which part (?:of the problem )?are you stuck|share (?:your|the) (?:last )?step|"
            r"walk me through|how (?:did|do) you (?:get|got)|what (?:have you|did you|do you) (?:try|tried)|"
            r"what (?:conclusion|final result) do you (?:reach|get)|what do you think)\b", question, re.I):
        return None
    return question


def same_question(a: str, b: str) -> bool:
    left, right = normalize(a), normalize(b)
    if not left or not right:
        return False
    # Similar wording with different numbers is often a valid new exercise.
    if re.findall(r"\d+", left) != re.findall(r"\d+", right):
        return False
    if re.findall(r"[+*/=^-]", a) != re.findall(r"[+*/=^-]", b):
        return False
    if left == right:
        return True
    stop = {"what", "which", "how", "is", "are", "does", "do", "can", "you", "the",
            "a", "an", "in", "of", "have", "has", "there", "please", "many"}
    # Ignore superficial rephrasing but preserve subject words (ethane vs methane).
    return set(left.split()) - stop == set(right.split()) - stop


def reveals(reply: str, key: str | None) -> bool:
    if not key:
        return False
    if guardrails.leaks_answer(reply.casefold(), key.casefold()):
        return True
    if guardrails.numeric_answer(key):
        value = misconception.to_value(key)
        if value is not None:
            if any(n == value for n in guardrails._values(reply)):
                return True
            if value.denominator == 1 and 0 <= value < len(_WORDS):
                return bool(re.search(r"\b" + _WORDS[int(value)] + r"\b", reply, re.I))
    return False
