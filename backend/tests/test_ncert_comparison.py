"""Comparison questions ("A vs B"): one search per side, and a reply grounded in a passage for each side."""
import pytest

from app.services import ncert, socratic

CHAPTER = {"grade": 7, "subject": "science", "book_code": "gecu1", "chapter": 7}
SEA = {**CHAPTER, "passage_id": "p-sea", "heading": "7.5 Sea breeze", "physical_page": 10,
       "source_url": "https://ncert.nic.in/textbook/pdf/gecu107.pdf",
       "content": "During the day the land heats faster, so cool air from the sea blows towards the land."}
LAND = {**SEA, "passage_id": "p-land", "heading": "7.6 Land breeze", "physical_page": 11,
        "content": "At night the land cools faster, so air from the land blows towards the sea."}


@pytest.mark.parametrize("query, sides", [
    ("What is the difference between sea breeze and land breeze?", ("sea breeze", "land breeze")),
    ("difference between simple and compound interest", ("simple interest", "compound interest")),
    ("Newton's second versus third law", ("Newton's second law", "third law")),
    ("compare mitosis with meiosis", ("mitosis", "meiosis")),
    ("speed vs velocity", ("speed", "velocity")),
    ("How is an acid different from a base?", ("acid", "base")),
    ("difference between simple and compound interest in the second year",
     ("simple interest", "compound interest in the second year")),
])
def test_comparison_sides(query, sides):
    assert ncert.comparison_sides(query) == sides


@pytest.mark.parametrize("query", [
    "What is the difference between 45 and 18?",        # a sum
    "compare 3/4 and 2/3",                               # an exercise
    "how does heat reach us from the sun",
    "explain sea breeze",
])
def test_not_a_comparison(query):
    assert ncert.comparison_sides(query) is None


def test_comparison_passage_keeps_one_part_per_side():
    passage = ncert.comparison_passage([SEA, LAND])
    assert passage["passage_id"] == "p-sea" and [s["passage_id"] for s in passage["sides"]] == ["p-sea", "p-land"]
    assert "### Sea breeze" in passage["content"] and "### Land breeze" in passage["content"]
    assert "cool air from the sea" in passage["content"] and "air from the land" in passage["content"]


def test_a_shared_passage_is_used_once():
    assert ncert.comparison_passage([SEA, SEA]) is SEA


@pytest.fixture
def lesson(ncert_client, monkeypatch):
    """A v1 session in Class 7 science whose search answers by query; records what was searched and sent."""
    seen = {"queries": [], "evidence": []}

    def rank(query, scope, limit=5, **kwargs):
        seen["queries"].append(query)
        score = seen.get("score", 0.7)
        if query.startswith("sea breeze"):
            return [{**SEA, "score": score}]
        if query.startswith("land breeze"):
            return [{**LAND, "score": score}]
        return [{**SEA, "score": 0.7}]                  # the whole question finds one side only

    def hosted(question, context, evidence, mode, system=None):
        seen["evidence"].append(evidence)
        return "In the day the sea breeze blows in; at night the land breeze blows out. Which way does it blow at noon?"
    monkeypatch.setattr(ncert, "rank", rank)
    monkeypatch.setattr(ncert, "cited_passage", lambda chapter, pid: {"p-sea": SEA, "p-land": LAND}.get(pid))
    monkeypatch.setattr(ncert, "topic_passage", lambda chapter, heading: SEA)
    monkeypatch.setattr(socratic, "_hosted", hosted)
    created = ncert_client.post("/sessions", json={"learner_id": "compare-test", "course_id": "ncert",
                                                   "grade": 7, "subject": "science"})
    path = f"/sessions/{created.json()['session_id']}/messages"
    seen["say"] = lambda text: ncert_client.post(path, json={"text": text}).json()
    return seen


def test_each_side_is_searched_and_both_reach_the_model(lesson):
    reply = lesson["say"]("What is the difference between sea breeze and land breeze?")
    assert reply["action"] == "explain" and reply["resource"]["passage_id"] == "p-sea"
    assert lesson["queries"][:2] == ["sea breeze", "land breeze"]
    assert "cool air from the sea" in lesson["evidence"][-1] and "air from the land" in lesson["evidence"][-1]


def test_a_follow_up_keeps_both_sides(lesson):
    lesson["say"]("What is the difference between sea breeze and land breeze?")
    searched = len(lesson["queries"])
    lesson["say"]("Why does the sea breeze only blow during the day?")    # names the topic: a follow-up
    assert len(lesson["evidence"]) == 2 and len(lesson["queries"]) == searched   # reopened, not searched again
    assert "cool air from the sea" in lesson["evidence"][-1] and "air from the land" in lesson["evidence"][-1]


def test_a_weak_side_falls_back_to_the_whole_question(lesson):
    lesson["score"] = 0.5                                # below what band() opens in a known class
    lesson["say"]("What is the difference between sea breeze and land breeze?")
    assert "air from the land" not in lesson["evidence"][-1]
    assert lesson["queries"][-1] == "What is the difference between sea breeze and land breeze?"
