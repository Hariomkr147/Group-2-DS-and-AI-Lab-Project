"""Locate the reading that supports a concrete first step."""
from dataclasses import dataclass
import re
from unicodedata import normalize

from tutor.retrieval import EXERCISE_REFERENCE, fallback_keywords, lexical_words
from tutor.storage import transaction


@dataclass(frozen=True)
class Step:
    section: str
    anchor: str
    question: str


NAVIGATION_COMMON = frozenset(
    "algebra answer apply between book calculate chapter compare compute condition conflict conflicts concept consider "
    "definition determine difference different example exercise explain find first four given help hint india indian let "
    "linear math mathematics matrix matrices means method notation number one polity problem question reading rule same "
    "section show solve solution step student subject system table text theorem three topic two use vector vectors write".split()
)
GENERIC_SECTION = re.compile(r"(?:exercises?|examples?|introduction|notes?|questions?|summary)[ :.\d]*", re.I)
COMPARISON = re.compile(r"\b(?:compare|contrast|difference between|differ from|versus)\b", re.I)
CALCULATION = re.compile(r"\b(?:calculate|compute|determine|solve|evaluate|find the value)\b", re.I)
PROOF = re.compile(r"\b(?:prove|disprove|counterexample|show (?:that|why)|justify)\b", re.I)
ORDER = re.compile(r"\b(?:input order|order of (?:the )?(?:inputs?|steps?|vectors?))\b", re.I)


def navigation_words(text):
    return tuple(word.casefold() for word in lexical_words(normalize("NFKC", text)))


def meaningful(text):
    return {word for word in navigation_words(fallback_keywords(text))
            if len(word) >= 3 and word not in NAVIGATION_COMMON and not word.isnumeric()}


def navigation_prompt(question, label):
    """Give an action for reading the source without asserting its conclusion."""
    if re.search(r"[\u0900-\u097f]", question):
        return f"संदर्भ में ‘{label}’ ढूँढिए। वहाँ दी गई कौन-सी शर्त प्रश्न पर लागू होगी?"
    if re.search(r"\b(?:kya|kaise|batao|hinglish|mein)\b", question, re.I):
        return f"Cited reading mein ‘{label}’ dekho. Kaunsi condition is question par pehle apply karoge?"
    if COMPARISON.search(question):
        return f"In the cited reading on “{label}”, which condition or feature would you compare first?"
    if ORDER.search(question):
        return f"Using the cited method on “{label}”, which input would the method start with under each ordering?"
    if CALCULATION.search(question):
        return f"In the cited reading on “{label}”, which quantity in the method can you replace with a given value from the exercise?"
    if PROOF.search(question):
        return f"In the cited reading on “{label}”, which assumption would you test first against the problem?"
    return f"In the cited reading on “{label}”, which sentence gives a condition you can apply to your question?"


def navigate(question, selected, candidates):
    """Use a matching section, or a literal anchor in a passage selected by the scope check."""
    terms = meaningful(question)
    question_words = navigation_words(question)
    phrases = [question_words[i:i + width] for width in (5, 4, 3, 2)
               for i in range(len(question_words) - width + 1)]
    phrases = [phrase for phrase in phrases if phrase[0] in terms and phrase[-1] in terms
               and len(terms.intersection(phrase)) >= 2]
    reference = EXERCISE_REFERENCE.search(question)
    selected_ids = {row["id"] for row in selected}
    pool = list({row["id"]: row for row in [*selected, *candidates]}.values())
    ranked = []
    for row in pool:
        if row["scope"] != "reading" or (row["id"] not in selected_ids and not row.get("lexical_hit")):
            continue
        heading = row["body"].partition("\n")[0].removeprefix("Section: ").strip() if row["body"].startswith("Section: ") else ""
        if reference and re.search(rf"(?<!\w){re.escape(reference[1])}\s+{re.escape(reference[2])}(?![\w.])",
                                   row["body"], re.I):
            label = f"{reference[1]} {reference[2]}"
            return row, f"In the cited reading, what is the first given condition in {label} that you would use?"
        heading_terms = meaningful(heading)
        overlap = terms & heading_terms
        if (heading and len(heading) <= 120 and not GENERIC_SECTION.fullmatch(heading)
                and (len(overlap) >= 2 or (len(heading_terms) == 1 and overlap and len(next(iter(overlap))) >= 7))):
            first_term = min(i for i, word in enumerate(question_words) if word in overlap)
            ranked.append(((len(overlap), -first_term), row, heading))
            continue
        minimum_terms = 2 if row["id"] in selected_ids else 3
        if phrases:
            body = " " + " ".join(navigation_words(row["body"])) + " "
            if label := next((" ".join(phrase) for phrase in phrases
                              if len(terms.intersection(phrase)) >= minimum_terms
                              and " " + " ".join(phrase) + " " in body), None):
                ranked.append(((1, 0), row, label))
    if ranked:
        _, row, label = max(ranked, key=lambda entry: entry[0])
        return row, navigation_prompt(question, label)
    return None


def find_reading(version, step, day):
    with transaction() as db:
        candidates = db.execute("""
            SELECT p.id,p.body,p.locator,p.topics,s.title,s.scope,s.effective,s.expires
            FROM passages p JOIN available_sources s ON s.id=p.source
            WHERE s.version=%s AND s.scope='reading' AND p.body LIKE %s
              AND (s.effective IS NULL OR s.effective<=%s) AND (s.expires IS NULL OR s.expires>=%s)
            ORDER BY p.ordinal,p.id
        """, (version, f"Section: {step.section}\n%", day, day)).fetchall()
    return next(({**row, "lexical_hit": True} for row in candidates if re.search(step.anchor, row["body"], re.I)), None)
