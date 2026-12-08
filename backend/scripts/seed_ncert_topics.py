"""Create public.ncert_topics and fill in a first draft: every topic heading the chapter list shows, in page order,
with a cleaned-up label and noise headings hidden (see label() and noise()).

Rows that already exist are left alone, so edits made in the database are kept and the script can be run again
after a new corpus release. --reapply rewrites label and hidden on every row from the rules below (position is
kept); it overwrites hand edits to those two columns.

    uv run python scripts/seed_ncert_topics.py [--reapply]
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.dialects.postgresql import insert  # noqa: E402

from app.db import Base, NcertTopicRow, engine  # noqa: E402
from app.services import ncert  # noqa: E402

HEADINGS = text("""
    SELECT p.book_code, p.chapter, p.heading, min(p.physical_page) AS first_page
""" + ncert._ELIGIBLE + """
    GROUP BY p.book_code, p.chapter, p.heading
    ORDER BY p.book_code, p.chapter, first_page, p.heading
""")

# Headings that are not topics: exercise items, worked-example steps, chapter title pages, captions, end-of-chapter
# boxes, question prompts and OCR debris. Boxes that are reading material (Fascinating Facts, Know a Scientist,
# What if ..., Activities) stay.
NOISE = [
    re.compile(r"^\W*\d+\s*[.)]\s"),                                              # "1. Fill in the blanks"
    re.compile(r"^\s*(chapter\s*\d*\s|h?apter\s*\d|class\s*\d+\s+\w+\s+chapter\b)(?!summary)", re.I),  # title pages
    re.compile(r"^\s*chapter\s+\d+\s*$", re.I),
    re.compile(r"^\s*(table|fig(ure)?\.?)\s*\d", re.I),                            # "Table 7.3: ...", "Figure 8.1"
    re.compile(r"^\s*(let us enhance our learning|keywords|exercises?|end-of-chapter exercises|learning further"
               r"|exploratory projects|prepare some questions based on your learnings)\b", re.I),
    re.compile(r"^\s*？"),                                                          # "？ Complete the table below."
    re.compile(r"^\s*(find|solve|complete|consider|verify|examine|write|express|represent|multiply|estimate|check"
               r"|quickly count|let us check|let us answer|construct the|notice|explore if)\b.*\s.*\s.*\s", re.I),
    re.compile(r"^\s*(step|method|case|criterion|pattern|group)\s*\d+\s*:?\s*$", re.I),  # bare step labels
    re.compile(r"^C[wmauo]{6,}$"),                                                 # OCR debris: "Cwmwwmmmwa"
]
FRAGMENTS = {
    "Are", "Now,", "Now", "Our", "Mosco", "Column II", "Item", "resources used", "Example:", "Hint:", "Note",
    "A Note", "Remarks", "Remarks :", "Remarks:", "A numeral", "Examples", "P:Phosphate", "z Non-communicable",
    "Safety firstSa", "Safety firstS", "Safety first", "Precautions", "Caution", "House", "Game", "Think", "Think!",
    "Explore", "嶽 Explore", "SCIENCE", "weighing balance", "Activity Steps", "Reflection Steps", "Objective",
    "Gameplay", "MACHINE-2", "Dear Young Scientists,", "Alternative Solution :", "Finding the product:",
    "1 (product of denominators).", "eukaryotes with a cell wall", "Day 15 – 28:", "Example: + 4 – (–6).",
    "Repeat the first or second part of Activity 4.6.", "The seven highest peaks on the seven continents.",
    "Now, try to get the full curve.", "C Wrong measurements are worse than no measurements at all.",
    "Caution Handle burning paper carefully.", "Unlabelled protractor", "Labelled protractor",
    "(b) Smallest even number", "(v) Ribcage", "(ii) During 5 s to 10 s:", "(iii) During 10 s to 15 s:",
    "(iii) Here,", "(iv) Here,", "Find BY.", "A NOTETOTHE READER",
}
RELABEL = {"D IVE EEPER": "Dive Deeper", "Ever heard oEver heard of ...": "Ever heard of ...",
           "uIT's PUZZLE TIME!": "Puzzle Time!", "1.1 CHEMICAL EQUA TIONS": "Chemical Equations",
           "11.7 HEA TING EFFECT OF ELECTRIC CURRENT": "Heating Effect of Electric Current"}
NUMBER = re.compile(r"^\s*\d+(\.\d+)+\s+")                                         # "1.1 ", "10.2.3 "
SMALL = {"a", "an", "and", "the", "of", "in", "on", "for", "to", "by", "with", "at", "or", "from"}


def noise(heading: str) -> bool:
    return heading.strip() in FRAGMENTS or any(rule.search(heading) for rule in NOISE)


def label(heading: str) -> str | None:
    """A cleaner name to show, or None when the heading reads fine as it is."""
    h = RELABEL.get(heading, heading).strip()
    half = len(h) // 2
    if len(h) % 2 == 0 and h[:half] == h[half:]:                                   # OCR doubled the heading
        h = h[:half]
    h = NUMBER.sub("", h).strip()
    if sum(c.isalpha() for c in h) > 3 and h.upper() == h:                         # ALL CAPS -> Title Case
        h = " ".join(w.lower() if i and w.lower() in SMALL else w.capitalize() for i, w in enumerate(h.split()))
    h = re.sub(r"\s+[.:]\s*$", "", h).strip()                                      # "What if ." -> "What if"
    return h if h != heading else None


def main(reapply: bool) -> None:
    Base.metadata.create_all(engine, tables=[NcertTopicRow.__table__])
    rows, position, last = [], 0, None
    for r in ncert._query(HEADINGS, {}):
        if (r["book_code"], r["chapter"]) != last:
            position, last = 0, (r["book_code"], r["chapter"])
        position += 1
        rows.append({"book_code": r["book_code"], "chapter": r["chapter"], "heading": r["heading"],
                     "label": label(r["heading"]), "position": position * 10, "hidden": noise(r["heading"])})
    count = text("SELECT count(*) FROM public.ncert_topics")
    with engine.begin() as conn:
        before = conn.execute(count).scalar()
        if rows:
            stmt = insert(NcertTopicRow).values(rows)
            conn.execute(stmt.on_conflict_do_update(index_elements=["book_code", "chapter", "heading"],
                                                    set_={"label": stmt.excluded.label, "hidden": stmt.excluded.hidden})
                         if reapply else stmt.on_conflict_do_nothing())
        total = conn.execute(count).scalar()
        hidden = conn.execute(text("SELECT count(*) FROM public.ncert_topics WHERE hidden")).scalar()
    print(f"{len(rows)} topic headings found, {total - before} rows added, {total} rows in ncert_topics, "
          f"{hidden} hidden")


if __name__ == "__main__":
    main("--reapply" in sys.argv)
