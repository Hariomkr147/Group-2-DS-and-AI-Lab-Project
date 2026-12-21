"""Request and response models shared by the routers and services."""
from datetime import datetime
from enum import Enum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class Action(str, Enum):
    """What the tutor controller decides to do next."""
    ASK = "ask"              # first diagnostic question on the learner's doubt
    EXPLAIN = "explain"      # explain an NCERT concept
    GUIDE = "guide"          # guide the next step of an NCERT exercise
    PROBE = "probe"          # probing question on the same concept
    HINT = "hint"            # hint, then ask again
    BACKTRACK = "backtrack"  # go down to a weak prerequisite
    ADVANCE = "advance"      # climb back up toward the learner's question
    DONE = "done"            # learner reached the answer
    REDIRECT = "redirect"    # off-topic or answer request; no learner-model update


class InputLabel(str, Enum):
    ON_TOPIC = "on_topic"
    OFF_TOPIC = "off_topic"
    ANSWER_REQUEST = "answer_request"


# ── Course pack ──────────────────────────────────────────────────────────────
class Question(BaseModel):
    id: str
    text: str
    answer: str
    hint: str = ""
    difficulty: int = 1


class Material(BaseModel):
    source: str
    page: str = ""
    text: str
    url: str = ""


class Concept(BaseModel):
    id: str
    name: str
    level: int
    prerequisites: list[str] = Field(default_factory=list)
    materials: list[Material] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)


class ConceptPublic(BaseModel):
    """A concept as learners see it: no questions, so the answer key never leaves the server."""
    id: str
    name: str
    level: int
    prerequisites: list[str] = Field(default_factory=list)
    materials: list[Material] = Field(default_factory=list)


class CoursePack(BaseModel):
    id: str
    title: str
    subject: str
    concepts: list[Concept]


class CourseSummary(BaseModel):
    id: str
    title: str
    subject: str
    concept_count: int


class GraphEdge(BaseModel):
    prerequisite: str
    concept: str


class CourseGraph(BaseModel):
    course_id: str
    nodes: list[ConceptPublic]
    edges: list[GraphEdge]


class GraphConcept(ConceptPublic):
    """A learning-graph concept. materials holds its evidence quotes with their NCERT citations; grade to
    chapter is where it is first quoted."""
    description: str = ""
    grade: int | None = None
    subject: str | None = None
    book_code: str | None = None
    chapter: int | None = None


class LearningGraphEdge(GraphEdge):
    confidence: float
    reason: str = ""
    evidence: Material | None = None


class LearningGraph(BaseModel):
    course_id: str
    run_id: str
    nodes: list[GraphConcept]
    edges: list[LearningGraphEdge]


# ── Sessions and chat ────────────────────────────────────────────────────────
class Chapter(BaseModel):
    grade: int = Field(ge=6, le=10)
    subject: Literal["maths", "science"]
    book_code: str = Field(min_length=1, max_length=80)
    chapter: int


class ChapterTopics(Chapter):
    title: str | None = None
    topics: list[str]                        # passage headings, in display order; the key for opening a topic
    topic_labels: dict[str, str] = {}        # heading -> name to show, from ncert_topics.label


class SessionCreate(BaseModel):
    learner_id: str | None = None  # defaults to the signed-in username
    course_id: str
    grade: int | None = Field(default=None, ge=6, le=10)
    subject: Literal["maths", "science"] | None = None
    chapter: Chapter | None = None


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    new_topic: bool = False
    concept_id: str | None = Field(default=None, max_length=200)
    topic_heading: str | None = Field(default=None, min_length=1, max_length=2000)
    # NCERT picks from the side panel, which may lie outside the session's chapter (text must be the fixed wording
    # the panel sends, see tutor.handle_message):
    topic_chapter: Chapter | None = None       # the chapter of topic_heading, when it is not the session's
    graph_concept: str | None = Field(default=None, min_length=1, max_length=200)   # open a learning-graph concept
    resume: bool = False                          # reopen the learner's saved place from an earlier chat
    request_id: UUID | None = None


class Resource(BaseModel):
    source: str
    page: str = ""
    url: str = ""
    passage_id: str | None = None


class ServiceCall(BaseModel):
    """One outbound HTTP call made during a turn (a model API, the Qwen host, the NCERT embedder)."""
    service: str
    ms: int
    status: int | str


class Latency(BaseModel):
    """Where a turn's time went (services/trace.latency)."""
    total_ms: int                  # from receiving the message to the reply being ready (saving excluded)
    external_ms: int               # of which waiting on outside services
    calls: list[ServiceCall] = Field(default_factory=list)


class TutorReply(BaseModel):
    reply: str
    action: Action
    label: InputLabel
    concept_id: str | None = None
    level: int | None = None
    resource: Resource | None = None
    misconception: str | None = None   # unconfirmed suggestion: a rule name ("divides_by_the_percent") or one sentence
    wrong_step: int | None = None      # first wrong line of the learner's working (1-based), when working was sent
    chapter: Chapter | None = None
    generation: Literal["hosted", "extractive"] | None = None
    model_provider: str | None = None  # actual writer, including an explicitly labelled recovery model
    latency: Latency | None = None     # how long the turn took; a replay returns the original turn's numbers


class TraceStep(BaseModel):
    """One layer's report during a turn (services/trace.py)."""
    stage: str
    title: str
    detail: str = ""
    data: dict | None = None   # structured detail, e.g. the scores behind a prerequisite_check decision
    ms: int | None = None      # milliseconds from the start of the turn (None for steps saved before this existed)


class Turn(BaseModel):
    role: str  # "learner" or "tutor"
    text: str
    detail: TutorReply | None = None
    request_id: str | None = None
    steps: list[TraceStep] | None = None   # tutor turns: how the reply was made


class SessionInfo(BaseModel):
    session_id: str
    learner_id: str
    course_id: str
    target_concept: str | None = None
    current_concept: str | None = None
    history: list[Turn] = Field(default_factory=list)


# ── Learner model ────────────────────────────────────────────────────────────
class AnswerIn(BaseModel):
    course_id: str
    session_id: str
    concept_id: str
    correct: bool


class ConceptProgress(BaseModel):
    concept_id: str
    name: str
    level: int
    attempts: int
    correct: int
    readiness: float
    mastery_threshold: float = 0.7          # readiness that counts as mastered for this concept
    mastered: bool = False


class Progress(BaseModel):
    learner_id: str
    course_id: str
    concepts: list[ConceptProgress]



class SkillPart(BaseModel):
    """One part of a chapter's mastery (services/learner_model.chapter_parts): the answers on one AKT skill, scored
    by AKT's chance of a right next answer on it, or (skill None) the answers with no skill, scored by smoothed
    accuracy."""
    skill_index: int | None                  # AKT checkpoint skill index (kt_skills.checkpoint_index)
    skill: str | None                        # its name; None for the accuracy part
    mastery: float
    source: Literal["akt", "accuracy"]
    answers: int
    correct: int


class ChapterMastery(BaseModel):
    """Mastery on one NCERT chapter against its mastery threshold: AKT on the answers linked to a concept with a
    skill, smoothed accuracy on the rest, weighted by their answers (services/learner_model.chapter_score).
    parts lists those pieces, so the panel can show the chance per skill."""
    concept_id: str                          # the chapter id answers are recorded on, e.g. 7-maths-gegp1-8
    book_code: str
    chapter: int
    title: str
    mastery: float
    mastery_threshold: float
    mastered: bool
    source: Literal["akt", "accuracy", "mixed"]
    answers: int
    correct: int
    parts: list[SkillPart] = []


class SubjectMastery(BaseModel):
    """Mastery in one class and subject. mastery is the average of chapter mastery over all chapters_total
    chapters, untried ones counting as 0. mastered needs every chapter in the subject mastered."""
    grade: int
    subject: str
    mastery: float
    mastery_threshold: float
    mastered: bool
    source: Literal["akt", "accuracy", "mixed"]
    answers: int
    correct: int
    chapters_total: int                      # chapters in the class and subject's books
    chapters_practised: int                  # chapters with at least one checked answer
    chapters_mastered: int
    chapters: list[ChapterMastery]


class MasteryOverview(BaseModel):
    """Every class and subject the learner has checked answers in (none until the tutor checks one)."""
    learner_id: str
    course_id: str
    subjects: list[SubjectMastery]


class SavedTopic(BaseModel):
    heading: str
    chapter: Chapter


class LearnerState(BaseModel):
    """Where the learner is in a course across sessions: the last open topic and the detour above it (the topics
    to climb back through, main topic first). topic is None until a topic has been opened."""
    learner_id: str
    course_id: str
    session_id: str | None = None
    topic: SavedTopic | None = None
    detour: list[SavedTopic] = []
    updated_at: datetime | None = None


class LearnerConcept(BaseModel):
    """One graph concept with this learner's mastery (services/learner_graph.py explains the statuses)."""
    id: str
    name: str
    level: int
    grade: int | None = None
    subject: str | None = None
    book_code: str | None = None
    chapter: int | None = None
    prerequisites: list[str] = []
    status: Literal["mastered", "learning", "struggling", "ready", "unseen"]
    readiness: float | None = None          # None: no evidence yet
    mastery_threshold: float = 0.7          # readiness that counts as mastered for this concept
    source: Literal["akt", "accuracy"] | None = None
    attempts: int = 0
    correct: int = 0


class LearnerGraph(BaseModel):
    """The learning graph as one learner sees it: mastery on each concept, the concepts ready to learn next and
    the ones to review."""
    learner_id: str
    course_id: str
    run_id: str
    nodes: list[LearnerConcept]
    edges: list[LearningGraphEdge]
    next: list[str]
    review: list[str]
    counts: dict[str, int]


# ── Search and practice ──────────────────────────────────────────────────────
class SearchHit(BaseModel):
    concept_id: str
    score: float
    material: Material
    chapter: Chapter | None = None
    passage_id: str | None = None


class PracticeRequest(BaseModel):
    course_id: str
    concept_id: str
    difficulty: int | None = None
    count: int = Field(default=3, ge=1, le=10)


class DiagnosticRequest(BaseModel):
    learner_id: str | None = None
    course_id: str
    per_concept: int = Field(default=1, ge=1, le=3)


class QuestionOut(BaseModel):
    """A question without its answer, safe to send to the learner."""
    id: str
    concept_id: str
    text: str
    hint: str = ""
    difficulty: int = 1


class AssessmentRequest(BaseModel):
    session_id: str
    kind: Literal["practice", "diagnostic"]
    concept_id: str | None = None
    difficulty: int | None = None


class AssessmentAnswer(BaseModel):
    text: str = Field(min_length=1, max_length=2000, pattern=r"\S")


class AssessmentResult(BaseModel):
    correct: bool
