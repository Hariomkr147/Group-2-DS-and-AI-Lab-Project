"""Solution sections bundled into the chapter PDFs: found by eval/ncert/find_answer_pages.py, excluded by ncert."""
import json

from app.services import ncert
from eval.ncert import find_answer_pages as finder


def _row(page, content, heading="Fractions", book="fegp1", chapter=7):
    return {"passage_id": f"{book}-{chapter}-{page}-{abs(hash(content)) % 10**6}", "book_code": book,
            "chapter": chapter, "physical_page": page, "heading": heading, "content": content}


def _chapter(answer_pages, last=20, book="fegp1", chapter=7):
    rows = [_row(p, "A fraction names a part of a whole. " * 3, book=book, chapter=chapter) for p in range(1, last + 1)]
    rows += [_row(p, "**Q1. Write 9/2 as a mixed number.** Ans. 4 1/2", book=book, chapter=chapter)
             for p in answer_pages]
    return rows


def test_a_run_of_answer_pages_to_the_end_is_a_section_and_takes_every_row_from_its_start():
    rows = _chapter([15, 16, 18, 19, 20])            # 5 of the 6 pages from 15 on: 83%
    assert finder.section_start(rows) == 15
    (section,) = finder.find(rows)
    assert section["from_page"] == 15 and section["rows"] == 6 + 5   # unmarked tail rows too ("b. 23/3 c. 85/9")


def test_scattered_worked_examples_are_not_a_section():
    rows = _chapter([4, 11, 17], book="iesc1", chapter=7)  # "**Answer:**" worked examples through a science chapter
    assert finder.section_start(rows) is None and finder.find(rows) == []


def test_solution_like_signals():
    assert finder.solution_like(_row(1, "x **Ans:** 3/10"))
    assert finder.solution_like(_row(1, "**Answer:** Using Eq. (7.8)"))
    assert finder.solution_like(_row(1, "## Page No. 112 Take a square sheet"))
    assert finder.solution_like(_row(1, "text", heading="CHAPTER 7 — SOLUTIONS"))
    assert not finder.solution_like(_row(1, "This means. Answer the questions below. Transfer of heat."))


def test_ncert_ignores_a_list_made_for_another_release(tmp_path, monkeypatch):
    listed = {"release": "older-release", "sections": [{"passage_ids": ["a", "b"]}]}
    (tmp_path / "ncert_answer_pages.json").write_text(json.dumps(listed), encoding="utf-8")
    monkeypatch.setattr(ncert, "__file__", str(tmp_path / "ncert.py"))
    assert ncert._answer_pages() == []
    listed["release"] = ncert.RELEASE
    (tmp_path / "ncert_answer_pages.json").write_text(json.dumps(listed), encoding="utf-8")
    assert ncert._answer_pages() == ["a", "b"]


def test_the_shipped_list_matches_the_release_and_holds_the_calibration_rows():
    assert ncert.ANSWER_PAGES, "ncert_answer_pages.json is missing or for another release"
    assert {"1cbb85c54785d746cb55588b", "ae53fca674d421a7c4c5f6d4"} <= set(ncert.ANSWER_PAGES)


def test_queries_bind_the_list(monkeypatch):
    seen = {}
    monkeypatch.setenv("NCERT_ENABLED", "1")

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, statement, params=None):
            if params:
                seen.update(params)

            class Result:
                def mappings(self):
                    return []
            return Result()
    monkeypatch.setattr(ncert.engine, "begin", lambda: Conn())
    ncert.cited_passage({}, "x")
    assert seen["answer_pages"] == ncert.ANSWER_PAGES
    assert "answer-page ids" in ncert._runnable_sql(ncert._BY_ID, {}, passage_id="x")   # logging still works
