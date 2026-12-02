"""NCERT answers: the tutor's reply is judged in the background, recorded, and shown as mastery per subject."""
from app.db import CourseRow, SessionLocal, SessionRow
from app.services import learner_model, llm, ncert, socratic, tutor


class _FakeModel:
    def __init__(self, label):
        self.label = label

    def generate(self, prompt, system, max_tokens):
        return self.label


def test_judge_reads_the_model_label(monkeypatch):
    monkeypatch.setenv("MESSAGE_CLASSIFIER_PROVIDER", "fake")
    for label, verdict in (("correct", True), ("Incorrect.", False), ("none", None), ("maybe", None)):
        monkeypatch.setattr(llm, "get_provider", lambda name, label=label: _FakeModel(label))
        assert socratic.judge_attempt("It is 12.", "Yes, 12 is right. Well done!") is verdict


def test_judge_is_off_without_a_model(monkeypatch):
    monkeypatch.setenv("MESSAGE_CLASSIFIER_PROVIDER", "templates")
    assert socratic.judge_attempt("It is 12.", "Yes, that's right.") is None


def _ncert_session(learner="l1"):
    with SessionLocal() as db:
        if db.get(CourseRow, ncert.COURSE_ID) is None:
            db.add(CourseRow(id=ncert.COURSE_ID, title="NCERT", subject="maths and science"))
        db.add(SessionRow(id="s1", learner_id=learner, course_id=ncert.COURSE_ID, stack=[], tries=0, pending=None))
        db.commit()


def _item(correct_word, concept="7-maths-gegp1-8"):
    return {"learner_id": "l1", "course_id": ncert.COURSE_ID, "session_id": "s1", "concept_id": concept,
            "student": "my answer", "tutor": correct_word, "problem": ""}


def test_judged_answers_update_mastery_and_skill_level(client, monkeypatch):
    monkeypatch.delenv("KT_MODEL", raising=False)                 # smoothed accuracy, no torch needed
    _ncert_session(learner="admin")                                # /mastery is readable only by the signed-in learner
    assert client.get("/learners/admin/mastery").json()["subjects"] == []

    verdicts = {"right": True, "wrong": False, "unclear": None}
    monkeypatch.setattr(socratic, "judge_attempt", lambda student, reply, problem="": verdicts[reply])
    items = [_item("right"), _item("right"), _item("wrong"), _item("unclear")]
    tutor.judge_and_record([{**item, "learner_id": "admin"} for item in items])

    # 2 right of 3 judged (the unclear one is not recorded): (2 + 1) / (3 + 2) = 0.6
    (maths,) = client.get("/learners/admin/mastery").json()["subjects"]   # classes and subjects never mix
    assert (maths["grade"], maths["subject"], maths["mastery"], maths["source"]) == (7, "maths", 0.04, "accuracy")   # 0.6 / 15 chapters
    assert (maths["answers"], maths["correct"], maths["mastered"]) == (3, 2, False)
    # the 1 to 10 level the memory summary quotes: 1 + 9 * 0.6 = 6.4 -> 6
    with SessionLocal() as db:
        level = learner_model.skill_level(db, "admin", ncert.COURSE_ID, 7, "maths")
        assert (level["level"], level["answers"]) == (6, 3)
        assert learner_model.skill_level(db, "admin", ncert.COURSE_ID, 7, "science")["level"] is None
