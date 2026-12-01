"""Mastery per class and subject, and per chapter inside it, for the side panel.

NCERT chat records each checked answer on its chapter ("7-maths-gegp1-8": class, subject, book, chapter).
A chapter's mastery is learner_model.chapter_score: AKT on the answers linked to a concept with a skill, smoothed
accuracy on the rest, weighted by their answers ("mixed" when both; always accuracy for science, which has no AKT
skill). A subject's mastery is its chapters' mastery weighted by their answers, as in learner_model.skill_level.
Thresholds come from mastery_policy (0.7 unless a row says otherwise).
"""
from sqlalchemy.orm import Session

from ..schemas import ChapterMastery, MasteryOverview, SubjectMastery
from . import learner_model, mastery_policy, ncert


def _chapter_key(concept_id: str) -> tuple[int, str, str, int] | None:
    parts = concept_id.split("-")
    if len(parts) == 4 and parts[0].isdigit() and parts[3].isdigit():
        return int(parts[0]), parts[1], parts[2], int(parts[3])
    return None


def overview(db: Session, learner_id: str, course_id: str = ncert.COURSE_ID) -> MasteryOverview:
    rows = learner_model.answer_rows(db, learner_id, course_id)
    tally: dict[str, list[int]] = {}
    for concept, ok, _ in rows:
        if _chapter_key(concept):
            counts = tally.setdefault(concept, [0, 0])
            counts[0], counts[1] = counts[0] + 1, counts[1] + int(ok)
    policy = mastery_policy.policies(db, tally)
    subjects: dict[tuple[int, str], list[ChapterMastery]] = {}
    for concept, (n, right) in tally.items():
        grade, subject, book, chapter = _chapter_key(concept)
        p, source = learner_model.estimate(db, learner_id, course_id, concept, rows)
        limit = policy[concept].threshold
        subjects.setdefault((grade, subject), []).append(ChapterMastery(
            concept_id=concept, book_code=book, chapter=chapter,
            title=ncert.chapter_title({"book_code": book, "chapter": chapter}) or f"Chapter {chapter}",
            mastery=round(p, 3), mastery_threshold=limit, mastered=p >= limit, source=source,
            answers=n, correct=right))
    out = []
    for (grade, subject), chapters in sorted(subjects.items()):
        chapters.sort(key=lambda c: c.chapter)
        total = sum(c.answers for c in chapters)
        p = sum(c.mastery * c.answers for c in chapters) / total
        sources = {"akt", "accuracy"} if any(c.source == "mixed" for c in chapters) else {c.source for c in chapters}
        limit = mastery_policy.DEFAULT_THRESHOLD
        out.append(SubjectMastery(
            grade=grade, subject=subject, mastery=round(p, 3), mastery_threshold=limit, mastered=p >= limit,
            source=sources.pop() if len(sources) == 1 else "mixed", answers=total,
            correct=sum(c.correct for c in chapters), chapters=chapters))
    return MasteryOverview(learner_id=learner_id, course_id=course_id, subjects=out)
