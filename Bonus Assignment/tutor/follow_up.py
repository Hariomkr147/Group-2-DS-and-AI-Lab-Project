"""Recognize a learner asking for a smaller step in their current exercise."""
import re


STUCK = re.compile(
    r"(?:i (?:do not|don't|dont) (?:know|understand)|i have no idea|i(?:'m| am) (?:still )?(?:not sure|stuck|lost)|"
    r"idk|no idea|no clue|not sure|still stuck|(?:please )?(?:give me (?:a |another )?(?:simpler |easier )?hint|"
    r"(?:can you )?(?:break it down|explain (?:it|that|the hint) (?:again|more simply))))"
    r"(?:,\s*(?:please help|can you help(?: me)?))?[.!?]*", re.I,
)


def needs_smaller_step(question):
    return bool(STUCK.fullmatch(' '.join(question.replace('’', "'").split())))


def study_question(recent):
    for turn in reversed(recent):
        question = turn.get("study_question") or turn["question"]
        if not needs_smaller_step(question):
            if turn.get("paragraphs"):
                return question
            break
    first_hint = recent[-1]["paragraphs"][0]["text"]
    return "Help with the exercise from the following tutor hint. " + first_hint[:800]


def cited_step(question, row, recent):
    """Offer a reading action when a model-generated hint cannot be checked."""
    body = row["body"].casefold()
    q = question.casefold()
    if "rank" in q and "nullity" in q and "rank-nullity theorem" in body:
        choices = ["Which number in the exercise gives the column count to put on the right side of the rank–nullity equation?",
                   "Can you point to the term in the rank–nullity equation that the exercise already gives you as the rank?"]
    elif "eigenvalue" in q and "characteristic equation" in body and "diagonal" in body:
        choices = ["Before introducing λ, which entries of the given matrix are on its main diagonal?",
                   "Start in the upper-left corner of the matrix. What is the first diagonal entry you would work with?"]
    elif "echelon" in q and "row echelon form" in body and "leading entry" in body:
        choices = ["Can you pick the top nonzero row and mark just its first nonzero entry?",
                   "Starting at the left edge of that row, which entry is the first one that is not zero?"]
    elif "preamble" in q and "appendix iv" in body and "preamble" in body:
        choices = ["Which numbered item in the cited amendment row mentions the Preamble?",
                   "In the item that mentions the Preamble, can you spot where its parenthesized list begins?"]
    else:
        choices = []
    choices += ["Which sentence in the cited reading uses the first term or operation from the last hint?",
                "Can you pick out one value, entry, or phrase in the cited reading that matches the exercise?"]
    used = {part["text"].strip() for turn in recent for part in turn.get("paragraphs", [])}
    return next((cue for cue in choices if cue not in used), choices[-1])
