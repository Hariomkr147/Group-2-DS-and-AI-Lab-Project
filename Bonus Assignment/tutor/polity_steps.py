"""Choose a reading step for a specific Indian Polity question."""
from datetime import date
import re

from tutor.reading_steps import Step


PRIME_MINISTER = re.compile(r"\b(?:prime minister|pm)\b", re.I)
CURRENT_TIME = re.compile(r"\b(?:currently|current|incumbent|today|yesterday|this (?:morning|week)|right now|latest)\b", re.I)
PERSONAL_EVENT = re.compile(r"\b(?:resign(?:ed|ation)?|step(?:ped)? down|tenure|took office|was appointed|was replaced)\b", re.I)
HISTORICAL_DATE = re.compile(r"\b(?:18|19|20)\d{2}\b")
PM_IDENTITY = re.compile(r"\bwho\s+(?:is|serves as|holds the office of)\s+(?:(?:the|current|incumbent|india.s)\s+)*(?:prime minister|pm)\b", re.I)
UNNAMED_RESIGNATION = re.compile(
    r"\b(?:why|when)\s+(?:(?:did|has)\s+)?(?:he|she|they|(?:the )?(?:prime minister|pm)(?: of india)?)\s+"
    r"(?:resign\w*|step(?:ped)? down)\b", re.I,
)


def grounding_notice(question):
    if not PRIME_MINISTER.search(question):
        return None
    live_event = CURRENT_TIME.search(question) and PERSONAL_EVENT.search(question)
    prior_year = any(int(year) < date.today().year for year in HISTORICAL_DATE.findall(question))
    if live_event or (PM_IDENTITY.search(question) and not prior_year):
        return ("unsupported_current", "For the current officeholder or a recent resignation, use an up-to-date official source. "
                "For a question from the textbook, give a name or year, or ask how the office works under the Constitution.")
    if UNNAMED_RESIGNATION.search(question) and not HISTORICAL_DATE.search(question):
        return ("clarify", "Which prime minister do you mean? Share the name or approximate year so I can check what "
                "the course readings say about their tenure and whether they resigned.")
    return None


def reviewed_step_for(question):
    if (re.search(r"\badjournment\b", question, re.I) and re.search(r"\bprorogation\b", question, re.I)
            and re.search(r"\b(?:compare|difference|distinguish|differ)\b", question, re.I)
            and not CURRENT_TIME.search(question)):
        return Step("22 Parliament / Sessions of Parliament", r"Table 22\.1 Adjournment vs Prorogation",
                    "In the comparison table, which row tells you whether each action ends a sitting or a session?")
    return None


def step_for(question):
    text = question.casefold()
    if (re.search(r"\bpresident\b", text) and re.search(r"\bordinary bills?\b", text)
            and re.search(r"\b(?:return\w*|reconsider\w*|passed? again|pass(?:es|ing) again|repass\w*)\b", text)):
        return Step("17 President / Veto Power of the President", r"if the bill is passed again by the Parliament",
                    "In the suspensive veto passage, which words in the sentence that begins ‘However’ tell you "
                    "whether the President still has the same choices after Parliament passes the bill again?")
    if re.search(r"\barticles?\s+(?:32|226)\b", text) and re.search(r"\b32\b", text) and re.search(r"\b226\b", text):
        return Step("34 High Court / Jurisdiction and Powers of High Court", r"not exclusive but concurrent",
                    "If someone wants to protect an ordinary legal right, which phrases in the writ-jurisdiction "
                    "passage would you compare to decide whether Articles 32 and 226 both cover that situation?")
    if re.search(r"\barticle\s+368\b", text) and re.search(r"\b(?:majorit(?:y|ies)|vot(?:e|es|ing)|thresholds?)\b", text):
        return Step("10 Amendment of the Constitution / Procedure for Amendment",
                    r"special majority, that is, a majority of the total membership",
                    "In the special-majority paragraph, which phrases show what group of members you use as the "
                    "denominator for each of the two voting tests?")
    if re.search(r"\bfundamental duties\b", text) and re.search(r"\b(?:enforc\w+|justiciab\w+)\b", text):
        return Step("9 Fundamental Duties / Features of the Fundamental Duties", r"direct enforcement by the courts",
                    "What would you learn by comparing the line on direct enforcement by courts with the line "
                    "on enforcement through suitable legislation?")
    if re.search(r"\b(?:article\s+356|president.s rule)\b", text) and re.search(r"\b(?:national emergency|article\s+352)\b", text):
        return Step("16 Emergency Provisions / President’s Rule",
                    r"Comparing National Emergency and President.s Rule",
                    "In the first row of the comparison table, which words in each column tell you the grounds "
                    "for invoking the two emergency powers?")
    if re.search(r"\bfinance commission\b", text) and re.search(r"\b(?:tax(?:es)?|revenue)\b", text):
        return Step("45 Finance Commission / Functions", r"net proceeds of taxes to be shared between",
                    "Which verb introduces the numbered list of functions, and how would it help you decide if "
                    "the Finance Commission advises on the tax split or carries it out itself?")
    if re.search(r"\bno[- –]confidence motion\b", text) and re.search(r"\b(?:house|council of ministers)\b", text):
        return Step("22 Parliament / Devices of Parliamentary Proceedings", r"Article 75 of the Constitution says",
                    "What words follow ‘collectively responsible’ in the Article 75 sentence under No-Confidence "
                    "Motion, and how do they connect the motion to a particular House?")
    return None
