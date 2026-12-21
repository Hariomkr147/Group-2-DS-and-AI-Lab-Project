"""v2 session state: one typed object, saved in session.pending["v2"].

v1 keeps its state in loose keys of session.pending. v2 keeps all of its state here and leaves those keys alone.
Topic entries have the same shape as v1 stack entries (ncert_path.entry: passage_id, heading, chapter), and `save`
copies the stack and the concept to the session columns, so the learning graph, resume and AKT read a v2 session
the same way they read a v1 session.

Modes:
  choosing   no topic open yet
  teaching   a topic is open and no question is waiting for an answer
  asked      the tutor asked a question; its answer key is in `asked`
A detour (stepped back to a prerequisite) is any mode with a non-empty `stack`.
"""
from typing import Literal, get_args

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...db import SessionRow, TurnRow
from .. import ncert

KEY = "v2"
Mode = Literal["choosing", "teaching", "asked"]
Move = Literal["teach", "hint", "feedback", "ask", "step_back", "return", "show_menu", "clarify", "redirect"]
MOVES: tuple[str, ...] = get_args(Move)


class Topic(BaseModel):
    """A textbook topic, in the shape of a v1 stack entry. A comparison ("A vs B") is side A with side B in
    `compare_with`: it is taught from one passage per side (policy.passage_of, ncert.comparison_passage), and its
    chapter, concept and citation are side A's."""
    passage_id: str
    heading: str
    chapter: dict                      # grade, subject, book_code, chapter
    compare_with: "Topic | None" = None

    @classmethod
    def from_passage(cls, passage: dict) -> "Topic":
        return cls(passage_id=passage["passage_id"], heading=passage["heading"],
                   chapter=ncert.chapter_of(passage).model_dump())

    @property
    def concept_id(self) -> str:
        return ncert.concept_id(self.chapter)

    @property
    def title(self) -> str:
        own = ncert.topic_title(self.heading)
        return f"{own} and {self.compare_with.title}" if self.compare_with else own


class Asked(BaseModel):
    """A question the tutor asked. No question is stored without its answer key."""
    question: str
    expected_answer: str
    wrong: int = 0                     # wrong answers to this question so far
    hints: int = 0


class Exercise(BaseModel):
    question: str
    final_answer: str | None = None    # private, only computed when the problem is supported
    completed: bool = False
    awaiting_final: bool = False
    verification_pending: bool = False
    guided_question: str | None = None  # actual Qwen question, independently graded without a guessed key
    solved_questions: list[str] = Field(default_factory=list)
    hint_level: int = 1
    failed_attempts: int = 0


class State(BaseModel):
    mode: Mode = "choosing"
    topic: Topic | None = None
    asked: Asked | None = None
    exercise: Exercise | None = None
    last_solved: Asked | None = None
    concept_question: str | None = None
    concept_attempts: int = 0
    retry: Asked | None = None         # saved check while practising a smaller skill
    retry_depth: int = 0               # distinguishes local practice from a graph detour
    stack: list[Topic] = Field(default_factory=list)   # topics to return to, the main topic first
    help_streak: int = 0               # help requests in a row on this topic
    last_reply: str = ""
    last_message: str = ""             # the learner message last_reply answered
    last_topic: str = ""               # passage_id of the topic open when last_reply was sent
    offered: Topic | None = None       # a topic matched with middling confidence: "Do you mean ...?" awaits a reply
    menu: list[str] = Field(default_factory=list)   # headings of the last numbered topic menu shown, kept until a new one
    menu_chapter: dict | None = None   # the chapter those headings are in

    @property
    def in_detour(self) -> bool:
        return bool(self.stack)

    @property
    def main_topic(self) -> Topic | None:
        return self.stack[0] if self.stack else self.topic

    # Transitions. Each one leaves the state consistent, so callers never set fields by hand.
    def open_topic(self, topic: Topic) -> None:
        """A new topic chosen by the learner: no detour to return from."""
        self.retry, self.retry_depth = None, 0
        self.exercise, self.last_solved = None, None
        self.concept_question, self.concept_attempts = None, 0
        self.menu, self.menu_chapter = [], None
        self.topic, self.asked, self.stack, self.help_streak, self.mode = topic, None, [], 0, "teaching"

    def ask(self, question: str, expected_answer: str) -> None:
        if self.topic is None and self.exercise is None:
            raise ValueError("a graded question needs a topic or an active exercise")
        self.asked, self.mode = Asked(question=question, expected_answer=expected_answer), "asked"
        if self.exercise:
            self.exercise.guided_question = None

    def answered(self, correct: bool) -> None:
        if self.asked is None:
            return
        if correct:
            self.last_solved = self.asked
            self.asked, self.mode = None, "teaching" if self.topic else "choosing"
        else:
            self.asked.wrong += 1

    def finish_exercise(self) -> None:
        """Completing the original problem cancels any pending prerequisite or intermediate check."""
        if self.stack:
            self.go_back(to_main=True)
        self.asked, self.retry, self.retry_depth = None, None, 0
        self.help_streak = 0
        self.concept_question, self.concept_attempts = None, 0
        self.mode = "teaching" if self.topic else "choosing"
        if self.exercise:
            self.exercise.completed = True
            self.exercise.awaiting_final = False
            self.exercise.verification_pending = False
            self.exercise.guided_question = None

    def step_back(self, prerequisite: Topic) -> None:
        if self.topic is None:
            raise ValueError("cannot step back with no topic open")
        self.stack.append(self.topic)
        self.topic, self.asked, self.help_streak, self.mode = prerequisite, None, 0, "teaching"

    def go_back(self, to_main: bool = False) -> None:
        """Climb out of a detour: one level, or straight to the main topic."""
        if not self.stack:
            return
        self.topic = self.stack[0] if to_main else self.stack[-1]
        self.stack = [] if to_main else self.stack[:-1]
        self.asked, self.help_streak, self.mode = None, 0, "teaching"


def allowed_moves(state: State, *, has_prerequisites: bool = False) -> tuple[str, ...]:
    """The moves the planner may pick in this state. Asking it to choose only from these keeps it from
    giving feedback with no question asked, or returning from a detour that does not exist."""
    moves = ["teach", "show_menu", "clarify", "redirect"]
    if state.topic is not None:
        moves += ["hint", "ask"]
        if has_prerequisites:
            moves.append("step_back")
    if state.mode == "asked" or state.concept_question or (state.exercise and not state.exercise.completed):
        moves.append("feedback")
    if state.in_detour:
        moves.append("return")
    return tuple(m for m in MOVES if m in moves)


def scope(session: SessionRow) -> dict:
    """The class, subject and chapter chosen when the session started (set by v1's session creation)."""
    return dict((session.pending or {}).get("scope", {}))


def load(session: SessionRow) -> State:
    raw = (session.pending or {}).get(KEY)
    if not raw:
        return State()
    try:
        return State.model_validate(raw)
    except ValidationError:
        return State()                 # saved by an older v2: start clean rather than fail the turn


def save(session: SessionRow, state: State) -> None:
    """Write the state back and mirror it to the session columns other services read."""
    # A new dict, not an in-place change: the JSON column only notices reassignment. The open topic is also written
    # to the v1 keys the TF-IDF router reads for context (guardrails.classify_input).
    pending = {**(session.pending or {}), KEY: state.model_dump(mode="json")}
    if state.topic is not None:
        pending.update(chapter=state.topic.chapter, chapter_heading=state.topic.heading,
                       passage_id=state.topic.passage_id)
    session.pending = pending
    session.stack = [t.model_dump(mode="json") for t in state.stack]
    if state.topic is not None:
        session.current_concept = state.topic.concept_id
        main = state.main_topic
        session.target_concept = main.concept_id if main else state.topic.concept_id


def recent_turns(db: Session, session: SessionRow, limit: int = 100) -> list[tuple[str, str]]:
    """The last `limit` turns, oldest first, as (role, text) with role "learner" or "tutor"."""
    rows = db.execute(select(TurnRow.role, TurnRow.text).where(TurnRow.session_id == session.id)
                      .order_by(TurnRow.id.desc()).limit(limit)).all()
    return [("learner" if role == "learner" else "tutor", text) for role, text in reversed(rows)]
