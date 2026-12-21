"""Mastery per class and subject, and per chapter inside it, for the side panel.

NCERT chat records each checked answer on its chapter ("7-maths-gegp1-8": class, subject, book, chapter).
A chapter's mastery is learner_model.chapter_score: AKT on the answers linked to a concept with a skill, smoothed
accuracy on the rest, weighted by their answers ("mixed" when both; always accuracy for science, which has no AKT
skill). A subject's mastery is the plain average of its chapters' mastery over every chapter in the subject's
books (ncert.chapter_count), an untried chapter counting as 0: practising one chapter well does not make the whole
subject look strong. Coverage is reported beside it (chapters practised and mastered out of the subject's total),
and a subject counts as mastered only when every one of its chapters is. Each chapter also lists its parts
(learner_model.chapter_parts): the chance of a right next answer per AKT skill, and the accuracy part.
Thresholds come from mastery_policy (0.7 unless a row says otherwise).
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import KtSkillRow
from ..schemas import ChapterMastery, MasteryOverview, SkillPart, SubjectMastery
from . import akt, learner_model, mastery_policy, ncert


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
    tracer = akt.get_tracer()
    parts = {concept: learner_model.chapter_parts(tracer, rows, concept) for concept in tally}
    skills = {s for found in parts.values() for s in (p["skill"] for p in found) if s is not None}
    names = dict(db.execute(select(KtSkillRow.checkpoint_index, KtSkillRow.name)
                            .where(KtSkillRow.checkpoint_index.in_(skills))).all()) if skills else {}
    subjects: dict[tuple[int, str], list[ChapterMastery]] = {}
    for concept, (n, right) in tally.items():
        grade, subject, book, chapter = _chapter_key(concept)
        p, source = learner_model.combine(parts[concept])
        limit = policy[concept].threshold
        subjects.setdefault((grade, subject), []).append(ChapterMastery(
            concept_id=concept, book_code=book, chapter=chapter,
            title=ncert.chapter_title({"book_code": book, "chapter": chapter}) or f"Chapter {chapter}",
            mastery=round(p, 3), mastery_threshold=limit, mastered=p >= limit, source=source,
            answers=n, correct=right,
            parts=[SkillPart(skill_index=part["skill"], skill=names.get(part["skill"]), mastery=round(part["mastery"], 3),
                             source=part["source"], answers=part["answers"], correct=part["correct"])
                   for part in parts[concept]]))
    out = []
    for (grade, subject), chapters in sorted(subjects.items()):
        chapters.sort(key=lambda c: c.chapter)
        sources = {"akt", "accuracy"} if any(c.source == "mixed" for c in chapters) else {c.source for c in chapters}
        mastered = sum(c.mastered for c in chapters)
        chapters_total = max(ncert.chapter_count(grade, subject), len(chapters))
        p = sum(c.mastery for c in chapters) / chapters_total      # untried chapters count as 0
        out.append(SubjectMastery(
            grade=grade, subject=subject, mastery=round(p, 3), mastery_threshold=mastery_policy.DEFAULT_THRESHOLD,
            mastered=mastered == chapters_total, source=sources.pop() if len(sources) == 1 else "mixed",
            answers=sum(c.answers for c in chapters), correct=sum(c.correct for c in chapters), chapters_total=chapters_total,
            chapters_practised=len(chapters), chapters_mastered=mastered, chapters=chapters))
    return MasteryOverview(learner_id=learner_id, course_id=course_id, subjects=out)
