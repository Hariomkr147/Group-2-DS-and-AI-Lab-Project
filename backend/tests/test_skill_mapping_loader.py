import csv
import shutil
import sys
from pathlib import Path

import pytest
from sqlalchemy import func, select

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import load_skill_mapping as m  # noqa: E402

from app.db import ConceptSkillRow, KtSkillRow, SessionLocal, engine  # noqa: E402

TABLES = [KtSkillRow.__table__, ConceptSkillRow.__table__]


@pytest.fixture()
def db():
    from app.db import Base
    Base.metadata.drop_all(engine, tables=list(reversed(TABLES)))
    Base.metadata.create_all(engine, tables=TABLES)
    with SessionLocal() as s:
        yield s


def test_handover_files_are_clean():
    skills, links, problems = m.read()
    assert problems == []
    assert len(skills) == 123
    kinds = {k: sum(link["mapping_type"] == k for link in links) for k in m.TYPES}
    assert kinds == {"exact": 65 + 9, "partial": 166, "unmapped": 179 + 567}   # + 9 sample-pack concepts
    assert all(link["skill_index"] is None for link in links if "-SCI-" in link["concept_id"])


def test_bad_rows_are_reported(tmp_path):
    for name in ("skill_profile_2009.csv", *m.SOURCES):
        shutil.copy(m.FOLDER / name, tmp_path / name)
    path = tmp_path / "ncert_skill_mapping_draft.csv"
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    exact = next(i for i, r in enumerate(rows) if r["mapping_type"] == "exact")
    rows[exact]["checkpoint_skill_index"] = str(int(float(rows[exact]["checkpoint_skill_index"])) + 1)  # wrong index
    rows[exact + 1]["mapping_type"] = "maybe"
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    _, _, problems = m.read(tmp_path)
    assert any(rows[exact]["mapping_id"] in p and "does not match" in p for p in problems)
    assert any("unknown mapping_type" in p for p in problems)


def test_load_is_repeatable_and_keeps_reviewed_rows(db):
    skills, links, _ = m.read()
    first = m.load(db, skills, links)
    db.commit()
    assert first["skills_added"] == 123 and first["links_added"] == len(links)

    exact = next(link["mapping_id"] for link in links if link["mapping_type"] == "exact")
    row = db.get(ConceptSkillRow, exact)
    row.review_status, row.reviewer = "approved", "expert"
    db.get(KtSkillRow, row.skill_index).model_auc = 0.71
    db.commit()

    again = m.load(db, skills, links)
    db.commit()
    assert again["links_added"] == 0 and again["links_kept_reviewed"] == 1 and again["links_only_in_db"] == 0
    assert db.get(ConceptSkillRow, exact).review_status == "approved"   # a review in the db is not undone
    assert db.get(KtSkillRow, row.skill_index).model_auc == 0.71        # a blank in the file keeps the metric
    assert db.scalar(select(func.count()).select_from(ConceptSkillRow)) == len(links)
