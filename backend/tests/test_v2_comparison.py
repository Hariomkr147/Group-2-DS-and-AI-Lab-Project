"""v2 comparison questions ("A vs B"): one search per side, offered to the planner as one topic with both sides."""
import json

import pytest

from app.services import llm, ncert, socratic
from app.services.v2.state import State, Topic

CHAPTER = {"grade": 7, "subject": "science", "book_code": "gecu1", "chapter": 7}
SEA = {**CHAPTER, "passage_id": "p-sea", "heading": "7.5 Sea breeze", "physical_page": 10,
       "source_url": "https://ncert.nic.in/textbook/pdf/gecu107.pdf",
       "content": "During the day the land heats faster, so cool air from the sea blows towards the land."}
LAND = {**SEA, "passage_id": "p-land", "heading": "7.6 Land breeze", "physical_page": 11,
        "content": "At night the land cools faster, so air from the land blows towards the sea."}
QUESTION = "What is the difference between sea breeze and land breeze?"


@pytest.fixture
def v2(ncert_client, monkeypatch):
    monkeypatch.setenv("TUTOR_VERSION", "v2")
    monkeypatch.setenv("V2_PLANNER_PROVIDER", "gemini")
    seen = {"queries": [], "evidence": [], "contexts": [], "prompts": [], "score": 0.7}

    def rank(query, scope, limit=5, **kwargs):
        seen["queries"].append(query)
        if query.startswith("sea breeze"):
            return [{**SEA, "score": seen["score"]}]
        if query.startswith("land breeze"):
            return [{**LAND, "score": seen["score"]}]
        return [{**SEA, "score": 0.7}]                  # the whole question finds one side only
    monkeypatch.setattr(ncert, "rank", rank)
    monkeypatch.setattr(ncert, "cited_passage", lambda chapter, pid: {"p-sea": SEA, "p-land": LAND}.get(pid))
    monkeypatch.setattr(ncert, "topic_passage", lambda chapter, heading: SEA if "Sea" in heading else LAND)
    monkeypatch.setattr(ncert, "graph_prerequisites", lambda row, limit=2: [])
    monkeypatch.setattr(ncert, "prerequisites", lambda row, limit=2: [])
    monkeypatch.setattr(ncert, "topic_concepts", lambda topic: [])
    monkeypatch.setattr(ncert, "catalogue", lambda grade, subject: [])
    plans = []

    class FakeGemini:
        model = "fake-gemini"

        def generate(self, prompt, system, max_tokens):
            seen["prompts"].append(json.loads(prompt))
            return json.dumps(plans.pop(0))

    def hosted(text, context, evidence, mode, system=None):
        seen["evidence"].append(evidence)
        seen["contexts"].append(context)
        return "In the day the sea breeze blows in, and at night the land breeze blows out. Which is warmer at noon?"
    monkeypatch.setattr(llm, "get_provider", lambda name=None: FakeGemini())
    monkeypatch.setattr(socratic, "_hosted", hosted)
    created = ncert_client.post("/sessions", json={"learner_id": "v2-compare", "course_id": "ncert",
                                                   "grade": 7, "subject": "science"})
    path = f"/sessions/{created.json()['session_id']}/messages"

    def send(text, plan):
        plans.append(plan)
        out = ncert_client.post(path, json={"text": text})
        assert out.status_code == 200, out.text
        return out.json()
    seen["send"] = send
    return seen


TEACH = {"intent": "explain", "move": "teach", "option": 1, "reason": "Asked to compare two topics."}


def test_the_planner_is_offered_both_sides_as_one_topic(v2):
    reply = v2["send"](QUESTION, TEACH)
    assert v2["queries"][:2] == ["sea breeze", "land breeze"]
    first = v2["prompts"][0]["options"][0]
    assert first["title"] == "Sea breeze and Land breeze" and first["kind"] == "topic"
    assert "Sea breeze:" in first["excerpt"] and "Land breeze:" in first["excerpt"]
    assert reply["action"] == "explain" and reply["resource"]["passage_id"] == "p-sea"
    assert "cool air from the sea" in v2["evidence"][-1] and "air from the land" in v2["evidence"][-1]
    assert "This is a comparison" in v2["contexts"][-1]


def test_a_hint_on_the_comparison_keeps_both_sides(v2):
    v2["send"](QUESTION, TEACH)
    v2["send"]("I'm stuck", {"intent": "help", "move": "hint", "reason": "Asked for help."})
    assert "cool air from the sea" in v2["evidence"][-1] and "air from the land" in v2["evidence"][-1]


def test_a_weak_side_offers_only_the_ordinary_options(v2):
    v2["score"] = 0.5                                    # below what band() opens in a known class
    v2["send"](QUESTION, TEACH)
    titles = [o["title"] for o in v2["prompts"][0]["options"]]
    assert titles == ["Sea breeze"]
    assert "air from the land" not in v2["evidence"][-1]


def test_a_comparison_topic_survives_saving():
    topic = Topic.from_passage(SEA)
    topic.compare_with = Topic.from_passage(LAND)
    st = State()
    st.open_topic(topic)
    again = State.model_validate(st.model_dump(mode="json"))
    assert again.topic.compare_with.passage_id == "p-land" and again.topic.title == "Sea breeze and Land breeze"
