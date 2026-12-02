"""Find the solution sections bundled into the NCERT chapter PDFs, so the tutor never teaches from answer pages.

The Class 6-8 maths chapter PDFs (fegp1, gegp1, hegp1) end with a solutions section ("CHAPTER 7 — SOLUTIONS",
"Q1. ... Ans. ..."). The release's answer_risk flag and the heading filter in ncert._ELIGIBLE miss most of it: its
headings repeat the chapter title, and many of its rows ("b. 23/3 c. 85/9 ...") carry no answer marker at all.

Rule, per chapter: a page is solution-like when a row on it has an answer marker ("Ans.", "Answer:"), a "Page No. N"
reference to the textbook, or a SOLUTION heading. The section starts at the earliest solution-like page from which
at least 60% of the pages to the end of the chapter are solution-like (and at least 3 pages are), and runs to the end.
Every row from that page on is listed. Scattered markers do not form a section: the Class 9 science book's worked
examples ("**Answer:** Using Eq. (7.8) ...") are textbook teaching and stay. OVERRIDES adds sections the rule misses
(checked by eye).

    python eval/ncert/find_answer_pages.py            # from backend/; reads the corpus (read-only), writes the list

Writes app/services/ncert_answer_pages.json: the release, each section and its passage ids. No passage text.
Rerun it for every new corpus release; ncert.py ignores a list made for another release.
"""
import json
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy import text  # noqa: E402

from app.db import engine  # noqa: E402   (app.db loads backend/.env)
from app.services import ncert  # noqa: E402

OUT = Path(__file__).resolve().parents[2] / "app" / "services" / "ncert_answer_pages.json"
MIN_SHARE, MIN_PAGES = 0.6, 3
# (book_code, chapter) -> first page of a solutions section the rule misses. hegp1 ch4: the answers from page 31
# ("QUADRILATERALS", "Page No. 94") are mostly constructions without an answer marker.
OVERRIDES = {("hegp1", 4): 31}

_ANSWER = re.compile(r"(?:^|[\s*])Ans(?:wer)?s?\s*[.:)]")
_PAGE_REF = re.compile(r"Page\s*No\.?\s*[-–]?\s*\d+", re.I)
_SOLUTION_HEADING = re.compile(r"SOLUTION", re.I)
_ROWS = text("""SELECT passage_id, book_code, chapter, physical_page, heading, content
                FROM ncert_research.passages WHERE release_id = :release AND review_status = 'approved'""")


def solution_like(row: dict) -> bool:
    return bool(_ANSWER.search(row["content"]) or _PAGE_REF.search(row["content"]) or _PAGE_REF.search(row["heading"])
                or _SOLUTION_HEADING.search(row["heading"]))


def section_start(rows: list[dict]) -> int | None:
    """The first page of the chapter's solutions section, or None when it has none."""
    last = max(r["physical_page"] for r in rows)
    pages = sorted({r["physical_page"] for r in rows if solution_like(r)})
    for page in pages:
        after = [p for p in pages if p >= page]
        if len(after) >= MIN_PAGES and len(after) >= MIN_SHARE * (last - page + 1):
            return page
    return None


def find(rows: list[dict]) -> list[dict]:
    chapters = defaultdict(list)
    for row in rows:
        chapters[(row["book_code"], row["chapter"])].append(row)
    sections = []
    for key in sorted(chapters):
        found = chapters[key]
        start = OVERRIDES.get(key) or section_start(found)
        if start is None:
            continue
        ids = sorted(r["passage_id"] for r in found if r["physical_page"] >= start)
        sections.append({"book_code": key[0], "chapter": key[1], "from_page": start,
                         "to_page": max(r["physical_page"] for r in found), "rule": "override" if key in OVERRIDES
                         else "rule", "rows": len(ids), "passage_ids": ids})
    return sections


def main() -> None:
    with engine.begin() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        rows = [dict(r) for r in conn.execute(_ROWS, {"release": ncert.RELEASE}).mappings()]
    sections = find(rows)
    OUT.write_text(json.dumps({
        "release": ncert.RELEASE, "made": date.today().isoformat(), "made_by": "eval/ncert/find_answer_pages.py",
        "rows": sum(s["rows"] for s in sections), "sections": sections,
    }, indent=1) + "\n", encoding="utf-8")
    print(f"{len(sections)} solution sections, {sum(s['rows'] for s in sections)} rows -> {OUT}")
    for s in sections:
        print(f"  {s['book_code']} ch{s['chapter']}: pages {s['from_page']}-{s['to_page']}, {s['rows']} rows ({s['rule']})")


if __name__ == "__main__":
    main()
