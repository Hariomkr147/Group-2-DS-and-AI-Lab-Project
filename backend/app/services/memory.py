"""Conversation memory for the NCERT reply writer (the fine-tuned Qwen).

Short-term memory: the last few turns of this session, word for word (trimmed).
Long-term memory, two parts:
  facts: a summary written by code from stored progress (skill level, answers on this chapter, topics covered,
         the backtracking path, help requests in a row). No model call.
  notes: items the model pulls from the chat (a misconception, an example used, an idea explained, an open
         question). The model only proposes; code keeps an item only if it passes every check:
           - the quote is copied exactly from a turn of the chat, from the right speaker;
           - every number in the note appears in that quote;
           - a misconception quotes a learner turn the answer judge marked wrong;
           - the note does not state a likely result of the current exercise.
         Items are added, never rewritten, so one mistake does not carry into the next summary. A misconception
         is set inactive once the learner answers on that topic correctly. Rejected items are kept with the
         reason, for evaluation (eval/memory/).

TUTOR_MEMORY picks the setting, for the with/without comparison:
  off   - only the single previous exchange (the behaviour before memory)
  facts - recent turns + facts
  full  - recent turns + facts + checked notes (default; "on" means the same)

Where it lives: the notes are in the memory_items table, kept per learner and course, so a new session starts
with the notes of earlier ones (open questions excepted). The facts are read each turn from the answers and the
learner state, which also outlive the session; only the list of topics covered is per session.
"""
import json
import logging
import os
import re

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .. import prompts
from ..db import AnswerRow, AnswerTurnRow, MemoryItemRow, SessionRow, TurnRow
from . import guardrails, learner_model, llm, ncert

log = logging.getLogger(__name__)

# The reply writer gets these whole, never cut: its model takes far more than they add up to. The one size guard is
# on the whole model input, in socratic._hosted.
SHORT_TERM_TURNS = 6        # learner and tutor turns together: the last three exchanges
VISITED_LIMIT = 8           # topics remembered per session

CAPTURE_EVERY = 3           # learner turns between captures (and once more when the topic changes)
CAPTURE_TURNS = 6           # turns the model reads per capture: the last three exchanges
NOTES_SHOWN = 6             # newest active notes sent to the reply writer
QUOTE_MIN, QUOTE_MAX, NOTE_MAX = 8, 200, 160
KINDS = {"misconception": "learner", "open_question": "learner", "example_used": "tutor", "explained": "tutor"}
_KIND_WORDS = {"misconception": "Misconception", "open_question": "Asked, not yet answered",
               "example_used": "Example already used", "explained": "Already explained"}
_NUMBER = re.compile(r"\d+(?:[.,/]\d+)*")
_OFF_PROVIDERS = ("", "templates", "none")

CAPTURE_SYSTEM = prompts.get("memory", "capture")   # app/prompts.toml


def mode() -> str:
    value = os.environ.get("TUTOR_MEMORY", "full").strip().lower()
    if value in ("off", "0", "false", "no"):
        return "off"
    return "facts" if value == "facts" else "full"


def enabled() -> bool:
    return mode() != "off"


def _one_line(text: str) -> str:
    """The turn on one line (pack() reads the chat block line by line), with nothing cut."""
    return " ".join(text.split())


def _plain(text: str) -> str:
    """For quote matching: case, curly quotes, dashes and spacing do not count."""
    text = text.casefold().translate(str.maketrans("‘’“”–—", "''\"\"--"))
    return " ".join(text.split()).strip(" .,!?;:\"'")


# ---- short-term memory ----

def short_term(db: Session, session_id: str) -> tuple[str, int]:
    """The last SHORT_TERM_TURNS turns of this session, whole, as "Student: ..." / "Tutor: ..." lines, oldest first,
    and how many. The current message is not saved yet, so it is never among them."""
    rows = db.execute(select(TurnRow.role, TurnRow.text).where(TurnRow.session_id == session_id)
                      .order_by(TurnRow.id.desc()).limit(SHORT_TERM_TURNS)).all()
    lines = [f"{'Student' if role == 'learner' else 'Tutor'}: {_one_line(text)}" for role, text in reversed(rows)]
    return "\n".join(lines), len(lines)


# ---- long-term memory: facts written by code ----

def visited(topics: list[str], heading: str) -> list[str]:
    """The session's topic headings in the order first opened, with `heading` added."""
    topics = [t for t in topics or [] if t != heading]
    return (topics + [heading])[-VISITED_LIMIT:]


def long_term(db: Session, session: SessionRow, state: dict, concept: str, grade: int, subject: str,
              heading: str, stack: list | None = None) -> str:
    """A few plain sentences on the learner's progress, most useful first. Empty when there is nothing to say yet. `stack` is the detour stack after this turn's move (tutor v2 changes it
    before the session column is written); None reads session.stack."""
    facts = []
    stack = session.stack if stack is None else stack
    wrong = learner_model.wrong_in_a_row(db, session.id, concept, state.get("answer_mark", 0))
    if wrong:
        facts.append(f"Their last {wrong} answer{'s' if wrong > 1 else ''} on this topic {'were' if wrong > 1 else 'was'} not right.")
    if state.get("stuck"):
        facts.append(f"Help requests in a row on this topic: {state['stuck']}.")
    if stack:
        facts.append(f"We stepped back here from “{ncert.topic_title(stack[-1]['heading'])}” "
                     "to cover this first.")
    mine = [ok for c, ok in learner_model.history(db, session.learner_id, session.course_id) if c == concept]
    if mine:
        facts.append(f"On this chapter so far: {sum(mine)} of {len(mine)} answers right.")
    skill = learner_model.skill_level(db, session.learner_id, session.course_id, grade, subject)
    if skill["level"] is not None:
        facts.append(f"Skill in Class {grade} {subject}: {skill['level']}/10 from {skill['answers']} graded answers.")
    earlier = [ncert.topic_title(t) for t in state.get("visited", []) if t != heading]
    if earlier:
        facts.append("Topics covered earlier this session: " + ", ".join(f"“{t}”" for t in earlier[-4:]) + ".")
    return " ".join(facts)


# ---- what the reply writer sees ----

def recall(db: Session, session: SessionRow, state: dict, concept: str, grade: int, subject: str, heading: str,
           topic_heading: str, *, recent: bool, stack: list | None = None) -> dict:
    """The memory for one reply: the facts summary, the checked notes (TUTOR_MEMORY=full) and, when `recent`, the
    last turns. Empty strings when memory is off. Pass the result to pack()."""
    if not enabled():
        return {"summary": "", "notes": "", "recent": ""}
    return {"summary": long_term(db, session, state, concept, grade, subject, heading, stack=stack),
            "notes": notes(db, session.learner_id, session.course_id, session.id, topic_heading)[0]
            if mode() == "full" else "",
            "recent": short_term(db, session.id)[0] if recent else ""}


def pack(head: str, summary: str = "", notes: str = "", recent: str = "") -> tuple[str, int, int, bool]:
    """`head` (topic, plan, exercise) followed by the whole memory, and what it holds: recent turns, notes, whether
    a summary. The recent chat goes last, next to the student's message. Nothing is cut."""
    parts = [head]
    if summary:
        parts.append(f"Learner so far: {summary}")
    if notes:
        parts.append(f"Notes from earlier chat (checked against it):\n{notes}")
    if recent:
        parts.append(f"Recent chat, oldest first:\n{recent}")
    return "\n".join(parts), len(recent.splitlines()), len(notes.splitlines()), bool(summary)


def describe(turns: int, notes_kept: int, summary: bool) -> str:
    """The trace line for what the reply writer remembers."""
    return ", ".join(part for part in (
        f"last {turns} turns" if turns else "",
        "a summary of your progress" if summary else "",
        f"{notes_kept} checked note{'s' if notes_kept > 1 else ''} from earlier" if notes_kept else "") if part
    ) or "nothing to remember yet"


# ---- long-term memory: notes the model proposes and code checks ----

def capture_job(db: Session, session: SessionRow, heading: str, problem: str, topic_changed: bool) -> dict | None:
    """A background capture to queue after this reply (see tutor.judge_and_record), or None when it is not due:
    every CAPTURE_EVERY learner turns, and when the topic changes (then over the chat before this message)."""
    if mode() != "full":
        return None
    earlier = db.scalar(select(func.count(TurnRow.id))
                        .where(TurnRow.session_id == session.id, TurnRow.role == "learner")) or 0
    if topic_changed and earlier:
        due = True
    elif not topic_changed:
        due = (earlier + 1) % CAPTURE_EVERY == 0                 # + 1: this message, saved with the reply
    else:
        due = False
    if not due:
        return None
    return {"kind": "memory", "session_id": session.id, "learner_id": session.learner_id,
            "course_id": session.course_id, "heading": heading, "problem": problem, "skip_latest": topic_changed}


def link_answer(db: Session, answer_id: int, session_id: str, student: str) -> None:
    """Link a judged answer to the learner turn it came from (the newest turn with that text)."""
    turn_id = db.scalar(select(TurnRow.id).where(TurnRow.session_id == session_id, TurnRow.role == "learner",
                                                 TurnRow.text == student).order_by(TurnRow.id.desc()).limit(1))
    if turn_id is not None and db.get(AnswerTurnRow, answer_id) is None:
        db.add(AnswerTurnRow(answer_id=answer_id, turn_id=turn_id))


def resolve(db: Session, learner_id: str, course_id: str, heading: str | None) -> None:
    """A right answer on a topic: its misconceptions are no longer current."""
    if heading:
        db.execute(update(MemoryItemRow).where(
            MemoryItemRow.learner_id == learner_id, MemoryItemRow.course_id == course_id,
            MemoryItemRow.kind == "misconception", MemoryItemRow.heading == heading, MemoryItemRow.active)
            .values(active=False))


def _propose(heading: str, turns: list[tuple[int, str, str]]) -> list | None:
    provider = os.environ.get("MESSAGE_CLASSIFIER_PROVIDER", "qwen_finetuned").strip().lower()
    if provider in _OFF_PROVIDERS:
        return None
    chat = {"topic": ncert.topic_title(heading or ""),
            "turns": [{"turn": n, "speaker": "student" if role == "learner" else "tutor", "text": text[:700]}
                      for n, (_, role, text) in enumerate(turns, 1)]}
    try:
        reply = llm.get_provider(provider).generate(json.dumps(chat, ensure_ascii=False), CAPTURE_SYSTEM, 400)
    except Exception as e:
        log.warning("Memory capture unavailable (%s): %s", provider, type(e).__name__)
        return None
    start, end = reply.find("["), reply.rfind("]")
    try:
        items = json.loads(reply[start:end + 1]) if 0 <= start < end else None
    except ValueError:
        items = None
    if not isinstance(items, list):
        log.warning("Memory capture reply was not a JSON list")
        return None
    return items[:4]


def _check(db: Session, item, turns: list[tuple[int, str, str]], problem: str) -> tuple[dict, str | None]:
    """The item as stored, and why it is rejected (None when it passes every check)."""
    if not isinstance(item, dict):
        return {"kind": "?", "quote": "", "note": str(item)[:NOTE_MAX], "turn_id": None}, "not an item"
    kind = str(item.get("kind", "")).strip().lower()
    quote = " ".join(str(item.get("quote", "")).split())
    note = " ".join(str(item.get("note", "")).split())
    try:
        position = int(item.get("turn"))
    except (TypeError, ValueError):
        position = 0
    source = turns[position - 1] if 1 <= position <= len(turns) else None
    row = {"kind": kind[:20] or "?", "quote": quote[:QUOTE_MAX], "note": note[:NOTE_MAX],
           "turn_id": source[0] if source else None}
    if kind not in KINDS:
        return row, "unknown kind"
    if not (QUOTE_MIN <= len(quote) <= QUOTE_MAX) or not (1 <= len(note) <= NOTE_MAX):
        return row, "quote or note length"
    if source is None or _plain(quote) not in _plain(source[2]):
        # the model may number turns wrongly: find the quote in the chat, from the expected speaker if it can
        found = [t for t in reversed(turns) if _plain(quote) in _plain(t[2])]
        source = next((t for t in found if t[1] == KINDS[kind]), found[0] if found else None)
        if source is None:
            return row, "quote not in the chat"
        row["turn_id"] = source[0]
    if source[1] != KINDS[kind]:
        return row, "quote from the wrong speaker"
    if not set(_NUMBER.findall(note)) <= set(_NUMBER.findall(quote)):
        return row, "number in the note not in the quote"
    if problem and guardrails.leaks_result(note, problem):
        return row, "states a likely result"
    if kind == "misconception":
        wrong = db.scalar(select(func.count(AnswerRow.id)).join(AnswerTurnRow, AnswerTurnRow.answer_id == AnswerRow.id)
                          .where(AnswerTurnRow.turn_id == source[0], AnswerRow.correct.is_(False)))
        if not wrong:
            return row, "answer not judged wrong"
    return row, None


def capture(db: Session, job: dict) -> list[MemoryItemRow]:
    """Run one queued capture: the model proposes items from the last turns, code checks each one, and every
    item is stored (rejected ones with the reason). Returns the stored rows."""
    rows = db.execute(select(TurnRow.id, TurnRow.role, TurnRow.text).where(TurnRow.session_id == job["session_id"])
                      .order_by(TurnRow.id.desc()).limit(CAPTURE_TURNS + (2 if job.get("skip_latest") else 0))).all()
    turns = [tuple(r) for r in reversed(rows)][:-2] if job.get("skip_latest") else [tuple(r) for r in reversed(rows)]
    turns = turns[-CAPTURE_TURNS:]
    if len(turns) < 2:
        return []
    proposed = _propose(job.get("heading") or "", turns)
    if not proposed:
        return []
    known = {(kind, _plain(quote)) for kind, quote in db.execute(
        select(MemoryItemRow.kind, MemoryItemRow.quote).where(MemoryItemRow.session_id == job["session_id"],
                                                              MemoryItemRow.rejected.is_(None))).all()}
    stored = []
    for item in proposed:
        row, rejected = _check(db, item, turns, job.get("problem", ""))
        if not rejected and (row["kind"], _plain(row["quote"])) in known:
            continue                                          # already remembered from an earlier capture
        known.add((row["kind"], _plain(row["quote"])))
        stored.append(MemoryItemRow(learner_id=job["learner_id"], course_id=job["course_id"],
                                    session_id=job["session_id"], heading=job.get("heading"),
                                    rejected=rejected, active=rejected is None, **row))
    db.add_all(stored)
    db.flush()
    log.info("Memory capture: %d kept, %d rejected", sum(r.rejected is None for r in stored),
             sum(r.rejected is not None for r in stored))
    return stored


def notes(db: Session, learner_id: str, course_id: str, session_id: str, heading: str) -> tuple[str, int]:
    """The newest checked notes as "- Kind: note" lines (this topic first), and how many. Open questions come
    only from this session: an older one has likely been answered since."""
    rows = db.scalars(select(MemoryItemRow).where(
        MemoryItemRow.learner_id == learner_id, MemoryItemRow.course_id == course_id,
        MemoryItemRow.rejected.is_(None), MemoryItemRow.active).order_by(MemoryItemRow.id.desc()).limit(40)).all()
    rows = [r for r in rows if r.kind != "open_question" or r.session_id == session_id]
    rows.sort(key=lambda r: r.heading != heading)             # stable: newest first within each group
    lines = [f"- {_KIND_WORDS.get(r.kind, r.kind)}: {_one_line(r.note)}" for r in rows[:NOTES_SHOWN]]
    return "\n".join(lines), len(lines)
