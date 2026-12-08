"""PostgreSQL connection and table definitions (SQLAlchemy 2.0).

Set DATABASE_URL to change the database; the default matches docker-compose.yml.
Tables are created at startup; add Alembic migrations once the schema settles.
"""
import os
from datetime import datetime, timezone
from pathlib import Path

try:
    from dotenv import load_dotenv
    _env_file = Path(__file__).resolve().parent.parent / ".env"
    if _env_file.exists():
        load_dotenv(_env_file)
    else:
        load_dotenv()
except ImportError:
    pass

from sqlalchemy import JSON, ForeignKey, Index, create_engine, false, true
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql+psycopg://tutor:tutor@localhost:5432/tutor")
if DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)

engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def get_db():
    """FastAPI dependency: one database session per request."""
    with SessionLocal() as db:
        yield db


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class CourseRow(Base):
    __tablename__ = "courses"
    id: Mapped[str] = mapped_column(primary_key=True)
    title: Mapped[str]
    subject: Mapped[str]
    # False: the course is kept but not offered in the course picker (GET /courses). Set it in the database.
    listed: Mapped[bool] = mapped_column(default=True, server_default=true())



class NcertTopicRow(Base):
    """How one NCERT topic (a passage heading in ncert_research.passages) is shown in the chapter's topic list.
    Edit rows in the database: label renames it, position orders it, hidden drops it. A heading with no row is
    shown as it is, after the listed ones, in page order. scripts/seed_ncert_topics.py writes a first draft."""
    __tablename__ = "ncert_topics"
    book_code: Mapped[str] = mapped_column(primary_key=True)
    chapter: Mapped[int] = mapped_column(primary_key=True)
    heading: Mapped[str] = mapped_column(primary_key=True)   # exactly as in passages.heading; opening a topic uses it
    label: Mapped[str | None]                                # shown instead of the heading; None: the heading
    position: Mapped[int | None]                             # order within the chapter; None: page order, after these
    hidden: Mapped[bool] = mapped_column(default=False, server_default=false())


class ConceptRow(Base):
    __tablename__ = "concepts"
    course_id: Mapped[str] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True)
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    level: Mapped[int]
    prerequisites: Mapped[list] = mapped_column(JSON, default=list)
    materials: Mapped[list] = mapped_column(JSON, default=list)
    questions: Mapped[list] = mapped_column(JSON, default=list)


class SessionRow(Base):
    __tablename__ = "sessions"
    id: Mapped[str] = mapped_column(primary_key=True)
    learner_id: Mapped[str] = mapped_column(index=True)
    course_id: Mapped[str] = mapped_column(ForeignKey("courses.id"))
    target_concept: Mapped[str | None]
    current_concept: Mapped[str | None]
    pending: Mapped[dict | None] = mapped_column(JSON, default=None)  # question being answered
    stack: Mapped[list] = mapped_column(JSON, default=list)           # concepts to climb back to
    tries: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(default=_now)


class TurnRow(Base):
    __tablename__ = "turns"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    role: Mapped[str]
    text: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(default=_now)


class TurnDetailRow(Base):
    __tablename__ = "turn_details"
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), primary_key=True)
    request_id: Mapped[str] = mapped_column(primary_key=True)
    turn_id: Mapped[int] = mapped_column(ForeignKey("turns.id", ondelete="CASCADE"), unique=True)
    message: Mapped[dict] = mapped_column(JSON)
    reply: Mapped[dict] = mapped_column(JSON)


class TurnStepRow(Base):
    """What each layer reported while the tutor wrote this reply (services/trace.py), shown under the reply.
    A table of its own so create_all adds it to existing databases."""
    __tablename__ = "turn_steps"
    turn_id: Mapped[int] = mapped_column(ForeignKey("turns.id", ondelete="CASCADE"), primary_key=True)
    steps: Mapped[list] = mapped_column(JSON)


class AssessmentItemRow(Base):
    __tablename__ = "assessment_items"
    id: Mapped[str] = mapped_column(primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    concept_id: Mapped[str]
    answer_key: Mapped[str]
    correct: Mapped[bool | None]


class AnswerRow(Base):
    """One learner answer. History is per learner and per course; the session is kept for DKT input."""
    __tablename__ = "answers"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    learner_id: Mapped[str]
    course_id: Mapped[str] = mapped_column(ForeignKey("courses.id"))
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"))
    concept_id: Mapped[str]
    correct: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(default=_now)

    __table_args__ = (Index("ix_answers_learner_course", "learner_id", "course_id"),)


class AnswerConceptRow(Base):
    """The learning-graph concepts one NCERT answer was about (the concepts of the topic on screen). answers keeps
    the chapter as concept_id, which AKT reads; this links the same answer to each graph concept, so mastery can
    be read per concept without counting the answer twice in the history."""
    __tablename__ = "answer_concepts"
    answer_id: Mapped[int] = mapped_column(ForeignKey("answers.id", ondelete="CASCADE"), primary_key=True)
    concept_id: Mapped[str] = mapped_column(primary_key=True, index=True)   # graph_nodes.concept_id


class AnswerTurnRow(Base):
    """The learner turn a judged answer came from, so a memory item quoting that turn can be checked against the
    judge's verdict (services/memory.py)."""
    __tablename__ = "answer_turns"
    answer_id: Mapped[int] = mapped_column(ForeignKey("answers.id", ondelete="CASCADE"), primary_key=True)
    turn_id: Mapped[int] = mapped_column(ForeignKey("turns.id", ondelete="CASCADE"), index=True)


class MemoryItemRow(Base):
    """One fact the model pulled from the chat for long-term memory, with the exact words it quoted. Rejected
    items are kept with the reason, so the checks can be evaluated; only active, unrejected items are used."""
    __tablename__ = "memory_items"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    learner_id: Mapped[str] = mapped_column(index=True)
    course_id: Mapped[str] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"))
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"))
    turn_id: Mapped[int | None] = mapped_column(ForeignKey("turns.id", ondelete="CASCADE"))   # the quoted turn
    kind: Mapped[str]                                     # misconception, example_used, explained, open_question
    quote: Mapped[str]
    note: Mapped[str]
    heading: Mapped[str | None]                           # the topic open when it was captured
    rejected: Mapped[str | None]                          # why a check rejected it; None when kept
    active: Mapped[bool] = mapped_column(default=True)    # False once resolved (a misconception later answered right)
    created_at: Mapped[datetime] = mapped_column(default=_now)


class KtSkillRow(Base):
    """One skill the AKT checkpoint knows (ASSISTments 2009), with the log evidence from Mrityunjay's skill profile.
    checkpoint_index is the model's own index (skill_map.csv mapped_index), not the ASSISTments id.
    Loaded by scripts/load_skill_mapping.py; the model_* fields stay empty until the reliability check is run."""
    __tablename__ = "kt_skills"
    checkpoint_index: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    assistments_skill_id: Mapped[int] = mapped_column(unique=True)
    name: Mapped[str | None]
    name_flag: Mapped[str | None]                         # no_name, single_word, duplicate_name_across_ids, ...
    data_tier: Mapped[str]                                # A, B or C by log volume
    n_rows: Mapped[int]                                   # ASSISTments log rows for the skill
    eligible_for_exact: Mapped[bool]                      # tier A or B and a usable, unique name
    model_auc: Mapped[float | None]                       # held-out AUC of the checkpoint on this skill
    model_ece: Mapped[float | None]                       # held-out calibration error
    reliability_ok: Mapped[bool | None]                   # passed the reliability gate; None until it is run
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)


class ConceptSkillRow(Base):
    """One NCERT concept to AKT skill link (or an explicit 'unmapped' row with no skill). mapping_id is
    "{concept}__S{assistments id}" or "{concept}__NONE". Only exact links on reliable skills should feed AKT;
    partial links are supporting evidence; unmapped concepts (all of science) use smoothed accuracy."""
    __tablename__ = "concept_skill_map"
    mapping_id: Mapped[str] = mapped_column(primary_key=True)
    concept_id: Mapped[str] = mapped_column(index=True)   # graph concept id, e.g. C07-MAT-08-01
    skill_index: Mapped[int | None] = mapped_column(ForeignKey("kt_skills.checkpoint_index"))
    mapping_type: Mapped[str]                             # exact, partial, unmapped
    evidence: Mapped[str]
    review_status: Mapped[str]                            # draft_pending_expert, auto_unmapped, approved, rejected
    model_use: Mapped[str]                                # how the draft says the model may use the link
    source: Mapped[str]                                   # which file or review the row came from
    reviewer: Mapped[str | None]
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)


class AnswerPredictionRow(Base):
    """What the learner model predicted for one judged NCERT answer, from the answers BEFORE it, next to what the
    learner actually did: the data to check AKT against smoothed accuracy on our own learners
    (scripts/eval_predictions.py). Written by tutor.judge_and_record; a table of its own so create_all adds it."""
    __tablename__ = "answer_predictions"
    answer_id: Mapped[int] = mapped_column(ForeignKey("answers.id", ondelete="CASCADE"), primary_key=True)
    learner_id: Mapped[str] = mapped_column(index=True)
    chapter_id: Mapped[str]                               # the chapter the answer is recorded on, 7-maths-gegp1-8
    akt_concept: Mapped[str | None]                       # the linked concept AKT reads the answer as, if any
    akt_skill: Mapped[int | None]                         # its checkpoint skill index (kt_skills.checkpoint_index)
    p_akt: Mapped[float | None]                           # AKT's chance of a right answer; None: no skill or history
    p_accuracy: Mapped[float]                             # smoothed accuracy on the chapter so far (0.5 when new)
    p_chapter: Mapped[float]                              # the chapter score the panel showed (chapter_score)
    chapter_source: Mapped[str]                           # akt, accuracy or mixed
    correct: Mapped[bool]                                 # the judge's verdict on the answer
    model: Mapped[str | None]                             # AKT weights checksum prefix when AKT was on
    created_at: Mapped[datetime] = mapped_column(default=_now)


class ConceptPolicyRow(Base):
    """Teaching settings for one concept (pack or NCERT graph id), read by services/mastery_policy.py. A concept
    with no row uses the defaults there. A table of its own so create_all adds it to existing databases."""
    __tablename__ = "concept_policies"
    concept_id: Mapped[str] = mapped_column(primary_key=True)
    mastery_threshold: Mapped[float | None]               # readiness that counts as mastered; None: the default
    backtrack_on_mastery: Mapped[bool] = mapped_column(default=True)   # False: a weak prerequisite alone is not
                                                                       # enough to step back to it
    note: Mapped[str | None]                              # why the setting differs from the default
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)


class LearnerStateRow(Base):
    """Where a learner is in a course across sessions: the topic open in their latest session and the detour stack
    to climb back through. Each session keeps its own copy in `sessions`; this one lets a new session resume."""
    __tablename__ = "learner_state"
    learner_id: Mapped[str] = mapped_column(primary_key=True)
    course_id: Mapped[str] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True)
    session_id: Mapped[str | None]                                    # the session that last moved it
    topic: Mapped[dict | None] = mapped_column(JSON, default=None)    # {"passage_id", "heading", "chapter"}
    stack: Mapped[list] = mapped_column(JSON, default=list)           # same entries as sessions.stack
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)
