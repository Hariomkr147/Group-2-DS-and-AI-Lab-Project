"""Per-concept mastery thresholds and when the controller steps back to a prerequisite."""
import pytest

from app.db import ConceptPolicyRow, SessionLocal
from app.services import controller, course_store, learner_model, mastery_policy

from .test_learner_graph import _answers, _graph
from .test_ncert_graph import _fake


@pytest.fixture()
def db(client):                       # the client fixture gives a clean database with the sample pack and defaults
    with SessionLocal() as s:
        yield s


def _readiness(monkeypatch, values: dict[str, float | None]):
    """Stub the learner's readiness per concept (None: no evidence on it)."""
    monkeypatch.setattr(learner_model, "concept_readiness", lambda db, l, c, concept: values.get(concept))


def _back(db, concept_id, wrong_in_a_row=1, error=None):
    concept = course_store.get_concept(db, "ncert-maths", concept_id)
    back = controller.prerequisite_to_revisit(db, "l", "ncert-maths", concept, wrong_in_a_row, error)
    return back[0] if back else None


def test_spec_thresholds_are_seeded(db):
    p = mastery_policy.policies(db, ["multiplication", "division", "fractions", "percentages"])
    assert p["multiplication"].threshold == 0.8 and p["division"].threshold == 0.75
    assert p["fractions"].threshold == 0.7 and p["fractions"].backtrack_on_mastery is False
    assert p["percentages"] == mastery_policy.Policy(0.7, True)          # no row: the defaults


def test_seed_keeps_an_edited_row(db):
    db.get(ConceptPolicyRow, "division").mastery_threshold = 0.9
    db.commit()
    mastery_policy.seed(db)
    assert mastery_policy.threshold(db, "division") == 0.9


def test_strong_on_this_concept_is_a_slip(db, monkeypatch):
    _readiness(monkeypatch, {"percentages": 0.75, "fractions": 0.2})
    assert _back(db, "percentages", wrong_in_a_row=3) is None            # strong here: no step back


def test_weak_prerequisite_with_evidence_steps_back_at_once(db, monkeypatch):
    _readiness(monkeypatch, {"percentages": 0.4, "fractions": 0.5})
    assert _back(db, "percentages") == "fractions"


def test_threshold_is_the_prerequisites_own(db, monkeypatch):
    _readiness(monkeypatch, {"fractions": 0.4, "division": 0.72})        # above 0.7, below division's 0.75
    assert _back(db, "fractions", wrong_in_a_row=2) == "division"
    _readiness(monkeypatch, {"fractions": 0.4, "division": 0.76})
    assert _back(db, "fractions", wrong_in_a_row=2) is None              # division known: the gap is in fractions


def test_fractions_does_not_step_back_on_mastery_alone(db, monkeypatch):
    _readiness(monkeypatch, {"fractions": 0.4, "division": 0.3})
    assert _back(db, "fractions", wrong_in_a_row=1) is None              # weak division alone is not enough
    assert _back(db, "fractions", wrong_in_a_row=2) == "division"        # plus repeated wrong answers here


def test_untried_prerequisite_is_not_weak(db, monkeypatch):
    _readiness(monkeypatch, {"percentages": 0.4})                        # fractions: no evidence
    assert _back(db, "percentages", wrong_in_a_row=1) is None
    assert _back(db, "percentages", wrong_in_a_row=2) == "fractions"     # checked after repeated wrong answers


def test_progress_reports_threshold_and_mastered(client):
    sid = client.post("/sessions", json={"learner_id": "admin", "course_id": "ncert-maths"}).json()["session_id"]
    for _ in range(2):
        r = client.post("/learners/admin/answers", json={"course_id": "ncert-maths", "session_id": sid,
                                                         "concept_id": "division", "correct": True})
    rows = {c["concept_id"]: c for c in r.json()["concepts"]}
    assert rows["division"]["readiness"] == 0.75 and rows["division"]["mastery_threshold"] == 0.75
    assert rows["division"]["mastered"] is True                          # (2 + 1) / (2 + 2) = 0.75
    assert rows["multiplication"]["mastery_threshold"] == 0.8 and rows["multiplication"]["mastered"] is False


def test_graph_uses_each_concepts_threshold(ncert_client, monkeypatch):
    _fake(monkeypatch)
    with SessionLocal() as s:
        s.add(ConceptPolicyRow(concept_id="int", mastery_threshold=0.85))
        s.commit()
    _answers(ncert_client, {"int": [True] * 3, "var": [True] * 3})       # both at (3 + 1) / (3 + 2) = 0.8
    nodes = {n["id"]: n for n in _graph(ncert_client)["nodes"]}
    assert nodes["int"]["status"] == "learning" and nodes["int"]["mastery_threshold"] == 0.85
    assert nodes["var"]["status"] == "mastered" and nodes["var"]["mastery_threshold"] == 0.7


# ---- the misconception detector as evidence

def test_error_in_a_prerequisite_steps_back_at_once(db, monkeypatch):
    _readiness(monkeypatch, {"fractions": 0.4})                          # division untried
    assert _back(db, "fractions", wrong_in_a_row=1) is None
    assert _back(db, "fractions", wrong_in_a_row=1, error="subtracts_instead_of_dividing") == "division"


def test_error_does_not_send_back_to_a_mastered_prerequisite(db, monkeypatch):
    _readiness(monkeypatch, {"fractions": 0.4, "division": 0.8})
    assert _back(db, "fractions", wrong_in_a_row=1, error="subtracts_instead_of_dividing") is None


def test_strong_learner_is_not_sent_back_by_an_error(db, monkeypatch):
    _readiness(monkeypatch, {"fractions": 0.75})
    assert _back(db, "fractions", wrong_in_a_row=1, error="subtracts_instead_of_dividing") is None


def test_error_in_this_concept_keeps_the_learner_here(db, monkeypatch):
    _readiness(monkeypatch, {"percentages": 0.4, "fractions": 0.5})     # fractions weak: would step back at once
    assert _back(db, "percentages", wrong_in_a_row=1, error="divides_by_the_percent") is None
    assert _back(db, "percentages", wrong_in_a_row=2, error="divides_by_the_percent") == "fractions"


def test_chat_steps_back_when_the_error_points_at_division(client):
    def say(sid, text):
        return client.post(f"/sessions/{sid}/messages", json={"text": text}).json()

    sid = client.post("/sessions", json={"learner_id": "m1", "course_id": "ncert-maths"}).json()["session_id"]
    assert say(sid, "Teach me fractions")["concept_id"] == "fractions"   # asks "What is 1/5 of 50?"
    r = say(sid, "45")                                                   # 50 - 5: subtracted instead of dividing
    assert r["action"] == "backtrack" and r["concept_id"] == "division"

    sid = client.post("/sessions", json={"learner_id": "m2", "course_id": "ncert-maths"}).json()["session_id"]
    say(sid, "Teach me fractions")
    r = say(sid, "250")                                                  # 50 x 5: an error in fractions itself
    assert r["action"] == "hint" and r["concept_id"] == "fractions"


# ---- an untried skill has no score, even when AKT could estimate it

class _ConfidentTracer:
    """Stands in for AKT: every concept has a skill and every estimate is 0.9."""
    def skill_of(self, concept_id):
        return 0

    def predict(self, concept_id, attempts):
        return 0.9 if attempts else None


def test_untried_skill_has_no_score_even_with_akt(client, monkeypatch):
    from app.services import akt
    monkeypatch.setattr(akt, "get_tracer", lambda: _ConfidentTracer())
    sid = client.post("/sessions", json={"learner_id": "u1", "course_id": "ncert-maths"}).json()["session_id"]
    with SessionLocal() as s:
        learner_model.record(s, "u1", "ncert-maths", sid, "division", True)
        s.commit()
        assert learner_model.concept_readiness(s, "u1", "ncert-maths", "division") == 0.9     # answered: AKT
        assert learner_model.concept_readiness(s, "u1", "ncert-maths", "fractions") is None   # untried
        mastery = learner_model.concept_mastery(s, "u1", "ncert-maths", ["division", "fractions"])
        assert mastery["division"] == (0.9, "akt", 1, 1) and mastery["fractions"] == (None, None, 0, 0)
