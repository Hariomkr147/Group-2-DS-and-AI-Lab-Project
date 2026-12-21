"""Turn Mrityunjay's passage-level skill map (v3 handover) into concept_skill_map rows keyed on learning-graph concepts.

Reads backend/models/akt/mapping_v3/passage_skill_map.csv (passage_id -> AKT skill, exact / partial / unmapped).
Answers are linked to learning-graph concepts (answer_concepts), so AKT needs graph concept -> skill. A concept's
passages are the source_ids in its graph_nodes.evidence; the concept takes every skill its passages map to:
  exact   if at least one of its passages maps to the skill exactly, else
  partial if only partial passage links point at the skill.
Concepts with no mapped passage get no row (they stay on smoothed accuracy, as before).

Reads the database with SELECT only (learning_graph, ncert_research). Writes go to our own concept_skill_map table
through load_skill_mapping.load, with the same rules: reviewed rows are kept, rows only in the database are reported.
The graph run is the one the app reads (ncert.GRAPH_RUN, or NCERT_GRAPH_RUN when set).

Dry run unless --write is given:
    python scripts/load_passage_skill_map.py [--write]
"""
import csv
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

AKT = Path(__file__).resolve().parent.parent / "models" / "akt"
FILE = AKT / "mapping_v3" / "passage_skill_map.csv"
SOURCE = "passage_map_v3"
STATUS = "draft_pending_expert"
MODEL_USE = {"exact": "candidate_exact_pending_reliability_check",
             "partial": "partial_used_per_handover_readme"}   # Mrityunjay's README rule 4: keep exact and partial


def read_passage_map(path: Path = FILE, skill_map: Path = AKT / "skill_map.csv"):
    """(passage_id -> [(assistments id, checkpoint index, mapping_type, evidence)], problems)."""
    index_of = {int(r["skill_id"]): int(r["mapped_index"]) for r in csv.DictReader(skill_map.open())}
    links: dict[str, list[tuple[int, int, str, str]]] = defaultdict(list)
    problems: list[str] = []
    with path.open(encoding="utf-8") as f:
        for n, r in enumerate(csv.DictReader(f), start=2):
            kind = r["mapping_type"]
            if kind == "unmapped":
                continue
            if kind not in {"exact", "partial"}:
                problems.append(f"line {n}: unknown mapping_type {kind!r}")
                continue
            sid, idx = int(float(r["original_assistments_skill_id"])), int(float(r["checkpoint_skill_index"]))
            if index_of.get(sid) != idx:
                problems.append(f"line {n}: skill {sid} index {idx} does not match skill_map.csv ({index_of.get(sid)})")
                continue
            links[r["passage_id"]].append((sid, idx, kind, r["evidence"]))
    return links, problems


def concept_links(passage_links, evidence_rows) -> list[dict]:
    """concept_skill_map rows from (concept_id, passage_id) pairs."""
    found: dict[tuple[str, int], dict] = {}
    for concept, passage in evidence_rows:
        for sid, idx, kind, why in passage_links.get(passage, ()):
            row = found.setdefault((concept, sid), {"idx": idx, "exact": [], "partial": []})
            row[kind].append(f"{passage} ({why})")
    rows = []
    for (concept, sid), r in sorted(found.items()):
        kind = "exact" if r["exact"] else "partial"
        evidence = "; ".join(r["exact"] + r["partial"])
        rows.append({"mapping_id": f"{concept}__S{sid}", "concept_id": concept, "skill_index": r["idx"],
                     "mapping_type": kind, "evidence": f"via passage map v3: {evidence}"[:4000],
                     "review_status": STATUS, "model_use": MODEL_USE[kind], "source": SOURCE, "reviewer": None})
    return rows


def main(argv: list[str]) -> int:
    from sqlalchemy import select, text

    from app.db import KtSkillRow, SessionLocal
    from app.services import ncert
    from scripts.load_skill_mapping import load

    passage_links, problems = read_passage_map()
    for p in problems:
        print("PROBLEM", p)
    if problems:
        print("nothing written: fix the problems first")
        return 1

    params = {"course_key": ncert.GRAPH_COURSE_KEY, "release": ncert.RELEASE, "run_id": ncert.graph_run()}
    with SessionLocal() as db:
        run = db.execute(text("WITH " + ncert.GRAPH_RUN + " SELECT run_id FROM run"), params).scalar()
        if run is None:
            print("no graph run found for", params)
            return 1
        evidence = db.execute(text("""
            SELECT DISTINCT n.concept_id, p.passage_id, p.subject
            FROM learning_graph.graph_nodes n
            CROSS JOIN LATERAL jsonb_array_elements(n.evidence) ev
            JOIN ncert_research.passages p ON p.release_id = :release AND p.passage_id = ev->>'source_id'
            WHERE n.run_id = :run"""), {"release": ncert.RELEASE, "run": run}).all()
        missing = set(passage_links) - set(db.scalars(text(
            "SELECT passage_id FROM ncert_research.passages WHERE release_id = :release"), {"release": ncert.RELEASE}))
        # plain values: the dry run's rollback expires ORM objects
        skills = {r.checkpoint_index: r for r in db.execute(select(
            KtSkillRow.checkpoint_index, KtSkillRow.name, KtSkillRow.eligible_for_exact, KtSkillRow.reliability_ok))}

        rows = concept_links(passage_links, [(c, p) for c, p, _ in evidence])
        subject = defaultdict(set)
        for c, _, s in evidence:
            subject[c].add(s)
        concepts = {c for c, _, _ in evidence}
        print(f"graph run {run[:12]}...: {len(concepts)} concepts, "
              f"{sum('maths' in subject[c] for c in concepts)} with maths evidence")
        print(f"passages in the map but not in release {ncert.RELEASE}: {len(missing)}")
        print(f"{len(rows)} concept-skill rows ({dict(Counter(r['mapping_type'] for r in rows))}) "
              f"on {len({r['concept_id'] for r in rows})} concepts")

        # Which concepts AKT would score, gate as in akt.load_map (eligible skill, reliability not failed),
        # with exact links only, then with exact and partial (the current gate, exact preferred).
        def usable(r):
            s = skills.get(r["skill_index"])
            return s is not None and s.eligible_for_exact and s.reliability_ok is not False
        exact_only = {r["concept_id"] for r in rows if r["mapping_type"] == "exact" and usable(r)}
        both = {r["concept_id"] for r in rows if usable(r)}
        print(f"AKT would score {len(exact_only)} concepts with exact links only, "
              f"{len(both)} with exact and partial ({len(both) - len(exact_only)} more)")
        many = Counter(r["concept_id"] for r in rows if usable(r))
        print(f"concepts with more than one usable skill: {sum(n > 1 for n in many.values())} "
              f"(load_map keeps one per concept: exact first, then the skill with more ASSISTments data)")

        counts = load(db, [], rows)
        print(counts)
        concept_name = dict(db.execute(text("SELECT concept_id, name FROM learning_graph.graph_nodes WHERE run_id = :run"),
                                       {"run": run}).all())
        if "--write" in argv:
            db.commit()
            print("written")
        else:
            db.rollback()
            print("dry run: nothing written (add --write)")

    out = AKT / "mapping_v3" / "concept_skill_links_preview.csv"
    names = {s.checkpoint_index: s.name for s in skills.values()}
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, ["concept_id", "concept_name", "skill_index", "skill_name", "mapping_type", "akt_usable",
                               "evidence"])
        w.writeheader()
        for r in rows:
            w.writerow({"concept_id": r["concept_id"], "concept_name": concept_name.get(r["concept_id"]),
                        "skill_index": r["skill_index"],
                        "skill_name": names.get(r["skill_index"]), "mapping_type": r["mapping_type"],
                        "akt_usable": usable(r), "evidence": r["evidence"]})
    print("preview written to", out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
