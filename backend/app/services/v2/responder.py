"""v2 responder: our fine-tuned Qwen writes the reply for the move, and code guards what is sent.

socratic.grounded sends the textbook passage, a context line and the learner's message to Qwen (NCERT_MODEL_URL),
with v2's own system prompt ([v2].grounded and [v2.goals] in prompts.toml; v1 keeps [grounded]). It already falls
back to a textbook sentence or a fixed prompt when the model is down or its draft fails a check (states the result,
says "look it up", repeats itself). v2 puts the move's brief in that context line, so Qwen knows why it is teaching
this (for example, a step back the learner did not ask for), and adds these guards:
  1. An answer the move hides (the pending question's key) never appears: the draft becomes a clue.
  2. Filler openers ("I understand you're frustrated.", "Let's try a different approach.") are removed, and an
     explanation that is left with no teaching statement, only a question, is replaced by textbook sentences.
  3. After a wrong answer, praise ("on the right track", "correct") is removed.
  4. A question with an answer key ends the reply word for word, in place of Qwen's own closing question, so the
     next answer is judged against the question the learner actually saw.
  5. The code-written lead (the verdict, a step back) goes first.
"""
import re

from ... import prompts
from ...schemas import Chapter, TutorReply
from .. import guardrails, ncert, socratic, trace
from .policy import Move
from .state import State

_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_PRAISE = re.compile(r"\b(correct|right track|well done|great job|good job|exactly|nicely done|you(?:'ve| have) got it"
                     r"|that's right|that is right|perfect|excellent)\b", re.I)
_NEGATED = re.compile(r"\bnot\b|n't\b", re.I)
_FILLER = re.compile(r"^(?:i understand\b|i see\b|i know (?:this|it)\b|i'm sorry|sorry\b|no problem\b|"
                     r"that's (?:ok|okay|alright)\b|let's try (?:a )?(?:different|another) (?:approach|way)\b|"
                     r"don't worry\b|it's (?:ok|okay) to\b)", re.I)
_SYSTEM = prompts.get("v2", "grounded")
_GOALS = prompts.PROMPTS["v2"]["goals"]
_MODE_WORDS = {"explain": "an explanation", "hint": "a hint", "guide": "the next step", "review": "feedback"}


def respond(st: State, move: Move, text: str) -> TutorReply:
    generation = None
    if move.fixed is not None:
        reply = move.fixed
    else:
        body, generation = _written(st, move, text)
        reply = move.lead + body
    if move.question:
        reply = end_with(reply, move.question)
    st.last_reply = reply
    topic = st.topic
    return TutorReply(
        reply=reply, action=move.action, label=move.label,
        concept_id=topic.concept_id if topic else None,
        level=topic.chapter.get("grade") if topic else None,
        chapter=Chapter.model_validate(topic.chapter) if topic else None,
        resource=ncert.resource(move.passage) if move.passage else None,
        generation=generation, misconception=move.misconception)


def _written(st: State, move: Move, text: str) -> tuple[str, str]:
    title = st.topic.title if st.topic else ncert.topic_title(move.passage["heading"])
    context = f"Topic: {title}\nTutor plan: {move.brief}"
    if st.asked and not move.question:
        context += f"\nQuestion on screen: {st.asked.question}"
    trace.emit("generation", f"Writing the reply ({socratic.GROUNDED_MODEL})",
               f"{_MODE_WORDS.get(move.mode, move.mode)}, grounded in “{title}”")
    reply, generation, why = socratic.grounded(text, context, move.passage, mode=move.mode,
                                               previous_reply=st.last_reply,
                                               system=_SYSTEM.format(goal=_GOALS[move.mode]))
    if generation == "hosted":
        kept = without_filler(reply)
        if move.mode == "explain" and not teaches(kept):
            reply, generation = _from_passage(move.passage), "extractive"
            why = "the draft only asked a question, so sentences from the textbook passage were used"
        else:
            reply = kept or reply
    if any(shows(reply, key) for key in move.hidden):
        reply, generation, why = _clue(title), "extractive", "the draft showed the answer, so a fixed clue was used"
    if move.judgement == "wrong":
        kept = without_praise(reply)
        if kept != reply:
            trace.emit("output_check", "Output guardrail", "praise for a wrong answer was removed")
        reply = kept or _clue(title)
    trace.emit("generation", "Reply ready", why or ("written by our fine-tuned Qwen from the textbook passage"
                                                    if generation == "hosted" else "taken from the textbook passage"))
    return reply, generation


def shows(reply: str, answer: str) -> bool:
    """The answer appears in the reply as a whole word or number, in any letter case."""
    return guardrails.leaks_answer(reply.lower(), answer.lower())


def without_praise(reply: str) -> str:
    """The reply without sentences praising an answer ("You're on the right track!"). Negated ones stay."""
    return " ".join(s for s in _SENTENCE.split(reply.strip())
                    if not (_PRAISE.search(s) and not _NEGATED.search(s))).strip()


def without_filler(reply: str) -> str:
    """The reply without opening filler sentences ("I understand you're frustrated.")."""
    sentences = _SENTENCE.split(reply.strip())
    while sentences and _FILLER.match(sentences[0].strip()):
        sentences.pop(0)
    return " ".join(sentences).strip()


def teaches(reply: str) -> bool:
    """At least one statement of four or more words: not only questions."""
    return any(not s.rstrip().endswith("?") and len(s.split()) >= 4 for s in _SENTENCE.split(reply.strip()))


def _from_passage(passage: dict) -> str:
    """Two plain sentences from the textbook passage, for when the model would not explain."""
    text = ncert.passage_text(passage)
    sentences = [s for line in text.splitlines() if not line.lstrip().startswith(("#", "|"))
                 for s in _SENTENCE.split(line.strip()) if 20 <= len(s) <= 300 and s.endswith(".")]
    return " ".join(sentences[:2]) or f"Let's look at {ncert.topic_title(passage['heading'])} step by step."


def end_with(reply: str, question: str) -> str:
    """The reply with its closing question(s) replaced by `question`."""
    sentences = _SENTENCE.split(reply.strip())
    while sentences and sentences[-1].rstrip().endswith("?"):
        sentences.pop()
    body = " ".join(sentences).strip()
    return f"{body}\n\n{question}" if body else question


def _clue(title: str) -> str:
    return f"Look again at the key idea of “{title}”. Which part of it does the question use?"
