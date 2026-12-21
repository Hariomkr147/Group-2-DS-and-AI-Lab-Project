"""Score bands for opening a topic (ncert.band): open directly, ask "Do you mean ...?" first, or no match."""
import json

import pytest

from app.services import llm, ncert, socratic

CHAPTER = {"grade": 7, "subject": "science", "book_code": "gecu1", "chapter": 7}


def _passage(score):
    return {**CHAPTER, "passage_id": "p-radiation", "heading": "7.4 Radiation", "physical_page": 8, "score": score,
            "source_url": "https://ncert.nic.in/textbook/pdf/gecu107.pdf",
            "content": "Radiation carries heat from the Sun to the Earth without any medium in between."}


@pytest.mark.parametrize("score, is_scoped, expected", [
    (0.70, False, "open"), (0.675, False, "open"), (0.65, False, "confirm"), (0.60, False, "confirm"),
    (0.58, False, "confirm"), (0.55, False, "confirm"), (0.54, False, "none"), (0.65, True, "open"), (0.60, True, "open"), (0.589, True, "confirm"),
    (0.55, True, "confirm"), (0.54, True, "none"),
])
def test_band(score, is_scoped, expected):
    assert ncert.band(score, is_scoped) == expected


def test_scoped_needs_class_and_subject():
    assert ncert.scoped({"grade": 7, "subject": "science"}) and not ncert.scoped({"grade": 7}) and not ncert.scoped({})


@pytest.fixture
def lesson(ncert_client, monkeypatch):
    """A v1 session whose search returns one passage at a set score."""
    found = {}
    monkeypatch.setattr(ncert, "rank", lambda *args, **kwargs: [_passage(found["score"])])
    monkeypatch.setattr(ncert, "cited_passage", lambda chapter, passage_id: _passage(found["score"]))
    monkeypatch.setattr(ncert, "topic_passage", lambda chapter, heading: _passage(found["score"]))
    monkeypatch.setattr(socratic, "_hosted", lambda *a, **kw: "Heat can travel as radiation, with no medium. "
                                                              "What else reaches us this way?")

    def start(score, **scope):
        found["score"] = score
        created = ncert_client.post("/sessions", json={"learner_id": "band-test", "course_id": "ncert", **scope})
        path = f"/sessions/{created.json()['session_id']}/messages"
        return lambda text, **body: ncert_client.post(path, json={"text": text, **body}).json()
    return start


def test_a_middling_match_with_no_class_is_confirmed_first(lesson):
    say = lesson(0.63)
    asked = say("how does heat reach us from the sun")
    assert asked["reply"].startswith("Do you mean “Radiation” from Class 7 science?")
    opened = say("yes")
    assert opened["action"] == "explain" and opened["resource"]["passage_id"] == "p-radiation"
    assert "radiation" in opened["reply"].lower()


def test_a_no_asks_which_topic_and_drops_the_offer(lesson):
    say = lesson(0.63)
    say("how does heat reach us from the sun")
    declined = say("no")
    assert declined["reply"].startswith("Okay. Which topic do you mean?")
    assert declined["resource"] is None


def test_a_strong_match_opens_directly(lesson):
    say = lesson(0.72)
    assert say("how does heat reach us from the sun")["action"] == "explain"


def test_just_under_the_floor_in_a_known_class_is_confirmed(lesson):
    say = lesson(0.589, grade=7, subject="science")                # calibration q124: right passage, below 0.60
    assert say("how does heat reach us from the sun")["reply"].startswith("Do you mean “Radiation”")
    assert say("yes")["action"] == "explain"


def test_a_middling_match_in_a_known_class_opens_directly(lesson):
    say = lesson(0.63, grade=7, subject="science")
    assert say("how does heat reach us from the sun")["action"] == "explain"


# v2: the same bands through the planner's topic options

@pytest.fixture
def v2(ncert_client, monkeypatch):
    monkeypatch.setenv("TUTOR_VERSION", "v2")
    monkeypatch.setenv("V2_PLANNER_PROVIDER", "gemini")
    found = {}
    monkeypatch.setattr(ncert, "rank", lambda *a, **kw: [_passage(found["score"])])
    monkeypatch.setattr(ncert, "topic_passage", lambda scope, heading: _passage(found["score"]))
    monkeypatch.setattr(ncert, "cited_passage", lambda chapter, pid: _passage(found["score"]))
    monkeypatch.setattr(ncert, "graph_prerequisites", lambda row, limit=2: [])
    monkeypatch.setattr(ncert, "prerequisites", lambda row, limit=2: [])
    monkeypatch.setattr(ncert, "topic_concepts", lambda topic: [])
    monkeypatch.setattr(ncert, "catalogue", lambda grade, subject: [])
    plans = []

    class FakePlanner:
        model = "fake-planner"

        def generate(self, prompt, system, max_tokens):
            return json.dumps(plans.pop(0)) if plans else "none"
    monkeypatch.setattr(llm, "get_provider", lambda name=None: FakePlanner())
    monkeypatch.setattr(socratic, "_hosted", lambda *a, **kw: "Heat can travel as radiation, with no medium. "
                                                              "What else reaches us this way?")

    def start(score, **scope):
        found["score"] = score
        created = ncert_client.post("/sessions", json={"learner_id": "band-v2", "course_id": "ncert", **scope})
        path = f"/sessions/{created.json()['session_id']}/messages"

        def send(text, plan=None):
            if plan:
                plans.append(plan)
            out = ncert_client.post(path, json={"text": text})
            assert out.status_code == 200, out.text
            return out.json()
        return send
    return start


TEACH_OPTION_1 = {"intent": "switch", "move": "teach", "option": 1, "reason": "Asked about heat from the Sun."}


def test_v2_confirms_a_middling_option_then_opens_it(v2):
    send = v2(0.63, grade=7)                                          # class known, subject not: not scoped
    asked = send("how does heat reach us from the sun", TEACH_OPTION_1)
    assert asked["reply"].startswith("Do you mean “Radiation” from Class 7 science?") and asked["resource"] is None
    opened = send("yes")                                              # read in code: no planner call
    assert opened["action"] == "explain" and opened["resource"]["passage_id"] == "p-radiation"


def test_v2_no_drops_the_offer(v2):
    send = v2(0.63, grade=7)
    send("how does heat reach us from the sun", TEACH_OPTION_1)
    assert send("no")["reply"].startswith("Okay. Which topic do you mean?")


def test_v2_opens_a_strong_or_scoped_option_directly(v2):
    send = v2(0.63, grade=7, subject="science")
    assert send("how does heat reach us from the sun", TEACH_OPTION_1)["action"] == "explain"
