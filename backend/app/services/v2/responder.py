"""v2 responder: our fine-tuned Qwen writes the reply for the move, and code guards what is sent.

socratic.grounded sends the textbook passage, a context line and the learner's message to Qwen (NCERT_MODEL_URL),
with v2's own system prompt ([v2].grounded and [v2.goals] in prompts.toml; v1 keeps [grounded]). It already falls
back to a textbook sentence or a fixed prompt when the model is down or its draft fails a check (states the result,
says "look it up", repeats itself). v2 puts the move's brief in that context line, so Qwen knows why it is teaching
this (for example, a step back the learner did not ask for). V2_HISTORY (history_mode) can also give it the earlier
chat: the previous exchange inside that context line, or the recent turns as chat messages.

With OUTPUT_LEAK_GUARD off (the default), Qwen's reply is sent as written and guards 1 to 3 (and socratic.grounded's
own checks) are skipped; fixed text is used only when the model gives no reply. With it on, it adds these guards:
  1. An answer the move hides (the pending question's key) never appears: the draft becomes a clue.
  2. Filler openers ("I understand you're frustrated.", "Let's try a different approach.") are removed, and an
     explanation that is left with no teaching statement, only a question, is replaced by textbook sentences.
  3. After a wrong answer, praise ("on the right track", "correct") is removed.
Always:
  4. A question with an answer key ends the reply word for word, in place of Qwen's own closing question, so the
     next answer is judged against the question the learner actually saw.
  5. The code-written lead (the verdict, a step back) goes first.
  6. A move with a fallback (an "ask": a short reply to the learner, then the question) sends that fallback
     instead of a textbook sentence when the model is down or its draft is rejected.
"""
import os
import re

from ... import prompts
from ...schemas import Action, Chapter, TutorReply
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


def respond(st: State, move: Move, text: str, history=()) -> TutorReply:
    """`history`: the recent (learner|tutor, text) turns before this message, sent to the reply model when
    V2_HISTORY=chat."""
    history = chat_history(history)
    generation = None
    if move.fixed is not None:
        reply = move.fixed
        lead = lead_in(st, move, text) if move.goal == "lead_in" else ""
        if lead:
            reply, generation = f"{lead}\n\n{reply}", "hosted"
    else:
        body, generation = _written(st, move, text, history)
        reply = move.lead + body
    if move.question:
        reply = end_with(reply, move.question)
    topic = st.topic
    st.last_reply, st.last_message, st.last_topic = reply, text, topic.passage_id if topic else ""
    return TutorReply(
        reply=reply, action=move.action, label=move.label,
        concept_id=topic.concept_id if topic else None,
        level=topic.chapter.get("grade") if topic else None,
        chapter=Chapter.model_validate(topic.chapter) if topic else None,
        resource=ncert.resource(move.passage) if move.passage else None,
        generation=generation, misconception=move.misconception)


def _guided(move: Move, text: str, reply: str | None, why: str) -> tuple[str, str | None]:
    """Check exercise drafts even when the general output guard is disabled."""
    draft = without_filler(reply or "")
    if not draft:
        why = why or "empty draft"
    elif (any(shows(draft, key) for key in move.hidden)
          or guardrails.leaks_result(draft, text, force=True)
          or re.search(r"(?i)(?:^|[.!?]\s+)(?:yes|no|true|false)\b|\bthe answer is\b", draft)):
        why = "the draft disclosed a result"
    elif "?" not in draft:
        why = "the draft lacked a guiding question"
    else:
        trace.emit("generation", "Reply ready", "Qwen wrote a guided step")
        return draft, "hosted"
    trace.emit("generation", "Reply ready", f"{why}, asking for the student's working")
    return move.fallback, None


def _unsourced(move: Move, text: str, history: list[dict]) -> tuple[str, str | None]:
    """A reply with no textbook passage (policy._unsourced, or policy._open_chat for a message with nothing to
    study). Guarded like a lead-in: no result of the learner's problem, no filler opener and at least one
    statement; otherwise the move's fixed fallback is sent."""
    trace.emit("generation", f"Writing the reply ({socratic.GROUNDED_MODEL})",
               "a reply to your message, with no topic open" if move.goal == "open_chat"
               else "an explanation without a textbook passage: no section matched")
    reply, why = socratic.converse(text, f"Topic: none open\nTutor plan: {move.brief}",
                                   move.evidence or _GOALS["unsourced_passage"],
                                   _SYSTEM.format(goal=_GOALS[move.goal]), history)
    if move.goal == "guide":
        return _guided(move, text, reply, why)
    if reply and reply.strip() and not guardrails.leak_guard_enabled():     # OUTPUT_LEAK_GUARD off: sent as written
        trace.emit("generation", "Reply ready", "written by our fine-tuned Qwen, without a textbook passage")
        return reply.strip(), "hosted"
    kept = without_filler(reply or "")
    if kept and guardrails.leaks_result(kept, text):
        kept, why = "", "the draft stated the result"
    elif kept and not re.search(r"[.!](?:\s|$)", kept.split("?", 1)[0]):
        kept, why = "", "the draft only asked a question"
    elif reply and not kept:
        why = "the draft had nothing to keep"
    if not kept:
        trace.emit("generation", "Reply ready", f"{why}, so a fixed reply was sent")
        return move.fallback, None
    trace.emit("generation", "Reply ready", "written by our fine-tuned Qwen, without a textbook passage")
    return kept, "hosted"


def _written(st: State, move: Move, text: str, history: list[dict]) -> tuple[str, str | None]:
    if move.passage is None:
        return _unsourced(move, text, history)
    title = st.topic.title if st.topic else ncert.topic_title(move.passage["heading"])
    context = f"Topic: {title}\nTutor plan: {move.brief}"
    if st.topic and st.topic.compare_with:
        context += "\nThis is a comparison: the passage has one part per side. Say how the two differ."
    if st.asked and not move.question:
        context += f"\nQuestion on screen: {st.asked.question}"
    previous = previous_turn(st)
    if previous:
        context += f"\n{previous}"
        trace.emit("learner_model", "Conversation memory", "the previous exchange on this topic is sent")
    elif history:
        trace.emit("learner_model", "Conversation memory", f"the last {len(history)} turns are sent as chat messages")
    trace.emit("generation", f"Writing the reply ({socratic.GROUNDED_MODEL})",
               f"{_MODE_WORDS.get(move.mode, move.mode)}, grounded in “{title}”")
    # The part of the topic to read: what the learner said, and the question they are working on, if any.
    focus_query = "\n".join(part for part in (st.asked.question if st.asked else "", text) if part)
    goal = move.goal or move.mode
    if move.action in (Action.BACKTRACK, Action.ADVANCE):
        goal = "review_topic"
    reply, generation, why = socratic.grounded(text, context, move.passage, mode=move.mode,
                                               previous_reply=st.last_reply, focus_query=focus_query,
                                               system=_SYSTEM.format(goal=_GOALS[goal]),
                                               history=history or None)
    if move.goal == "guide":
        return _guided(move, text, reply if generation == "hosted" else None, why)
    # OUTPUT_LEAK_GUARD off (the default): Qwen's reply is sent as written, with no filler, answer or praise edits.
    guard = guardrails.leak_guard_enabled()
    if guard and generation == "hosted":
        kept = without_filler(reply)
        if move.mode == "explain" and not move.goal and not teaches(kept):
            reply, generation = _from_passage(move.passage), "extractive"
            why = "the draft only asked a question, so sentences from the textbook passage were used"
        else:
            reply = kept or reply
    if guard and any(shows(reply, key) for key in move.hidden):
        reply, generation, why = _clue(title), "extractive", "the draft showed the answer, so a fixed clue was used"
    if guard and move.judgement == "wrong":
        kept = without_praise(reply)
        if kept != reply:
            trace.emit("output_check", "Output guardrail", "praise for a wrong answer was removed")
        reply = kept or _clue(title)
    if move.fallback is not None and generation != "hosted":
        reply, why = move.fallback, f"{why or 'the model did not write the reply'}, so a fixed lead-in was used"
    trace.emit("generation", "Reply ready", why or ("written by our fine-tuned Qwen from the textbook passage"
                                                    if generation == "hosted" else "taken from the textbook passage"))
    return reply, generation


HISTORY_MODES = ("off", "previous", "chat")


def history_mode() -> str:
    """V2_HISTORY: what the reply model sees of the earlier chat (the planner reads the recent chat either way).
      off       nothing (the default)
      previous  the last exchange on the same topic, as "Previous turn:" lines inside topic_question
      chat      the recent turns (policy.gather's, up to 100) as real user/assistant messages before this one
    Off by default, for an ablation. An unknown value counts as off."""
    mode = os.getenv("V2_HISTORY", "off").strip().lower()
    return mode if mode in HISTORY_MODES else "off"


def chat_history(turns) -> list[dict]:
    """(learner|tutor, text) turns, oldest first, as chat messages for the reply model, or [] unless V2_HISTORY=chat.
    The tutor's turns are the replies as shown, verdicts and planned questions included."""
    if history_mode() != "chat":
        return []
    return [{"role": "user" if role == "learner" else "assistant", "content": text.strip()}
            for role, text in turns if text and text.strip()]


def previous_turn(st: State) -> str:
    """The last exchange as "Previous turn:" lines, or "" unless V2_HISTORY=previous, there is one, and it was on
    this topic (a new topic or a step back is not a continuation, as in v1)."""
    if not (history_mode() == "previous" and st.last_reply and st.topic and st.last_topic == st.topic.passage_id):
        return ""
    student, tutor = (" ".join(s.split()) for s in (st.last_message, st.last_reply))
    return f"Previous turn:\nStudent: {student}\nTutor: {tutor}"


LEAD_SENTENCES = 2


def lead_in(st: State, move: Move, text: str) -> str:
    """One or two sentences answering the learner's message ("Thank you, that's kind of you!") before fixed text,
    or "" to send the fixed text alone. Kept: statements only (the fixed text asks the question), no filler
    opener, no answer to the pending question and no result of a problem in the message."""
    title = st.topic.title if st.topic else "none open yet"
    trace.emit("generation", f"Writing the reply ({socratic.GROUNDED_MODEL})", "a short reply to your message")
    reply, why = socratic.converse(text, f"Topic: {title}\nTutor plan: {move.brief}", move.evidence,
                                   _SYSTEM.format(goal=_GOALS["lead_in"]))
    kept = [s for s in _SENTENCE.split(without_filler(reply or "")) if s.strip() and "?" not in s]
    lead = " ".join(kept[:LEAD_SENTENCES]).strip()
    if lead and guardrails.leak_guard_enabled() and (any(shows(lead, key) for key in move.hidden)
                                                     or guardrails.leaks_result(lead, text)):
        lead, why = "", "the draft showed an answer"
    elif reply and not lead:
        why = "the draft had no statement to keep"
    trace.emit("generation", "Reply ready", "written by our fine-tuned Qwen" if lead
               else f"{why}, so the fixed text was sent alone")
    return lead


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
