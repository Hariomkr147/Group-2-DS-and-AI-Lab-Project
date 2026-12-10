"""PATCH /sessions/{id}/scope: the learner changes where an NCERT session searches, keeping the chat."""
import pytest

from app.services import ncert

CHAPTER = {"grade": 10, "subject": "maths", "book_code": "jemh1", "chapter": 1}
EMPTY = {"grade": None, "subject": None, "book_code": None, "chapter": None}


@pytest.fixture
def session_id(ncert_client):
    response = ncert_client.post("/sessions", json={"course_id": "ncert", "chapter": CHAPTER})
    assert response.status_code == 201
    assert response.json()["scope"] == CHAPTER
    return response.json()["session_id"]


def test_tags_come_off_right_to_left(ncert_client, session_id):
    path = f"/sessions/{session_id}/scope"
    for scope in ({"grade": 10, "subject": "maths"}, {"grade": 10}, {}):
        response = ncert_client.patch(path, json=scope)
        assert response.status_code == 200, response.text
        assert response.json() == {**EMPTY, **scope}
        assert ncert_client.get(f"/sessions/{session_id}").json()["scope"] == {**EMPTY, **scope}


@pytest.mark.parametrize("scope", [
    {**CHAPTER, "chapter": 4},                                # another chapter of the same book
    {"grade": 9, "subject": "science", "book_code": "iesc1", "chapter": 2},
    {"grade": 7, "subject": "maths"},
])
def test_another_scope_is_set_on_the_same_chat(ncert_client, session_id, scope):
    path = f"/sessions/{session_id}/scope"
    assert ncert_client.patch(path, json={}).status_code == 200      # widened first, then set again
    assert ncert_client.patch(path, json=scope).status_code == 200
    assert ncert_client.get(f"/sessions/{session_id}").json()["scope"] == {**EMPTY, **scope}


@pytest.mark.parametrize("scope", [
    {"grade": 10, "book_code": "jemh1", "chapter": 1},        # a chapter without its subject
    {"grade": 10, "subject": "maths", "chapter": 1},          # a chapter without its book
    {"grade": 10, "subject": "maths", "book_code": "jemh1"},  # a book without its chapter
    {"grade": 9, "subject": "maths", "book_code": "jemh1", "chapter": 1},       # the book is Class 10's
    {"grade": 10, "subject": "science", "book_code": "jemh1", "chapter": 1},    # the book is maths
    {"grade": 10, "subject": "maths", "book_code": "xyz", "chapter": 1},
])
def test_an_inconsistent_scope_is_refused(ncert_client, session_id, scope):
    assert ncert_client.patch(f"/sessions/{session_id}/scope", json=scope).status_code == 422
    assert ncert_client.get(f"/sessions/{session_id}").json()["scope"] == CHAPTER


def test_a_class_and_subject_session_shows_its_scope(ncert_client):
    response = ncert_client.post("/sessions", json={"course_id": "ncert", "grade": 8, "subject": "science"})
    assert response.json()["scope"] == {**EMPTY, "grade": 8, "subject": "science"}


@pytest.mark.parametrize("code, owner", [("jemh1", (10, "maths")), ("fecu1", (6, "science")),
                                         ("hegp2", (8, "maths")), ("iesc1", (9, "science")), ("kemh1", None),
                                         ("jexx1", None), ("je", None)])
def test_book_of(code, owner):
    assert ncert.book_of(code) == owner
