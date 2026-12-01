import sys
from pathlib import Path

import pytest

from app.db import Base, ConceptSkillRow, KtSkillRow, SessionLocal, engine
from app.services import akt, learner_model

torch = pytest.importorskip("torch")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import load_skill_mapping  # noqa: E402

TABLES = [KtSkillRow.__table__, ConceptSkillRow.__table__]


@pytest.fixture()
def skill_map_db():
    """The concept_skill_map and kt_skills tables, filled from the handover CSVs by the loader."""
    Base.metadata.drop_all(engine, tables=list(reversed(TABLES)))
    Base.metadata.create_all(engine, tables=TABLES)
    skills, links, problems = load_skill_mapping.read()
    assert problems == []
    with SessionLocal() as db:
        load_skill_mapping.load(db, skills, links)
        db.commit()
        yield db


@pytest.fixture()
def tracer(monkeypatch, skill_map_db):
    monkeypatch.setenv("KT_MODEL", "akt")
    monkeypatch.setattr(akt, "_tracer", None)
    monkeypatch.setattr(akt, "_tried", False)
    t = akt.get_tracer()
    assert t is not None
    return t


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("KT_MODEL", raising=False)
    assert akt.get_tracer() is None


def test_map_gate(skill_map_db):
    mapping = akt.load_map(skill_map_db)
    assert len(mapping) == 50                              # 43 NCERT concepts + 7 sample-pack concepts
    assert mapping["fraction_division"] == 38
    assert "percentages" not in mapping                    # exact, but skill 75 (Percents) has tier C data
    assert "C06-MAT-05-04" not in mapping                  # partial links never feed AKT
    assert not any("-SCI-" in c for c in mapping)          # science is unmapped
    assert mapping["C09-MAT-03-08"] == 79                  # integers +/- (12,741 rows) over x/÷ (7,058 rows)


def test_predicts_only_mapped_concepts(tracer):
    history = [("fraction_division", True), ("fraction_division", True), ("division", False)]
    p = tracer.predict("fraction_division", history)
    assert 0.0 < p < 1.0
    assert tracer.predict("division", history) is None          # unmapped concept: no guessed skill
    assert tracer.predict("fraction_division", [("division", True)]) is None  # no mapped history yet


def test_more_correct_answers_raise_readiness(tracer):
    wrong = tracer.predict("fraction_division", [("fraction_division", False)] * 6)
    right = tracer.predict("fraction_division", [("fraction_division", True)] * 6)
    assert right > wrong


def test_bad_checksum_falls_back(monkeypatch):
    monkeypatch.setenv("KT_MODEL", "akt")
    monkeypatch.setattr(akt, "_tracer", None)
    monkeypatch.setattr(akt, "_tried", False)
    monkeypatch.setattr(akt, "WEIGHTS_SHA256", "0" * 64)
    assert akt.get_tracer() is None


def test_empty_map_falls_back_until_loaded(monkeypatch):
    Base.metadata.drop_all(engine, tables=list(reversed(TABLES)))
    Base.metadata.create_all(engine, tables=TABLES)
    monkeypatch.setenv("KT_MODEL", "akt")
    monkeypatch.setattr(akt, "_tracer", None)
    monkeypatch.setattr(akt, "_tried", False)
    assert akt.get_tracer() is None                        # table empty: smoothed accuracy
    skills, links, _ = load_skill_mapping.read()
    with SessionLocal() as db:
        load_skill_mapping.load(db, skills, links)
        db.commit()
    assert akt.reload_map() == 50                          # the loader ran: reload picks it up
    assert akt.get_tracer() is not None


def test_reload_drops_a_rejected_link(tracer, skill_map_db, monkeypatch):
    assert tracer.skill_of("fraction_division") == 38
    row = skill_map_db.get(ConceptSkillRow, "fraction_division__S61")
    row.review_status = "rejected"
    skill_map_db.commit()
    assert tracer.skill_of("fraction_division") == 38      # kept in memory until a reload
    assert akt.reload_map() == 49
    assert tracer.skill_of("fraction_division") is None


def test_readiness_uses_akt_then_falls_back(tracer, monkeypatch):
    monkeypatch.setattr(learner_model, "answer_rows", lambda *a: [("fraction_division", True, ())] * 4)
    assert learner_model.readiness(None, "l", "c", "fraction_division") == \
        tracer.predict("fraction_division", [("fraction_division", True)] * 4)
    # unmapped concept: smoothed accuracy path (no database needed once stats is stubbed)
    monkeypatch.setattr(learner_model, "stats", lambda *a: (2, 1))
    assert learner_model.readiness(None, "l", "c", "division") == 0.5


def test_skills_belong_to_concepts_not_chapters(tracer):
    assert tracer.skill_of("7-maths-gegp1-8") is None            # a chapter is a mix of skills
    assert tracer.skill_of("C07-MAT-08-01") == 42 and tracer.skill_of("C07-MAT-08-02") == 38
    rows = [("7-maths-gegp1-8", True, ("C07-MAT-08-01",))] * 3 + [("7-maths-gegp1-8", False, ("C07-MAT-08-04",))]
    assert learner_model.akt_sequence(tracer, rows) == [("C07-MAT-08-01", True)] * 3   # the unmapped one is left out
    p, source = learner_model.chapter_score(tracer, rows, "7-maths-gegp1-8")
    akt_part = tracer.predict("C07-MAT-08-01", [("C07-MAT-08-01", True)] * 3)
    assert source == "mixed" and p == pytest.approx((3 * akt_part + 1 * (0 + 1) / (1 + 2)) / 4)
