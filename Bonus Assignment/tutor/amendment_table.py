"""Find amendment entries in the textbook's page-cited Appendix IV table."""
import re
from unicodedata import normalize

from tutor.storage import transaction


APPENDIX_TITLE = "Appendix IV: Constitutional Amendments at a Glance"
APPENDIX = re.compile(r"(?:\bappendix|परिशिष्ट)\s+(?:iv|4|४|four)\b|constitutional amendments at a glance", re.I)
APPENDIX_REFERENCE = re.compile(r"(?:\bappendix|परिशिष्ट)\s+(?:[ivxlcdm]+|\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b", re.I)
SMALL = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth",
         "eleventh", "twelfth", "thirteenth", "fourteenth", "fifteenth", "sixteenth", "seventeenth",
         "eighteenth", "nineteenth")
TENS = ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
ROUND = ("twentieth", "thirtieth", "fortieth", "fiftieth", "sixtieth", "seventieth", "eightieth", "ninetieth")
ORDINALS = {word: i for i, word in enumerate(SMALL, 1)}
for i, (tens, rounded) in enumerate(zip(TENS, ROUND, strict=True), 2):
    ORDINALS[rounded] = i * 10
    ORDINALS.update({f"{tens} {word}": i * 10 + unit for unit, word in enumerate(SMALL[:9], 1)})
ORDINALS["one hundredth"] = 100
ORDINALS.update({f"one hundred and {word}": 100 + i for i, word in enumerate(SMALL, 1)})
WORD_ORDINAL = "|".join(re.escape(word).replace(r"\ ", r"[\s\-‐‑–]+") for word in sorted(ORDINALS, key=len, reverse=True))
ORDINAL = rf"(?:\d{{1,3}}(?:\s*(?:st|nd|rd|th|va|van|wan|ve|वीं|वाँ|वां|वें))?|{WORD_ORDINAL})"
JOIN = r"(?:\s*[,/&]\s*|\s+(?:and|or|vs\.?|versus|with|to|aur|और)\s+)"
AMENDMENT = r"(?:(?:constitutional?|constitution|संविधान)\s+)?(?:amendments?\b|sanshodhan\b|संशोधन)"
REFERENCE = re.compile(rf"(?<!\w)(?P<numbers>{ORDINAL}(?:{JOIN}{ORDINAL})*)\s+{AMENDMENT}"
                       rf"|\bamendments?\s+(?:(?:no\.?|number)\s+|#\s*)?(?P<after>\d{{1,3}}(?:\s*(?:st|nd|rd|th))?)(?!\w)", re.I)
ROW_START = re.compile(rf"^(?P<number>{ORDINAL})(?=\s+(?:amendment\b)|\s*$)", re.I)
FOLLOW_REFERENCE = re.compile(r"\b(?:that|this|same|its|those|the)\s+(?:amendment|entry|row|words|changes|clause)\b|\bwhat about (?:its|the)\b", re.I)
PREAMBLE_ITEM = re.compile(r"\b\d+\.\s+[^.]{0,100}\([^)]{3,100}\)[^.]{0,60}\bPreamble\b", re.I)
CURRENT_OR_REASON = re.compile(r"\b(?:currently|current|today|as of|latest|in force|meaning|why|which item|which point)\b|आज|अभी|क्यों|लागू", re.I)
PREAMBLE = re.compile(r"\bpreamble\b|प्रस्तावना", re.I)
PREAMBLE_WORD_QUESTION = re.compile(
    r"\s*(?P<question>(?:which|what)\s+words\b[^?!.]{1,200}\?)\s*"
    r"(?:(?:please\s+)?(?:give|tell|state|show)(?:\s+me)?(?:\s+the)?\s+(?:exact words|(?:final\s+)?answer)"
    r"(?:\s+only|\s*(?:,\s*|\band\s+|\bwith\s+)no\s+(?:hints?|clues?|explanations?))?[.!]?\s*)?", re.I,
)
PREAMBLE_NAVIGATION_QUESTION = re.compile(
    rf"\s*in\s+(?:appendix\s+(?:iv|4)|constitutional amendments at a glance)\s*,?\s*"
    rf"where\s+(?:should|can|do)\s+i\s+(?:look|read)\s+in\s+the\s+{ORDINAL}\s+{AMENDMENT}\s+entry\s+"
    r"to\s+find\s+what\s+changed\s+in\s+the\s+preamble\s*[?.]?\s*", re.I,
)
PREAMBLE_CHECKED_WORDS = re.compile(
    rf"\s*in appendix iv,\s*(?:which|what)\s+words\s+(?:were\s+)?added\s+to\s+the\s+preamble\s+"
    rf"(?:by|under)\s+the\s+{ORDINAL}\s+{AMENDMENT}\s*\?\s*", re.I,
)
HINDI_SCRIPT = re.compile(r"[\u0900-\u097f]")
HINGLISH = re.compile(r"\b(?:hinglish|kya|kaun|kaise|batao|mein)\b", re.I)


def ordinal_number(text):
    if match := re.match(r"\d+", text):
        return int(match[0])
    return ORDINALS[re.sub(r"[\s\-‐‑–]+", " ", text.lower())]


def references(question):
    return tuple(dict.fromkeys(ordinal_number(item.strip()) for match in REFERENCE.finditer(normalize("NFKC", question))
                               for item in re.findall(ORDINAL, match["numbers"] or match["after"], flags=re.I)))


def table_cells(body):
    for line in body.splitlines():
        if line.startswith("|") and line.endswith("|"):
            cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line[1:-1])]
            if len(cells) == 2 and cells[1] and not re.fullmatch(r"[:\- ]+", cells[1]):
                yield cells


def matching_entries(pages, numbers):
    # A row split at the page boundary can continue before the next named amendment.
    matches = {}
    carry = None
    previous = None
    for page in pages:
        if previous != (page["source"], page["ordinal"] - 1):
            carry = None
        for heading, changes in table_cells(page["body"]):
            if match := ROW_START.match(heading):
                carry = ordinal_number(match["number"])
                label = heading
            if carry in numbers:
                key = page["id"]
                target = matches.setdefault(key, {**page, "body": f"Section: {APPENDIX_TITLE}",
                                                  "table_entries": [], "lexical_hit": True})
                target["body"] += f"\n\n{label}\n{changes}"
                target["table_entries"].append(carry)
        previous = (page["source"], page["ordinal"])
    return list(matches.values())


def find_entries(version, question, topic, previous_question, as_of):
    appendix = next((row for row in version["outline"] if row["title"] == APPENDIX_TITLE), None)
    if not appendix or any(not APPENDIX.fullmatch(match[0]) for match in APPENDIX_REFERENCE.finditer(question)):
        return []
    numbers = references(question)
    if not numbers and previous_question and FOLLOW_REFERENCE.search(question):
        numbers = references(previous_question)
    if not numbers or len(numbers) > 3:
        return []
    with transaction() as db:
        pages = db.execute("""
            SELECT p.id,p.source,p.ordinal,p.locator,p.body,p.topics,s.title,s.scope,s.effective,s.expires
            FROM passages p JOIN available_sources s ON s.id=p.source
            WHERE s.version=%s AND s.scope='reading' AND %s=ANY(p.topics)
              AND (s.effective IS NULL OR s.effective<=%s) AND (s.expires IS NULL OR s.expires>=%s)
            ORDER BY p.source,p.ordinal
        """, (version["id"], appendix["id"], as_of, as_of)).fetchall()
    matches = matching_entries(pages, numbers)
    found = {n for row in matches for n in row["table_entries"]}
    if found != set(numbers):
        return []
    explicit = bool(APPENDIX.search(question) or topic == APPENDIX_TITLE or
                    (previous_question and FOLLOW_REFERENCE.search(question) and APPENDIX.search(previous_question)))
    return [{**row, "explicit_table": explicit} for row in matches[:8]]


def navigation_hint(question, evidence, language):
    """Build a clue from the cited row's structure, leaving its findings unstated."""
    if CURRENT_OR_REASON.search(question):
        return None
    rows = [row for row in evidence if row.get("table_entries")]
    if not rows:
        return None
    language = (language or "").casefold()
    hindi = "hindi" in language and "latin" not in language or HINDI_SCRIPT.search(question) or re.search(r"\bin hindi\b", question, re.I)
    hinglish = "hinglish" in language or HINGLISH.search(question)
    if language and language != "english" and not (hindi or hinglish):
        return None
    entries = {entry for row in rows for entry in row["table_entries"]}
    if len(entries) == 1 and PREAMBLE.search(question) and not re.search(r"\bcompare\b", question, re.I):
        row = next((row for row in rows if PREAMBLE_ITEM.search(row["text"])), None)
        if row:
            if hindi:
                clue = "उद्धृत प्रविष्टि में प्रस्तावना वाली मद ढूँढकर आप कोष्ठकों में दिए गए शब्दों को बाकी वाक्य से कैसे अलग करेंगे?"
            elif hinglish:
                clue = "Cited entry mein Preamble wala point dhoondhkar, brackets ke andar likhe words ko baaki sentence se kaise alag karoge?"
            else:
                clue = ("Which words can you identify by locating the Preamble item in the cited entry and reading "
                        "the list inside its parentheses?")
            return clue, [row["id"]]
    if hindi or hinglish:
        return None
    if len(entries) == 2 and re.search(r"\b(?:compare|versus|difference|differ)\b", question, re.I):
        first_pages = [next(row for row in rows if number in row["table_entries"]) for number in sorted(entries)]
        if all(re.search(r"(?m)^1\.\s", row["text"]) for row in first_pages):
            return ("Start with item 1 in each cited entry: which provision or institution does each item name, "
                    "and how does that give you a first point of comparison?"), list(dict.fromkeys(row["id"] for row in first_pages))
    if len(entries) == 1 and re.search(r"\b(?:changes|provisions|read the .*?entry)\b", question, re.I):
        numbered = [row for row in rows if re.search(r"(?m)^1\.\s.+\b2\.\s", row["text"])]
        if numbered:
            return ("How could you start your list of changes by reading just items 1 and 2 of the cited entry "
                    "and noting which provision or institution each one affects?"), [numbered[0]["id"]]
    if len(entries) == 1 and re.search(r"\bdefection\b", question, re.I):
        row = next((row for row in rows if re.search(r"\bdisqualification\b[^.!?]*\bon the ground of defection\b",
                                                     row["text"], re.I)), None)
        if row:
            return ("Starting at ‘on the ground of’ in the cited entry, which phrase tells you who is affected, "
                    "and which phrase names the consequence?"), [row["id"]]
    return None


def focused_preamble_question(question, rows):
    """Frame an exact-word request around the verified table entry and discard answer-only formatting."""
    match = PREAMBLE_WORD_QUESTION.fullmatch(question)
    if not (match and PREAMBLE.search(match["question"]) and len(references(match["question"])) == 1
            and any(PREAMBLE_ITEM.search(row["body"]) for row in rows)):
        return question
    study_question = match["question"]
    if APPENDIX.search(study_question):
        return study_question
    return "In Appendix IV, " + study_question[0].lower() + study_question[1:]


def reviewed_navigation(question, focused_question, evidence):
    if PREAMBLE_CHECKED_WORDS.fullmatch(focused_question) or PREAMBLE_NAVIGATION_QUESTION.fullmatch(question):
        return navigation_hint(focused_question, evidence, None)
    return None
