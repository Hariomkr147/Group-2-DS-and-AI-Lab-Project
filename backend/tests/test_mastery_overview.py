"""GET /learners/{id}/mastery: mastery per class and subject, and per chapter inside it."""
from app.db import ConceptPolicyRow, SessionLocal
from app.services import learner_model


def _answers(client, results: dict[str, list[bool]], learner="admin"):
    """Record checked answers on NCERT chapters, as the answer judge does."""
    sid = client.post("/sessions", json={"course_id": "ncert", "learner_id": learner}).json()["session_id"]
    with SessionLocal() as db:
        for chapter, oks in results.items():
            for ok in oks:
                learner_model.record(db, learner, "ncert", sid, chapter, ok)
        db.commit()


def test_new_learner_has_no_subjects(ncert_client):
    assert ncert_client.get("/learners/admin/mastery").json()["subjects"] == []


def test_mastery_per_subject_and_chapter(ncert_client):
    _answers(ncert_client, {"7-maths-gegp1-8": [True, True, True],        # (3 + 1) / (3 + 2) = 0.8
                            "7-maths-gegp1-5": [False],                     # (0 + 1) / (1 + 2) = 0.333
                            "8-science-hecu1-2": [True, False]})            # (1 + 1) / (2 + 2) = 0.5
    subjects = ncert_client.get("/learners/admin/mastery").json()["subjects"]
    assert [(s["grade"], s["subject"]) for s in subjects] == [(7, "maths"), (8, "science")]
    maths, science = subjects
    assert [c["chapter"] for c in maths["chapters"]] == [5, 8]
    ch8 = maths["chapters"][1]
    assert (ch8["mastery"], ch8["mastered"], ch8["source"], ch8["answers"]) == (0.8, True, "accuracy", 3)
    assert ch8["title"] and ch8["mastery_threshold"] == 0.7
    assert maths["mastery"] == 0.683 and maths["mastered"] is False   # (0.8 x 3 + 0.333 x 1) / 4, below 0.7
    assert (maths["answers"], maths["correct"]) == (4, 3)
    assert science["mastery"] == 0.5 and science["mastered"] is False and science["source"] == "accuracy"


def test_chapter_uses_its_own_threshold(ncert_client):
    with SessionLocal() as db:
        db.add(ConceptPolicyRow(concept_id="7-maths-gegp1-8", mastery_threshold=0.85))
        db.commit()
    _answers(ncert_client, {"7-maths-gegp1-8": [True, True, True]})
    chapter = ncert_client.get("/learners/admin/mastery").json()["subjects"][0]["chapters"][0]
    assert chapter["mastery_threshold"] == 0.85 and chapter["mastered"] is False


def test_only_the_learner_can_read_their_mastery(ncert_client):
    assert ncert_client.get("/learners/someone-else/mastery").status_code == 403
