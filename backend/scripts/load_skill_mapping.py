"""Load Mrityunjay's NCERT concept to AKT skill mapping (v2 handover) into the kt_skills and concept_skill_map tables.

Reads backend/models/akt/mapping_v2/:
  skill_profile_2009.csv         123 skills the checkpoint knows, with log evidence  -> kt_skills
  ncert_skill_mapping_draft.csv  410 maths rows: exact, partial or unmapped           -> concept_skill_map
  science_unmapped.csv           567 science rows, all unmapped                       -> concept_skill_map
  pack_concepts.csv              9 sample-pack concepts (fraction_division, ...), hand-mapped by skill name,
                                 moved here from the old concept_skill_map.json        -> concept_skill_map

Every skill is checked against models/akt/skill_map.csv (ASSISTments id <-> checkpoint index), so a row can never
point the model at the wrong skill. Nothing is written when a check fails.

Safe to run again: new rows are added and draft rows refreshed, but a link someone has already reviewed in the
database (review_status no longer a file status such as draft_pending_expert) is left as it is. Rows in the
database that are no longer in the files are reported, not deleted. Skill model metrics (AUC, calibration) are
only overwritten when the file has a value.

Dry run unless --write is given:
    python scripts/load_skill_mapping.py [--write]
"""
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

AKT = Path(__file__).resolve().parent.parent / "models" / "akt"
FOLDER = AKT / "mapping_v2"
TYPES = {"exact", "partial", "unmapped"}
FILE_STATUSES = {"draft_pending_expert", "auto_unmapped"}   # statuses written by the handover, not by a reviewer
SOURCES = {"ncert_skill_mapping_draft.csv": "mapping_v2_draft", "science_unmapped.csv": "science_unmapped",
           "pack_concepts.csv": "sample_pack"}


def _int(value: str) -> int | None:
    """'317.0' -> 317, '' -> None (the CSVs store ids as floats)."""
    return int(float(value)) if value.strip() else None


def _float(value: str) -> float | None:
    return float(value) if value.strip() else None


def _bool(value: str) -> bool | None:
    return {"true": True, "false": False}.get(value.strip().lower())


def read(folder: Path = FOLDER, skill_map: Path = AKT / "skill_map.csv") -> tuple[list[dict], list[dict], list[str]]:
    """(skills, links, problems) from the CSVs. Rows with problems are left out; fix them before writing."""
    index_of = {int(r["skill_id"]): int(r["mapped_index"]) for r in csv.DictReader(skill_map.open())}
    problems: list[str] = []

    skills = []
    with (folder / "skill_profile_2009.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            sid, idx = _int(r["original_assistments_skill_id"]), _int(r["checkpoint_skill_index"])
            if index_of.get(sid) != idx:
                problems.append(f"skill {sid}: index {idx} does not match skill_map.csv ({index_of.get(sid)})")
                continue
            skills.append({
                "checkpoint_index": idx, "assistments_skill_id": sid, "name": r["skill_name"] or None,
                "name_flag": r["name_flag"] or None, "data_tier": r["data_tier"], "n_rows": _int(r["n_rows"]) or 0,
                "eligible_for_exact": bool(_bool(r["eligible_for_exact"])), "model_auc": _float(r["model_auc"]),
                "model_ece": _float(r["model_ece"]), "reliability_ok": _bool(r["reliability_ok"])})
    known = {s["checkpoint_index"] for s in skills}
    if len(skills) != len(index_of):
        problems.append(f"skill profile has {len(skills)} usable skills, skill_map.csv has {len(index_of)}")

    links, seen = [], set()
    for name, source in SOURCES.items():
        with (folder / name).open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                mid, concept, kind = r["mapping_id"], r["ncert_concept_id"], r["mapping_type"]
                sid = _int(r.get("original_assistments_skill_id", ""))
                idx = _int(r.get("checkpoint_skill_index", ""))
                where = f"{name} {mid}"
                if mid in seen:
                    problems.append(f"{where}: duplicate mapping_id")
                    continue
                seen.add(mid)
                if kind not in TYPES:
                    problems.append(f"{where}: unknown mapping_type {kind!r}")
                    continue
                if (kind == "unmapped") != (sid is None):
                    problems.append(f"{where}: {kind} row {'has' if sid is not None else 'has no'} skill")
                    continue
                if mid != f"{concept}__{'NONE' if sid is None else f'S{sid}'}":
                    problems.append(f"{where}: mapping_id does not match concept and skill")
                    continue
                if sid is not None and (index_of.get(sid) != idx or idx not in known):
                    problems.append(f"{where}: skill {sid} index {idx} does not match skill_map.csv")
                    continue
                links.append({
                    "mapping_id": mid, "concept_id": concept, "skill_index": idx, "mapping_type": kind,
                    "evidence": r["evidence"], "review_status": r["review_status"],
                    "model_use": r.get("model_use_draft") or "none", "source": source, "reviewer": None})
    return skills, links, problems


def load(db, skills: list[dict], links: list[dict]) -> dict[str, int]:
    """Upsert skills and links into the session (the caller commits). Returns counts of what happened."""
    from sqlalchemy import select

    from app.db import ConceptSkillRow, KtSkillRow

    counts = {"skills_added": 0, "skills_updated": 0, "links_added": 0, "links_updated": 0,
              "links_kept_reviewed": 0, "links_only_in_db": 0}
    # two bulk reads instead of a query per row: the database may be remote
    have_skills = {r.checkpoint_index: r for r in db.scalars(select(KtSkillRow))}
    have_links = {r.mapping_id: r for r in db.scalars(select(ConceptSkillRow))}
    for s in skills:
        row = have_skills.get(s["checkpoint_index"])
        if row is None:
            db.add(KtSkillRow(**s))
            counts["skills_added"] += 1
            continue
        for key, value in s.items():
            if key.startswith("model_") or key == "reliability_ok":
                if value is not None:
                    setattr(row, key, value)
            else:
                setattr(row, key, value)
        counts["skills_updated"] += 1
    db.flush()   # skills first: links point at them

    for link in links:
        row = have_links.get(link["mapping_id"])
        if row is None:
            db.add(ConceptSkillRow(**link))
            counts["links_added"] += 1
        elif row.review_status not in FILE_STATUSES:
            counts["links_kept_reviewed"] += 1
        else:
            for key, value in link.items():
                setattr(row, key, value)
            counts["links_updated"] += 1
    db.flush()
    counts["links_only_in_db"] = len(set(have_links) - {link["mapping_id"] for link in links})
    return counts


def main(argv: list[str]) -> int:
    from collections import Counter

    skills, links, problems = read()
    for p in problems:
        print("PROBLEM", p)
    print(f"{len(skills)} skills, {len(links)} links "
          f"({dict(Counter(link['mapping_type'] for link in links))})")
    if problems:
        print("nothing written: fix the problems first")
        return 1

    from sqlalchemy import inspect

    from app.db import Base, ConceptSkillRow, KtSkillRow, SessionLocal, engine
    tables = [KtSkillRow.__table__, ConceptSkillRow.__table__]
    if "--write" in argv:
        Base.metadata.create_all(engine, tables=tables)
    elif not all(inspect(engine).has_table(t.name) for t in tables):
        print("dry run: tables not created yet, --write would create them and add every row")
        return 0
    with SessionLocal() as db:
        counts = load(db, skills, links)
        print(counts)
        if "--write" in argv:
            db.commit()
            print("written")
        else:
            db.rollback()
            print("dry run: nothing written (add --write)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
