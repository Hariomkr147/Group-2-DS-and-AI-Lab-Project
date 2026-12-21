"""A chapter's mastery mixes AKT (answers linked to a concept with a skill) and smoothed accuracy (the rest)."""
import pytest

from app.services import learner_model

CH = "7-maths-gegp1-8"


class _Tracer:
    """Stands in for AKT: C07-MAT-08-01 has a skill; its estimate is the share right on that concept so far."""
    def skill_of(self, concept_id):
        return {"C07-MAT-08-01": 42, "pack_concept": 5}.get(concept_id)

    def predict(self, concept_id, attempts):
        mine = [ok for c, ok in attempts if c == concept_id]
        return sum(mine) / len(mine) if mine and self.skill_of(concept_id) is not None else None


def test_no_answers_no_score():
    assert learner_model.chapter_score(_Tracer(), [], CH) is None


def test_only_unmapped_answers_is_plain_smoothed_accuracy():
    rows = [(CH, True, ("C07-MAT-08-04",)), (CH, True, ()), (CH, False, ())]
    assert learner_model.chapter_score(_Tracer(), rows, CH) == ((2 + 1) / (3 + 2), "accuracy")
    assert learner_model.chapter_score(None, rows, CH) == ((2 + 1) / (3 + 2), "accuracy")    # AKT off: the same


def test_akt_and_accuracy_are_weighted_by_their_answers():
    rows = [(CH, True, ("C07-MAT-08-01",))] * 3 + [(CH, False, ("C07-MAT-08-04",))]
    p, source = learner_model.chapter_score(_Tracer(), rows, CH)
    assert source == "mixed" and p == pytest.approx((3 * 1.0 + 1 * (0 + 1) / (1 + 2)) / 4)


def test_all_answers_on_mapped_concepts_is_akt():
    rows = [(CH, True, ("C07-MAT-08-01",)), (CH, False, ("C07-MAT-08-01", "C07-MAT-08-04"))]
    assert learner_model.chapter_score(_Tracer(), rows, CH) == (0.5, "akt")


def test_other_chapters_feed_akt_but_not_this_chapters_parts():
    rows = [("7-maths-gegp1-5", False, ("C07-MAT-08-01",)), (CH, True, ("C07-MAT-08-01",))]
    # the chapter-5 answer is in AKT's sequence (0.5 overall), but only one answer counts toward this chapter
    assert learner_model.chapter_score(_Tracer(), rows, CH) == (0.5, "akt")


def test_akt_sequence_uses_each_answers_own_skill():
    rows = [(CH, True, ("C07-MAT-08-04", "C07-MAT-08-01")), (CH, False, ()), ("pack_concept", True, ())]
    assert learner_model.akt_sequence(_Tracer(), rows) == [("C07-MAT-08-01", True), ("pack_concept", True)]


def test_chapter_parts_one_per_skill_then_accuracy():
    rows = [(CH, True, ("C07-MAT-08-01",)), (CH, False, ("C07-MAT-08-04",)), (CH, True, ("C07-MAT-08-01",)),
            ("7-maths-gegp1-5", True, ())]
    parts = learner_model.chapter_parts(_Tracer(), rows, CH)
    assert parts == [{"skill": 42, "mastery": 1.0, "source": "akt", "answers": 2, "correct": 2},
                     {"skill": None, "mastery": (0 + 1) / (1 + 2), "source": "accuracy", "answers": 1, "correct": 0}]
    assert learner_model.combine(parts) == learner_model.chapter_score(_Tracer(), rows, CH)
    assert learner_model.chapter_parts(_Tracer(), rows, "7-maths-gegp1-9") == []
