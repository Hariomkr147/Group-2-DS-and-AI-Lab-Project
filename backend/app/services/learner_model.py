"""Learner model: how well the learner knows each concept.

Stub: smoothed accuracy per concept (the fallback described in the report).
Swap `readiness` for the trained DKT model behind the same interface; DKT reads
`session_sequence`. History is kept per learner and per course, so courses never mix.
"""
import logging
from collections.abc import Iterable

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from ..db import AnswerConceptRow, AnswerRow
from . import akt

_log = logging.getLogger("uvicorn.error")  # shown by default under uvicorn; no app logging config exists


def record(db: Session, learner_id: str, course_id: str, session_id: str, concept_id: str, correct: bool,
           graph_concepts: Iterable[str] = ()) -> int:
    """One answer on `concept_id` (a pack concept or an NCERT chapter), linked to the learning-graph concepts
    it was about, if any. Returns the answer's id."""
    answer = AnswerRow(learner_id=learner_id, course_id=course_id, session_id=session_id,
                       concept_id=concept_id, correct=correct)
    db.add(answer)
    db.flush()
    db.add_all(AnswerConceptRow(answer_id=answer.id, concept_id=c) for c in dict.fromkeys(graph_concepts))
    db.flush()
    return answer.id


def stats(db: Session, learner_id: str, course_id: str, concept_id: str) -> tuple[int, int]:
    """(attempts, correct) on a concept: answers recorded on it, or linked to it as a graph concept."""
    linked = select(AnswerConceptRow.answer_id).where(AnswerConceptRow.concept_id == concept_id)
    attempts, correct = db.execute(
        select(func.count(AnswerRow.id), func.coalesce(func.sum(case((AnswerRow.correct, 1), else_=0)), 0))
        .where(AnswerRow.learner_id == learner_id, AnswerRow.course_id == course_id,
               or_(AnswerRow.concept_id == concept_id, AnswerRow.id.in_(linked)))).one()
    return int(attempts), int(correct)


def concept_mastery(db: Session, learner_id: str, course_id: str,
                    concept_ids: Iterable[str]) -> dict[str, tuple[float | None, str | None, int, int]]:
    """For many graph concepts at once: (readiness, "akt" or "accuracy", attempts, correct). Readiness and source
    are None until the learner has answered the concept itself; an AKT estimate drawn only from other skills does
    not count. Same rules as concept_readiness, with the answers read in two queries instead of a few per concept."""
    right = func.coalesce(func.sum(case((AnswerRow.correct, 1), else_=0)), 0)
    mine = (AnswerRow.learner_id == learner_id, AnswerRow.course_id == course_id)
    counts: dict[str, list[int]] = {}
    for concept, n, ok in [
        *db.execute(select(AnswerConceptRow.concept_id, func.count(AnswerRow.id), right)
                    .join(AnswerRow, AnswerRow.id == AnswerConceptRow.answer_id)
                    .where(*mine).group_by(AnswerConceptRow.concept_id)).all(),
        *db.execute(select(AnswerRow.concept_id, func.count(AnswerRow.id), right)
                    .where(*mine).group_by(AnswerRow.concept_id)).all()]:
        total = counts.setdefault(concept, [0, 0])
        total[0], total[1] = total[0] + int(n), total[1] + int(ok)
    tracer = akt.get_tracer()
    sequence = akt_sequence(tracer, answer_rows(db, learner_id, course_id)) if tracer else []
    out = {}
    for cid in concept_ids:
        attempts, correct = counts.get(cid, (0, 0))
        if not attempts:                       # untried: no score, whatever AKT would infer from other skills
            out[cid] = (None, None, 0, 0)
            continue
        p = tracer.predict(cid, sequence) if tracer and tracer.skill_of(cid) is not None else None
        if p is not None:
            out[cid] = (p, "akt", attempts, correct)
        else:
            out[cid] = ((correct + 1) / (attempts + 2), "accuracy", attempts, correct)
    return out


def concept_readiness(db: Session, learner_id: str, course_id: str, concept_id: str) -> float | None:
    """Readiness on one concept (a learning-graph concept or a pack concept), or None until the learner has answered
    it (an answer recorded on it, or linked to it). An AKT estimate drawn only from other skills does not count, so
    an untried prerequisite is never judged weak or strong; the caller can fall back to the chapter."""
    if not stats(db, learner_id, course_id, concept_id)[0]:
        return None
    return estimate(db, learner_id, course_id, concept_id)[0]


def history(db: Session, learner_id: str, course_id: str) -> list[tuple[str, bool]]:
    """All recorded answers of this learner in this course, oldest first."""
    rows = db.execute(select(AnswerRow.concept_id, AnswerRow.correct)
                      .where(AnswerRow.learner_id == learner_id, AnswerRow.course_id == course_id)
                      .order_by(AnswerRow.id)).all()
    return [(c, bool(ok)) for c, ok in rows]


Row = tuple[str, bool, tuple[str, ...]]     # (concept the answer is recorded on, correct, linked graph concepts)


def answer_rows(db: Session, learner_id: str, course_id: str) -> list[Row]:
    """All answers of this learner in this course, oldest first, each with the graph concepts it is linked to
    (an NCERT answer is recorded on its chapter and linked to the concepts of the topic; links sorted by id)."""
    found = db.execute(
        select(AnswerRow.id, AnswerRow.concept_id, AnswerRow.correct, AnswerConceptRow.concept_id)
        .outerjoin(AnswerConceptRow, AnswerConceptRow.answer_id == AnswerRow.id)
        .where(AnswerRow.learner_id == learner_id, AnswerRow.course_id == course_id)
        .order_by(AnswerRow.id, AnswerConceptRow.concept_id)).all()
    rows: dict[int, tuple[str, bool, list[str]]] = {}
    for answer_id, concept, ok, link in found:
        row = rows.setdefault(answer_id, (concept, bool(ok), []))
        if link is not None:
            row[2].append(link)
    return [(c, ok, tuple(links)) for c, ok, links in rows.values()]


def _akt_unit(tracer, concept: str, links: tuple[str, ...]) -> str | None:
    """What AKT reads one answer as: the first linked graph concept with a skill, else the concept the answer is
    recorded on if it has one (a pack concept). None: AKT does not see this answer."""
    for c in links:
        if tracer.skill_of(c) is not None:
            return c
    return concept if tracer.skill_of(concept) is not None else None


def akt_sequence(tracer, rows: list[Row]) -> list[tuple[str, bool]]:
    """The learner's answers as AKT reads them, oldest first: each answer on its own concept's skill."""
    return [(unit, ok) for c, ok, links in rows if (unit := _akt_unit(tracer, c, links)) is not None]


def predict_answer(db: Session, learner_id: str, course_id: str, chapter_id: str,
                   links: Iterable[str] = ()) -> dict:
    """What the learner model predicts for the NEXT answer on a chapter, linked to `links`, from the answers recorded
    so far; call it before recording that answer. Fields as db.AnswerPredictionRow (without the outcome)."""
    tracer = akt.get_tracer()
    rows = answer_rows(db, learner_id, course_id)
    unit = next((c for c in sorted(links) if tracer and tracer.skill_of(c) is not None), None)
    p_akt = tracer.predict(unit, akt_sequence(tracer, rows)) if unit else None
    mine = [ok for c, ok, _ in rows if c == chapter_id]
    p_chapter, source = chapter_score(tracer, rows, chapter_id) or (0.5, "accuracy")
    return {"chapter_id": chapter_id, "akt_concept": unit, "akt_skill": tracer.skill_of(unit) if unit else None,
            "p_akt": p_akt, "p_accuracy": (sum(mine) + 1) / (len(mine) + 2), "p_chapter": p_chapter,
            "chapter_source": source, "model": akt.WEIGHTS_SHA256[:12] if tracer else None}


def is_chapter(concept_id: str) -> bool:
    """An NCERT chapter id as answers are recorded on it: grade-subject-book-chapter, e.g. 7-maths-gegp1-8."""
    parts = concept_id.split("-")
    return len(parts) == 4 and parts[0].isdigit() and parts[3].isdigit()


def chapter_parts(tracer, rows: list[Row], chapter_id: str) -> list[dict]:
    """The parts one NCERT chapter's mastery is made of, AKT skills first (by skill index), then the accuracy part.

    Each answer in the chapter counts toward one part: the AKT skill of the first concept it is linked to that has
    one, or the accuracy part (skill None) when none has. An AKT part scores AKT's chance of a right next answer on
    that skill, from the learner's whole history; the accuracy part scores smoothed accuracy on its own answers.
    Each part: {"skill", "mastery", "source" ("akt" or "accuracy"), "answers", "correct"}. [] when no answers."""
    counts: dict[int | None, list] = {}                    # skill -> [a concept with it, answers, right]
    for c, ok, links in rows:
        if c != chapter_id:
            continue
        concept = next((x for x in links if tracer and tracer.skill_of(x) is not None), None)
        part = counts.setdefault(tracer.skill_of(concept) if concept else None, [concept, 0, 0])
        part[1], part[2] = part[1] + 1, part[2] + int(ok)
    sequence = akt_sequence(tracer, rows) if tracer and any(s is not None for s in counts) else []
    parts = []
    for skill, (concept, n, right) in sorted(counts.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)):
        p = tracer.predict(concept, sequence) if concept else None     # every concept with a skill shares its estimate
        parts.append({"skill": skill, "mastery": (right + 1) / (n + 2) if p is None else p,
                      "source": "accuracy" if p is None else "akt", "answers": n, "correct": right})
    return parts


def combine(parts: list[dict]) -> tuple[float, str] | None:
    """(mastery, "akt", "accuracy" or "mixed") of a chapter from its parts: their average weighted by their answers,
    so one skill never stands for a whole chapter. None when there are no parts."""
    if not parts:
        return None
    total = sum(p["answers"] for p in parts)
    kinds = {p["source"] for p in parts}
    return sum(p["answers"] * p["mastery"] for p in parts) / total, kinds.pop() if len(kinds) == 1 else "mixed"


def chapter_score(tracer, rows: list[Row], chapter_id: str) -> tuple[float, str] | None:
    """(mastery, "akt", "accuracy" or "mixed") on one NCERT chapter, or None when it has no answers: the parts of
    chapter_parts, combined."""
    return combine(chapter_parts(tracer, rows, chapter_id))


def last_answer_id(db: Session, session_id: str) -> int:
    """The newest answer recorded in this session (0 when none): a mark to count later answers from."""
    return int(db.scalar(select(func.coalesce(func.max(AnswerRow.id), 0)).where(AnswerRow.session_id == session_id)))


def wrong_in_a_row(db: Session, session_id: str, concept_id: str, after_id: int = 0) -> int:
    """Wrong answers at the end of this session's answers on the concept, counting only answers after `after_id`.
    A right answer ends the run."""
    rows = db.scalars(select(AnswerRow.correct)
                      .where(AnswerRow.session_id == session_id, AnswerRow.concept_id == concept_id,
                             AnswerRow.id > after_id)
                      .order_by(AnswerRow.id.desc()).limit(20)).all()
    wrong = 0
    for ok in rows:
        if ok:
            break
        wrong += 1
    return wrong


def readiness(db: Session, learner_id: str, course_id: str, concept_id: str) -> float:
    """Chance the learner answers this concept correctly next (0 to 1)."""
    return estimate(db, learner_id, course_id, concept_id)[0]


def estimate(db: Session, learner_id: str, course_id: str, concept_id: str,
             rows: list[Row] | None = None) -> tuple[float, str]:
    """(chance of a correct next answer, "akt", "accuracy" or "mixed").

    An NCERT chapter mixes AKT and accuracy over its answers (chapter_score). Any other concept uses the trained
    AKT when KT_MODEL=akt, the concept has a mapped skill and the learner has mapped history; otherwise smoothed
    accuracy (0.5 when unseen). `rows` is answer_rows() for this learner and course, when the caller has it."""
    tracer = akt.get_tracer()
    if is_chapter(concept_id):
        scored = chapter_score(tracer, answer_rows(db, learner_id, course_id) if rows is None else rows, concept_id)
        p, source = scored or (0.5, "accuracy")
        _log.info("readiness chapter=%s source=%s p=%.3f", concept_id, source, p)
        return p, source
    if tracer is None:
        why = "KT_MODEL is not akt or AKT failed to load"
    elif tracer.skill_of(concept_id) is None:
        why = "concept has no usable exact link in concept_skill_map"
    else:
        rows = answer_rows(db, learner_id, course_id) if rows is None else rows
        p = tracer.predict(concept_id, akt_sequence(tracer, rows))
        if p is not None:
            _log.info("readiness concept=%s source=akt p=%.3f", concept_id, p)
            return p, "akt"
        why = "no mapped answer history yet"
    if rows is None:
        attempts, correct = stats(db, learner_id, course_id, concept_id)
    else:
        mine = [ok for c, ok, links in rows if c == concept_id or concept_id in links]
        attempts, correct = len(mine), sum(mine)
    p = (correct + 1) / (attempts + 2)  # unseen concept = 0.5
    _log.info("readiness concept=%s source=smoothed p=%.3f (%s)", concept_id, p, why)
    return p, "accuracy"


def skill_level(db: Session, learner_id: str, course_id: str, grade: int, subject: str) -> dict:
    """Skill in one NCERT class and subject on a 1 to 10 scale: the readiness of each chapter the learner has
    answered in, weighted by its answers. level is None until there is a graded answer."""
    rows = answer_rows(db, learner_id, course_id)
    prefix = f"{grade}-{subject}-"
    counts: dict[str, int] = {}
    for c, _, _ in rows:
        if c.startswith(prefix):
            counts[c] = counts.get(c, 0) + 1
    total = sum(counts.values())
    correct = sum(ok for c, ok, _ in rows if c.startswith(prefix))
    if not total:
        return {"grade": grade, "subject": subject, "level": None, "source": None, "answers": 0, "correct": 0}
    scored = {c: estimate(db, learner_id, course_id, c, rows) for c in counts}
    p = sum(scored[c][0] * n for c, n in counts.items()) / total
    sources = {source for _, source in scored.values()}
    return {"grade": grade, "subject": subject, "level": max(1, min(10, round(1 + 9 * p))),
            "source": sources.pop() if len(sources) == 1 else "mixed", "answers": total, "correct": correct}


def session_sequence(db: Session, learner_id: str, course_id: str, session_id: str) -> list[tuple[str, bool]]:
    rows = db.execute(select(AnswerRow.concept_id, AnswerRow.correct)
                      .where(AnswerRow.learner_id == learner_id, AnswerRow.course_id == course_id,
                             AnswerRow.session_id == session_id).order_by(AnswerRow.id)).all()
    return [(c, bool(ok)) for c, ok in rows]
