"""Predicted vs actual on judged NCERT answers: logged before each answer is recorded, and evaluated."""
import sys
from itertools import product
from pathlib import Path

import pytest
from sqlalchemy import select

from app.db import AnswerPredictionRow, SessionLocal
from app.services import akt, ncert, socratic, tutor

from .test_ncert_skill import _item, _ncert_session

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import eval_predictions as ev  # noqa: E402


class _Tracer:
    """Stands in for AKT: C07-MAT-08-01 has skill 42; it predicts the share right on it so far."""
    def skill_of(self, concept_id):
        return {"C07-MAT-08-01": 42}.get(concept_id)

    def predict(self, concept_id, attempts):
        mine = [ok for c, ok in attempts if c == concept_id]
        return sum(mine) / len(mine) if mine else None


def _judge(monkeypatch, verdicts, topic=None):
    monkeypatch.setattr(socratic, "judge_attempt", lambda student, reply, problem="": {"right": True, "wrong": False}[reply])
    items = [{**_item(v), **({"topic": topic} if topic else {})} for v in verdicts]
    tutor.judge_and_record(items)
    with SessionLocal() as db:
        return db.scalars(select(AnswerPredictionRow).order_by(AnswerPredictionRow.answer_id)).all()


def test_each_prediction_uses_only_earlier_answers(client, monkeypatch):
    monkeypatch.delenv("KT_MODEL", raising=False)
    _ncert_session()
    rows = _judge(monkeypatch, ["right", "right", "wrong"])
    assert [r.correct for r in rows] == [True, True, False]
    assert [round(r.p_accuracy, 3) for r in rows] == [0.5, 0.667, 0.75]     # (0+1)/2, (1+1)/3, (2+1)/4
    assert all(r.p_akt is None and r.akt_concept is None and r.model is None for r in rows)
    assert [r.p_chapter for r in rows] == [r.p_accuracy for r in rows] and rows[0].chapter_source == "accuracy"


def test_akt_prediction_is_logged_for_answers_on_a_mapped_concept(client, monkeypatch):
    _ncert_session()
    monkeypatch.setattr(akt, "get_tracer", lambda: _Tracer())
    monkeypatch.setattr(ncert, "topic_concepts", lambda topic: ["C07-MAT-08-04", "C07-MAT-08-01"])
    topic = {"book_code": "gegp1", "chapter": 8, "heading": "8.1 Fractions"}
    rows = _judge(monkeypatch, ["right", "wrong"], topic)
    assert rows[0].p_akt is None                          # no mapped history before the first answer
    assert (rows[1].akt_concept, rows[1].akt_skill, rows[1].p_akt) == ("C07-MAT-08-01", 42, 1.0)
    assert rows[1].model == akt.WEIGHTS_SHA256[:12] and rows[1].chapter_source == "akt"


def test_a_failed_prediction_never_stops_the_answer_being_recorded(client, monkeypatch):
    from app.services import learner_model
    _ncert_session()
    monkeypatch.setattr(learner_model, "predict_answer", lambda *a, **k: 1 / 0)
    assert _judge(monkeypatch, ["right"]) == []
    with SessionLocal() as db:
        assert learner_model.stats(db, "l1", ncert.COURSE_ID, "7-maths-gegp1-8") == (1, 1)


def test_auc_matches_pair_counting():
    y = [1, 0, 1, 1, 0, 0, 1]
    p = [0.9, 0.3, 0.6, 0.3, 0.6, 0.1, 0.8]
    pairs = [(a, b) for a, b in product(range(7), repeat=2) if y[a] == 1 and y[b] == 0]
    expected = sum(1 if p[a] > p[b] else 0.5 if p[a] == p[b] else 0 for a, b in pairs) / len(pairs)
    assert ev.auc(y, p) == pytest.approx(expected)
    assert ev.auc([1, 1], [0.2, 0.9]) is None


def test_brier_and_ece():
    assert ev.brier([1, 0], [1.0, 0.0]) == 0 and ev.brier([1, 0], [0.5, 0.5]) == 0.25
    assert ev.ece([1, 1, 0, 0], [0.75, 0.75, 0.25, 0.25]) == pytest.approx(0.25)   # says 75%, gets 100%


def test_report_compares_on_the_same_answers():
    rows = [{"learner_id": "a", "answer_id": i, "akt_skill": 42, "skill_id": 67, "skill_name": "Multiplication",
             "p_akt": pa, "p_accuracy": 0.5, "p_chapter": pa if pa is not None else 0.5, "correct": y}
            for i, (pa, y) in enumerate([(0.9, 1), (0.2, 0), (None, 1), (0.8, 1)])]
    r = ev.report(rows, min_n=3)
    assert r["akt"]["n"] == r["accuracy_same_answers"]["n"] == 3 and r["chapter"]["n"] == 4
    assert r["akt"]["auc"] == 1.0 and r["accuracy_same_answers"]["auc"] == 0.5
    assert r["skills"][(42, 67, "Multiplication")]["enough"] is True
