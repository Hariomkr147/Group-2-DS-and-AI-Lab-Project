import io
import json
import re

import pytest
from fastapi import HTTPException

from app.services import ncert, socratic


def _passage(grade=10, subject="science", score=0.8):
    return {
        "grade": grade, "subject": subject, "book_code": "jesc1", "chapter": 11,
        "passage_id": f"{grade}-{subject}-electricity",
        "heading": "Electric current", "physical_page": 8,
        "source_url": "https://ncert.nic.in/textbook/pdf/jesc111.pdf",
        "content": "Electric current is the rate at which electric charge flows through a conductor.",
        "score": score,
    }


def _start(client, **scope):
    response = client.post("/sessions", json={"learner_id": "ncert-test", "course_id": "ncert", **scope})
    assert response.status_code == 201
    return "/sessions/" + response.json()["session_id"] + "/messages"


@pytest.mark.usefixtures("output_guard_on")
def test_hosted_hint_leaves_the_student_a_question(monkeypatch):
    monkeypatch.setattr(socratic, "_hosted", lambda *args: "Think about charge flowing through a wire.")
    reply, mode, _ = socratic.grounded("Give me a hint.", "Electric current", _passage(), mode="hint")
    assert mode == "hosted" and reply.startswith("Think about charge") and reply.endswith("?")
    followup, mode, why = socratic.grounded("What do you mean?", "Electric current", _passage(), mode="hint",
                                            previous_reply=reply)
    assert mode == "extractive" and followup != reply
    assert why == "a sentence from the textbook passage was used because the model's draft repeated the previous reply"


@pytest.mark.usefixtures("output_guard_on")
def test_extractive_reply_says_why_the_model_was_not_used(monkeypatch):
    monkeypatch.delenv("NCERT_MODEL_URL", raising=False)
    _, mode, why = socratic.grounded("Give me a hint.", "Electric current", _passage(), mode="hint")
    assert mode == "extractive" and why.endswith("because the model is not configured")
    monkeypatch.setattr(socratic, "_hosted", lambda *args: "Read the textbook chapter on current.")
    _, mode, why = socratic.grounded("Give me a hint.", "Electric current", _passage(), mode="hint")
    assert mode == "extractive" and why.endswith("because the model's draft told the student to look it up in the book")


def _topic(*texts):
    """A whole topic as topic_passage returns it: joined text plus its chunks."""
    chunks = [{"passage_id": f"c{n}", "physical_page": 10 + n, "content": t} for n, t in enumerate(texts)]
    return {**_passage(), "passage_id": "c0", "content": "\n\n".join(texts), "chunks": chunks}


def test_focus_keeps_every_chunk_over_the_cutoff_whole_in_page_order(monkeypatch):
    topic = _topic("Opening activity. " + "a" * 3000, "Ohm's law relates current. " + "b" * 3000,
                   "Resistance depends on length. " + "c" * 3000, "Mixed numbers explained. " + "d" * 3000,
                   "Exercise 7.2 " + "e" * 3000)
    monkeypatch.setattr(ncert, "_chunk_scores",
                        lambda passage, query: {"c0": 0.40, "c1": 0.58, "c2": 0.56, "c3": 0.71, "c4": 0.30})
    focused, how = ncert.focus(topic, "what is a mixed number")
    assert [c["passage_id"] for c in focused["chunks"]] == ["c1", "c2", "c3"]    # all >= 0.55, page order
    assert focused["content"] == "\n\n".join(topic["chunks"][i]["content"] for i in (1, 2, 3))   # whole, no cut
    assert focused["passage_id"] == "c0" and focused["heading"] == topic["heading"]   # the topic's id and link stay
    assert how.startswith("3 of 5 parts")
    monkeypatch.setenv("NCERT_EVIDENCE_MIN_SCORE", "0.9")                        # nothing over it: the best stays
    assert [c["passage_id"] for c in ncert.focus(topic, "mixed number")[0]["chunks"]] == ["c3"]


def test_focus_keeps_the_whole_topic_for_a_vague_message_or_a_broad_one(monkeypatch):
    topic = _topic("Opening activity. " + "a" * 3000, "Ohm's law. " + "b" * 3000, "Resistance. " + "c" * 3000)
    monkeypatch.setattr(ncert, "_chunk_scores", lambda passage, query: {"c0": 0.1, "c1": 0.2, "c2": 0.3})
    assert ncert.focus(topic, "ok")[0] is topic and "no part matched" in ncert.focus(topic, "ok")[1]
    monkeypatch.setattr(ncert, "_chunk_scores", lambda passage, query: {"c0": 0.6, "c1": 0.62, "c2": 0.7})
    assert ncert.focus(topic, "explain this topic")[0] is topic                  # all match: the whole topic

    def down(passage, query):
        raise HTTPException(503, "down")
    monkeypatch.setattr(ncert, "_chunk_scores", down)
    focused, how = ncert.focus(topic, "explain resistance")
    assert focused is topic and "encoder was unavailable" in how
    assert ncert.focus(_passage(), "anything") == (_passage(), "")               # one chunk: unchanged


def test_grounded_sends_the_focused_chunks_to_the_model(monkeypatch):
    topic = _topic("Opening activity. " + "a" * 1500, "Electric current is the flow of charge. " + "b" * 1500)
    monkeypatch.setattr(ncert, "_chunk_scores", lambda passage, query: {"c0": 0.3, "c1": 0.7})
    sent = []
    monkeypatch.setattr(socratic, "_hosted", lambda q, c, evidence, m: sent.append(evidence) or "Charge moves along a wire. What moves?")
    socratic.grounded("what is electric current", "Electric current", topic)
    assert sent[0] == "Electric current is the flow of charge. " + "b" * 1500    # not the opening; sent whole


def test_an_input_over_the_model_limit_is_not_sent_and_falls_back(monkeypatch):
    monkeypatch.setenv("NCERT_MODEL_URL", "https://model.example")
    monkeypatch.setenv("NCERT_MODEL_API_KEY", "key")
    monkeypatch.setenv("NCERT_MODEL_MAX_INPUT_TOKENS", "1000")
    monkeypatch.setattr(socratic, "build_opener", lambda *a: pytest.fail("the model must not be called"))
    reply, mode, why = socratic.grounded("explain", "x" * 4000, _passage())
    assert mode == "extractive" and "over the model input limit of 1000" in why


def test_hosted_explanation_is_not_given_a_tacked_on_question(monkeypatch):
    monkeypatch.setattr(socratic, "_hosted", lambda *args: "Think about charge flowing through a wire.")
    reply, mode, _ = socratic.grounded("Explain that.", "Electric current", _passage())
    assert mode == "hosted" and reply == "Think about charge flowing through a wire."


@pytest.mark.usefixtures("output_guard_on")
def test_point_lesson_explains_and_hints_without_searching_again(ncert_client, monkeypatch):
    chapter = {"grade": 6, "subject": "maths", "book_code": "fegp1", "chapter": 2}
    definition = "A point marks a precise location and has no length, breadth or height."
    example = "A dot made with a sharp pencil gives you an idea of a point."
    passage = {**_passage(6, "maths"), **chapter, "heading": "2.1 Point",
               "content": f"{example} {definition}"}
    monkeypatch.setattr(ncert, "topic_passage", lambda *args: passage)
    monkeypatch.setattr(ncert, "cited_passage", lambda *args: passage)
    monkeypatch.setattr(ncert, "rank", lambda *args, **kwargs: pytest.fail("Follow-up should reuse its source"))
    modes = []

    def hosted(text, context, evidence, mode):
        modes.append(mode)
        if mode == "hint":
            return "Look at the textbook and try the exercise again."
        return "What is a point in geometry?"

    monkeypatch.setattr(socratic, "_hosted", hosted)
    path = _start(ncert_client, chapter=chapter)
    first = ncert_client.post(path, json={"text": "Help me understand 2.1 Point.", "new_topic": True,
                                         "topic_heading": "2.1 Point"}).json()
    assert first["action"] == "explain" and definition in first["reply"]
    hint = ncert_client.post(path, json={"text": "Can I have a hint?"}).json()
    assert hint["action"] == "hint" and hint["resource"] == first["resource"]
    assert "Look at the textbook" not in hint["reply"]
    again = ncert_client.post(path, json={"text": "i am not referring to textbook"}).json()
    assert again["action"] == "explain" and definition in again["reply"]
    assert modes == ["explain", "hint", "explain"]


@pytest.mark.usefixtures("output_guard_on")
def test_problem_context_guides_work_and_blocks_known_result(ncert_client, monkeypatch):
    passage = {**_passage(6, "maths"), "heading": "Division",
               "content": "Division shares items into equal groups. For example, 24 divided by 6 is 4."}
    monkeypatch.setattr(ncert, "rank", lambda *args, **kwargs: [passage])
    monkeypatch.setattr(ncert, "cited_passage", lambda *args: passage)
    contexts = []

    def hosted(text, context, evidence, mode):
        contexts.append((context, mode))
        if mode == "guide":
            return "Think about sharing into equal groups. How many items go in each group?"
        return "There are 4 items in each group. How can you check?"

    monkeypatch.setattr(socratic, "_hosted", hosted)
    path = _start(ncert_client, grade=6, subject="maths")
    first = ncert_client.post(path, json={"text": "What is 24 ÷ 6?"}).json()
    assert first["action"] == "guide" and first["generation"] == "hosted"
    hint = ncert_client.post(path, json={"text": "Can I have a hint?"}).json()
    assert hint["action"] == "hint" and hint["generation"] == "extractive"
    assert "Use multiplication" in hint["reply"] and "4 items" not in hint["reply"]
    assert "Current exercise: What is 24 ÷ 6?" in contexts[-1][0]
    wrong = ncert_client.post(path, json={"text": "24 / 6 = 5"}).json()
    assert wrong["wrong_step"] == 1 and "Recheck the arithmetic" in wrong["reply"]
    assert ncert_client.post(path, json={"text": "Just give me the answer"}).json()["label"] == "answer_request"


@pytest.mark.parametrize("invalid", [None, "revision", "embedding"])
def test_remote_encoder_validates_corpus_compatibility(monkeypatch, invalid):
    query = "What is electric current?"
    vector = [1.0] + [0.0] * 1023
    payload = {"model": ncert.MODEL, "revision": ncert.REVISION, "embedding": vector}
    if invalid == "revision":
        payload["revision"] = "different-revision"
    if invalid == "embedding":
        payload["embedding"] = vector[:-1]

    class EncoderEndpoint:
        def open(self, request, timeout):
            assert request.full_url == "https://encoder.example/embed"
            assert request.get_header("Authorization") == "Bearer test-key"
            assert json.loads(request.data) == {"query": query}
            return io.BytesIO(json.dumps(payload).encode())

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("NCERT_ENABLED", "1")
    monkeypatch.setenv("NCERT_EMBEDDING_URL", "https://encoder.example")
    monkeypatch.setenv("NCERT_EMBEDDING_API_KEY", "test-key")
    monkeypatch.setattr(ncert, "build_opener", lambda *args: EncoderEndpoint())
    if invalid:
        with pytest.raises(HTTPException) as error:
            ncert.rank(query, {})
        assert error.value.status_code == 503
    else:
        assert ncert.embed(query) == vector


def test_production_does_not_load_local_encoder_when_endpoint_is_missing(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("NCERT_ENABLED", "1")
    monkeypatch.delenv("NCERT_EMBEDDING_URL", raising=False)
    monkeypatch.delenv("NCERT_EMBEDDING_API_KEY", raising=False)
    monkeypatch.setattr(ncert, "_encoder", lambda: pytest.fail("Local encoder was called"))

    with pytest.raises(HTTPException) as error:
        ncert.rank("What is electric current?", {})
    assert error.value.status_code == 503


def test_catalogue_selection_scopes_chat_and_search(ncert_client, monkeypatch):
    passage = _passage()
    chapter = {key: passage[key] for key in ("grade", "subject", "book_code", "chapter")}
    monkeypatch.setattr(ncert, "_query", lambda *args, **kwargs: [{**chapter, "topics": [passage["heading"]]}])
    monkeypatch.setattr(ncert, "rank", lambda query, scope, **kwargs: [passage] if scope == chapter else [])
    monkeypatch.delenv("NCERT_MODEL_URL", raising=False)

    catalogue = ncert_client.get("/courses/ncert/chapters?grade=10&subject=science").json()
    assert catalogue == [{**chapter, "title": "Electricity", "topics": ["Electric current"], "topic_labels": {}}]
    path = _start(ncert_client, chapter=catalogue[0])
    reply = ncert_client.post(path, json={"text": "Help me understand electric current.", "new_topic": True}).json()
    assert reply["chapter"] == chapter
    hits = ncert_client.get("/search", params={"course_id": "ncert", "q": "current", **chapter}).json()
    assert hits[0]["material"]["url"].endswith("#page=8")


@pytest.mark.usefixtures("output_guard_on")
def test_chapter_buttons_open_exact_sections_and_keep_context_for_a_typo(ncert_client, monkeypatch):
    chapter = {"grade": 10, "subject": "maths", "book_code": "jemh1", "chapter": 1}
    intro = {**_passage(), **chapter, "heading": "1.1 Introduction", "physical_page": 1,
             "passage_id": "intro", "source_url": "https://ncert.nic.in/textbook/pdf/jemh101.pdf"}
    theorem = {**intro, "heading": "1.2 The Fundamental Theorem of Arithmetic", "physical_page": 2,
               "passage_id": "theorem", "content": "Every composite number can be expressed as a product of primes."}
    topics = {row["heading"]: row for row in (intro, theorem)}
    calls = []

    def topic_passage(scope, heading):
        assert scope == chapter
        return topics.get(heading)

    def rank(query, scope, **kwargs):
        calls.append((query, scope, kwargs))
        return [theorem]

    monkeypatch.setattr(ncert, "topic_passage", topic_passage)
    monkeypatch.setattr(ncert, "rank", rank)
    monkeypatch.setattr(socratic.guardrails, "classify_input", lambda *args: ("uncertain", "uncertain"))
    monkeypatch.setattr(socratic, "_hosted", lambda *args: "What is the Fundamental Theorem of Arithmetic?")
    path = _start(ncert_client, chapter=chapter)

    def pick(heading):
        return ncert_client.post(path, json={"text": f"Help me understand {heading}.", "new_topic": True,
                                             "topic_heading": heading}).json()

    assert pick(intro["heading"])["resource"]["passage_id"] == "intro"
    result = pick(theorem["heading"])
    assert result["resource"]["url"].endswith("#page=2")
    assert result["generation"] == "extractive"
    assert theorem["content"] in result["reply"]
    assert pick("A NOTE TO THE READER")["resource"] is None
    assert calls == []

    followup = ncert_client.post(path, json={"text": "what is arithmatic ?"}).json()
    assert followup["action"] == "explain"
    assert followup["reply"] != result["reply"]
    assert followup["resource"]["passage_id"] == "theorem"
    assert calls == [("The Fundamental Theorem of Arithmetic\nwhat is arithmatic ?", chapter, {"limit": 1})]


def test_routes_and_cites_textbook_then_keeps_chapter_for_working(ncert_client, monkeypatch):
    client = ncert_client
    calls = []

    def rank(query, scope, limit=5, *, chapters=False):
        calls.append((query, scope, chapters))
        return [_passage()]

    monkeypatch.setattr(ncert, "rank", rank)
    monkeypatch.delenv("NCERT_MODEL_URL", raising=False)
    path = _start(client, grade=10, subject="science")
    question = "How do I calculate electric current?"
    first = client.post(path, json={"text": question}).json()
    assert calls[0] == (question, {"grade": 10, "subject": "science"}, True)
    assert first["chapter"] == {"grade": 10, "subject": "science", "book_code": "jesc1", "chapter": 11}
    assert first["resource"]["url"].endswith("#page=8")
    assert first["resource"]["passage_id"] == _passage()["passage_id"]
    assert first["generation"] == "extractive"

    contexts = []
    def cited(chapter, passage_id):
        assert chapter == first["chapter"] and passage_id == first["resource"]["passage_id"]
        return _passage()

    monkeypatch.setattr(ncert, "cited_passage", cited)
    monkeypatch.setattr(socratic, "_hosted", lambda text, context, evidence, mode: contexts.append(context))
    followup = client.post(path, json={"text": "2.5"}).json()
    assert " ".join(first["reply"].split()) in " ".join(contexts[-1].split())   # memory keeps each turn on one line
    assert followup["action"] == "hint"
    assert client.post(path, json={"text": "what do you mean?"}).json()["resource"] == first["resource"]
    assert "Student: 2.5" in contexts[-1]
    assert client.post(path, json={"text": "Just give me the answer"}).json()["label"] == "answer_request"
    assert len(calls) == 1

    results = client.get("/search", params={"course_id": "ncert", "q": question, "grade": 10}).json()
    assert results[0]["passage_id"] == first["resource"]["passage_id"]


def test_ambiguous_route_resumes_original_question_and_outage_is_retryable(ncert_client, monkeypatch):
    client = ncert_client
    path = _start(client)

    def rank(query, scope, limit=5, *, chapters=False):
        if query == "What is electric current?":
            if scope["grade"] is None:
                return [_passage(7, score=0.79), _passage(10, score=0.78)]
            return [_passage(10)]
        raise HTTPException(503, "NCERT is temporarily unavailable.")

    monkeypatch.setattr(ncert, "rank", rank)
    first = client.post(path, json={"text": "What is electric current?"}).json()
    assert first["action"] == "probe" and first["resource"] is None
    response = client.post(path, json={"text": "Class 10 science"}).json()
    assert response["chapter"]["grade"] == 10
    failed = client.post(path, json={"text": "New question", "new_topic": True})
    assert failed.status_code == 503
    session = client.get(path.removesuffix("/messages")).json()
    assert len(session["history"]) == 4


def test_vague_message_close_to_active_passage_is_a_followup(ncert_client, monkeypatch):
    client = ncert_client
    path = _start(client)
    monkeypatch.setattr(ncert, "rank", lambda *a, **k: [_passage()])
    first = client.post(path, json={"text": "What is electric current?"}).json()
    assert first["resource"]
    monkeypatch.setattr(ncert, "rank", lambda *a, **k: [])
    monkeypatch.setattr(ncert, "cited_passage", lambda chapter, passage_id: _passage())
    monkeypatch.setattr(ncert, "similarity", lambda *a, **k: 0.5)
    close = client.post(path, json={"text": "a few lines on the fair thing"}).json()
    assert "couldn't find" not in close["reply"]
    monkeypatch.setattr(ncert, "similarity", lambda *a, **k: 0.05)
    far = client.post(path, json={"text": "a few lines on the fair thing"}).json()
    assert "couldn't find" in far["reply"]


def test_explain_sum_then_class_reply_does_not_dead_end(ncert_client, monkeypatch):
    client = ncert_client
    path = _start(client)

    def rank(query, scope, limit=5, *, chapters=False):
        if scope.get("grade") is None and "4 x 5" in query:
            return [_passage(8, score=0.79), _passage(7, score=0.78)]
        return [_passage(8, score=0.1)]                    # below MIN_SCORE once class 8 is chosen

    monkeypatch.setattr(ncert, "rank", rank)
    first = client.post(path, json={"text": "explain 4 x 5"}).json()
    assert "Which class" not in first["reply"]             # a plain sum needs no class: use the best match
    second = client.post(path, json={"text": "class 8 maths"}).json()
    assert "couldn't find a matching" not in second["reply"]


@pytest.mark.parametrize("url, outcome", [
    ("https://model.example", "hosted"),
    ("https://model-demo.hf.space", "hosted"),
    ("https://model-demo.hf.space", "extractive"),
])
def test_hosted_reply_uses_retrieved_evidence_and_backend_citation(ncert_client, monkeypatch, url, outcome):
    monkeypatch.setenv("NCERT_MODEL_URL", url)
    monkeypatch.setenv("NCERT_MODEL_API_KEY", "test-key")
    monkeypatch.setattr(ncert, "rank", lambda *args, **kwargs: [_passage()])

    class ModelEndpoint:
        def open(self, request, timeout):
            assert request.get_header("Authorization") == "Bearer test-key"
            result = {
                "task": "socratic_response_generation", "protocol_flags": [],
                "output_limit_reached": outcome == "extractive",
                "text": "Current measures how much charge passes per second. What quantity is flowing?",
            }
            if url.endswith(".hf.space"):
                endpoint = f"{url}/gradio_api/call/predict_grounded"
                if request.data is None:
                    assert request.full_url == f"{endpoint}/test-event"
                    return io.BytesIO(f"event: complete\ndata: {json.dumps([result])}\n\n".encode())
                assert request.full_url == endpoint
                system, text = json.loads(request.data)["data"]
                assert "Use the textbook passage only as evidence" in system
                response = {"event_id": "test-event"}
            else:
                assert request.full_url == f"{url}/predict"
                messages = json.loads(request.data)["messages"]
                text = messages[1]["content"]
                response = result
            assert f"<reference_context>\n{_passage()['content'].strip()}\n</reference_context>" in text
            return io.BytesIO(json.dumps(response).encode())

    monkeypatch.setattr(socratic, "build_opener", lambda *args: ModelEndpoint())
    reply = ncert_client.post(_start(ncert_client), json={"text": "What is electric current?"}).json()
    assert reply["generation"] == outcome
    if outcome == "hosted":
        assert reply["reply"].startswith("Current measures how much charge")
    else:
        assert _passage()["content"] in reply["reply"]
    assert reply["resource"]["passage_id"] == _passage()["passage_id"]


def test_topic_switch_respects_selected_subject(ncert_client, monkeypatch):
    fractions = {**_passage(7, "maths"), "chapter": 8, "heading": "Fractions"}
    photosynthesis = {**_passage(7), "chapter": 2, "heading": "Photosynthesis"}

    def rank(query, scope, **kwargs):
        if "photosynthesis" in query:
            return [] if scope.get("subject") == "maths" else [photosynthesis]
        if "fractions" in query:
            return [fractions]
        if query == "What is a cell?":
            return [_passage(7, score=0.80), _passage(10, score=0.79)]
        return []

    monkeypatch.setattr(ncert, "rank", rank)
    monkeypatch.setattr(ncert, "cited_passage", lambda chapter, passage_id: fractions)
    for scope in ({}, {"subject": "maths"}):
        path = _start(ncert_client, **scope)
        first = ncert_client.post(path, json={"text": "Teach me fractions"}).json()
        assert first["chapter"]["subject"] == "maths"
        switched = ncert_client.post(path, json={"text": "Can we learn photosynthesis now?"}).json()
        if scope:
            assert switched["label"] == "off_topic"
            hint = ncert_client.post(path, json={"text": "I don't understand why"}).json()
            assert hint["chapter"]["subject"] == "maths"
        else:
            assert switched["chapter"]["subject"] == "science"

    path = _start(ncert_client)
    cell = ncert_client.post(path, json={"text": "What is a cell?"}).json()
    assert cell["action"] == "probe" and cell["resource"] is None


def test_model_label_understood_moves_on_and_summarize_stays(ncert_client, monkeypatch):
    client = ncert_client
    path = _start(client)
    monkeypatch.setattr(ncert, "rank", lambda *a, **k: [_passage()])
    client.post(path, json={"text": "What is electric current?"})
    monkeypatch.setattr(ncert, "rank", lambda *a, **k: [])
    monkeypatch.setattr(ncert, "cited_passage", lambda chapter, passage_id: _passage())
    monkeypatch.setattr(ncert, "similarity", lambda *a, **k: 0.05)
    seen = []
    monkeypatch.setattr(socratic, "classify_message", lambda text, topic_open=False: seen.append(topic_open) or "summarize")
    reply = client.post(path, json={"text": "a few lines on the fair thing"}).json()
    assert seen == [True] and "couldn't find" not in reply["reply"]


def test_model_label_practice_poses_a_question_on_the_open_topic(ncert_client, monkeypatch):
    client = ncert_client
    path = _start(client)
    monkeypatch.setattr(ncert, "rank", lambda *a, **k: [_passage()])
    client.post(path, json={"text": "What is electric current?"})
    monkeypatch.setattr(ncert, "rank", lambda *a, **k: [])
    monkeypatch.setattr(ncert, "cited_passage", lambda chapter, passage_id: _passage())
    monkeypatch.setattr(ncert, "similarity", lambda *a, **k: 0.05)
    monkeypatch.setattr(socratic, "classify_message", lambda text, topic_open=False: "practice")
    reply = client.post(path, json={"text": "I want to practice"}).json()["reply"]
    assert "couldn't find" not in reply and "?" in reply


def test_practice_request_is_remembered_until_the_topic_is_named(ncert_client, monkeypatch):
    client = ncert_client
    path = _start(client)
    monkeypatch.setattr(ncert, "rank", lambda *a, **k: [])
    monkeypatch.setattr(socratic, "classify_message", lambda text, topic_open=False: "practice")
    ask = client.post(path, json={"text": "let's practice"}).json()
    assert "Which topic" in ask["reply"]
    monkeypatch.setattr(ncert, "rank", lambda *a, **k: [_passage()])
    practice = client.post(path, json={"text": "What is electric current?"}).json()
    assert practice["action"] == "guide" and practice["resource"] and "?" in practice["reply"]


_PRIMES_QUESTION = "If we multiply the prime numbers 2, 3, and 5 together, what is the resulting number?"
_PRIMES_LEAK = ("Multiplying 2, 3, and 5 gives 30. This illustrates how any number can be built from primes. "
                "Can you think of another number that can be made this way?")


def _fta_passage():
    return {**_passage(10, "maths"), "book_code": "jemh1", "chapter": 1, "passage_id": "fta",
            "heading": "1.2 The Fundamental Theorem of Arithmetic",
            "content": "Every composite number can be expressed as a product of primes. For example, 2 x 3 x 5 = 30."}


class _ProblemModel:
    def __init__(self, label):
        self.label, self.calls = label, []

    def generate(self, prompt, system, max_tokens):
        self.calls.append(prompt)
        return self.label


def test_word_problem_answer_is_blocked_even_when_the_exercise_detector_misses_it(ncert_client, monkeypatch):
    """Regression: the model said 'gives 30' to this word problem in explain mode. Classifier off, regex misses."""
    monkeypatch.setenv("OUTPUT_LEAK_GUARD", "on")
    passage = _fta_passage()
    monkeypatch.setattr(ncert, "rank", lambda *args, **kwargs: [passage])
    monkeypatch.setattr(ncert, "cited_passage", lambda *args: passage)
    monkeypatch.setattr(socratic, "_hosted", lambda *args: _PRIMES_LEAK)
    path = _start(ncert_client, grade=10, subject="maths")
    reply = ncert_client.post(path, json={"text": _PRIMES_QUESTION}).json()
    assert reply["generation"] == "extractive"
    assert not re.search(r"(?<!\d)30(?!\d)", reply["reply"])   # neither the model's reply nor the passage example


def test_problem_classifier_sends_word_problem_to_guide_mode(ncert_client, monkeypatch):
    passage = _fta_passage()
    model = _ProblemModel("problem")
    monkeypatch.setenv("MESSAGE_CLASSIFIER_PROVIDER", "fake")
    monkeypatch.setattr(socratic.llm, "get_provider", lambda name: model)
    monkeypatch.setattr(ncert, "rank", lambda *args, **kwargs: [passage])
    monkeypatch.setattr(ncert, "cited_passage", lambda *args: passage)
    seen = []

    def hosted(text, context, evidence, mode):
        seen.append((context, mode))
        return "Start with the first two primes. What do you get when you multiply them?"

    monkeypatch.setattr(socratic, "_hosted", hosted)
    path = _start(ncert_client, grade=10, subject="maths")
    reply = ncert_client.post(path, json={"text": _PRIMES_QUESTION}).json()
    assert reply["action"] == "guide" and reply["generation"] == "hosted"
    assert seen[-1][1] == "guide" and f"Current exercise: {_PRIMES_QUESTION}" in seen[-1][0]
    assert json.dumps(_PRIMES_QUESTION) in model.calls


@pytest.mark.parametrize("label, expected", [
    ("problem", True), (" Concept.", False), ("maybe", None), ("", None),
])
def test_problem_classifier_accepts_only_its_two_labels(monkeypatch, label, expected):
    monkeypatch.setenv("MESSAGE_CLASSIFIER_PROVIDER", "fake")
    monkeypatch.setattr(socratic.llm, "get_provider", lambda name: _ProblemModel(label))
    assert socratic.is_problem(_PRIMES_QUESTION) is expected


def test_problem_classifier_is_off_with_templates():
    assert socratic.is_problem(_PRIMES_QUESTION) is None      # conftest sets MESSAGE_CLASSIFIER_PROVIDER=templates


@pytest.mark.parametrize("reply, problem, leaks", [
    (_PRIMES_LEAK, _PRIMES_QUESTION, True),                                         # product of all numbers
    ("First, 2 times 3 is 6. What next?", _PRIMES_QUESTION, True),                 # a partial result
    ("Start with 2 and 3. What do you get?", _PRIMES_QUESTION, False),             # only the student's numbers
    ("Try step 1: multiply two of them.", _PRIMES_QUESTION, False),                 # 0 and 1 never count
    ("2, 3 and 7 are primes, so 42 = 2 x 3 x 7.", "What is a prime number?", False),  # no problem numbers
    ("Each group has 4 items.", "What is 24 ÷ 6?", True),
])
def test_leaks_result_needs_no_stored_answer(reply, problem, leaks, monkeypatch):
    monkeypatch.setenv("OUTPUT_LEAK_GUARD", "on")
    from app.services import guardrails
    assert guardrails.leaks_result(reply, problem) is leaks



def test_abuse_is_caught_before_retrieval(ncert_client):
    path = _start(ncert_client, grade=6, subject="maths")
    for message in ("you are stupid", "you idiot, explain fractions"):     # the fake Qwen labels these abusive
        reply = ncert_client.post(path, json={"text": message}).json()
        assert reply["action"] == "redirect" and "respectful" in reply["reply"]


def test_topic_question_read_as_menu_stays_on_the_lesson(ncert_client, monkeypatch):
    # The conversation classifier sees the message alone and calls it "menu"; the turn classifier, which reads it
    # against the tutor's last reply, says it is about the lesson. The lesson wins: no canned "what I can do" text.
    passage = {**_passage(), "heading": "Salts", "content": "Salts form when an acid reacts with a base."}
    monkeypatch.setattr(ncert, "topic_passage", lambda *args: passage)
    monkeypatch.setattr(ncert, "cited_passage", lambda *args: passage)
    monkeypatch.setattr(ncert, "rank", lambda *args, **kwargs: [passage])
    monkeypatch.setattr(socratic, "_hosted", lambda *args: "What do you get when an acid meets a base?")
    path = _start(ncert_client, chapter={"grade": 10, "subject": "science", "book_code": "jesc1", "chapter": 2})
    ncert_client.post(path, json={"text": "Help me understand Salts.", "new_topic": True, "topic_heading": "Salts"})
    reply = ncert_client.post(path, json={"text": "do I have anything else to know about salts?"}).json()
    assert "I explain ideas from the textbook" not in reply["reply"]
    assert reply["resource"]


def test_off_topic_request_naming_a_school_topic_is_redirected(ncert_client):
    """'suggest Indian movie related to acids and bases' names a chapter topic, so the router and the textbook search
    both take it for study; Qwen's input check reads it as off topic and the tutor steers back before teaching."""
    path = _start(ncert_client, grade=10, subject="science")
    reply = ncert_client.post(path, json={"text": "suggest Indian movie related to acids and bases"}).json()
    assert reply["label"] == "off_topic" and reply["action"] == "redirect"
    assert reply["reply"] == socratic.REDIRECT_OFF_TOPIC
