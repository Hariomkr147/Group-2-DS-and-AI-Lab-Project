"""Loads the trained AKT knowledge tracer and predicts the next-answer chance for one concept.

Opt-in: set KT_MODEL=akt. It needs torch (the `rag` extra), the files in backend/models/akt, and the
concept_skill_map table filled by scripts/load_skill_mapping.py --write. If anything is missing or fails,
`get_tracer()` returns None and the learner model keeps using smoothed accuracy.
The concept -> skill map is read from the database once and kept in memory; `reload_map()` re-reads it after a
review. Only links that pass `load_map`'s gate (exact or partial, eligible skill) are scored; other concepts never
get a guessed skill.
Skills belong to concepts, never to whole chapters: an NCERT answer is recorded on its chapter ("7-maths-gegp1-8")
and linked to the topic's learning-graph concepts ("C07-MAT-08-01"); learner_model feeds AKT each answer as the
skill of a linked concept, and scores a chapter as a mix of AKT and accuracy (learner_model.chapter_score).
Science has no ASSISTments skill, so it is never scored by AKT.
"""
import csv
import hashlib
import json
import logging
import os
from pathlib import Path

from sqlalchemy import or_, select

from ..db import ConceptSkillRow, KtSkillRow, SessionLocal

log = logging.getLogger(__name__)

FOLDER = Path(__file__).resolve().parents[2] / "models" / "akt"
# SHA-256 of the exported files this wiring was checked against (checkpoint and skill map).
# Source: Mrityunjay's from-scratch ASSISTments 2009 run (notes/Mrityunjay Chakraborty), test AUC 0.779.
WEIGHTS_SHA256 = "4e42c91ffc5c0a86a9d2eebb3ea83dc69e6b1f372fdcfa35b61a88acc33fc1c9"
SKILLS_SHA256 = "6917720b8727a95aa904c6cee8052b1df829d4fc16d99e38cb72468d67eb3efc"
MAX_HISTORY = 199  # the model was trained on 200-step windows: 199 past answers plus the target


def load_map(db) -> dict[str, int]:
    """Concept -> skill index for the links allowed to feed AKT: exact or partial (Mrityunjay's handover keeps both),
    not rejected by a reviewer, on a skill with enough data and a usable name (eligible_for_exact) that has not
    failed the reliability check (reliability_ok is None until it is run). Unmapped links are never used. A concept
    with several such links takes an exact one over a partial one, then the skill with more ASSISTments data
    (the lower index on a tie)."""
    rows = db.execute(
        select(ConceptSkillRow.concept_id, ConceptSkillRow.skill_index)
        .join(KtSkillRow, KtSkillRow.checkpoint_index == ConceptSkillRow.skill_index)
        .where(ConceptSkillRow.mapping_type.in_(("exact", "partial")), ConceptSkillRow.review_status != "rejected",
               KtSkillRow.eligible_for_exact.is_(True),
               or_(KtSkillRow.reliability_ok.is_(None), KtSkillRow.reliability_ok.is_(True)))
        .order_by(ConceptSkillRow.concept_id, (ConceptSkillRow.mapping_type != "exact"),
                  KtSkillRow.n_rows.desc(), ConceptSkillRow.skill_index)).all()
    mapping: dict[str, int] = {}
    for concept, skill in rows:
        mapping.setdefault(concept, skill)
    return mapping


def _read_map() -> dict[str, int]:
    with SessionLocal() as db:
        return load_map(db)


class Tracer:
    def __init__(self, folder: Path = FOLDER, mapping: dict[str, int] | None = None):
        import torch
        from .akt_net import AKT

        weights, skills = folder / "akt_best.pt", folder / "skill_map.csv"
        if hashlib.sha256(weights.read_bytes()).hexdigest() != WEIGHTS_SHA256:
            raise ValueError("AKT weights checksum mismatch")
        # line endings normalised: a Windows checkout (core.autocrlf) gives the csv CRLF endings
        if hashlib.sha256(skills.read_bytes().replace(b'\r\n', b'\n')).hexdigest() != SKILLS_SHA256:
            raise ValueError("AKT skill map checksum mismatch")
        rows = list(csv.DictReader(skills.read_text().splitlines()))
        if [int(r["mapped_index"]) for r in rows] != list(range(len(rows))):
            raise ValueError("AKT skill indices are not 0..n-1")
        info = json.loads((folder / "model_info.json").read_text())
        if info["model"] != "AKT" or info["n_skills"] != len(rows):
            raise ValueError("AKT checkpoint does not match the skill map")
        self.n = info["n_skills"]
        state = torch.load(weights, map_location="cpu", weights_only=True)  # bare state dict
        self.model = AKT(self.n, n_questions=info["n_questions"])  # default sizes match the export
        self.model.load_state_dict(state, strict=True)
        self.model.eval()
        self._torch = torch
        self.set_map(_read_map() if mapping is None else mapping)

    def set_map(self, mapping: dict[str, int]) -> None:
        """Check a concept -> skill map and swap it in as one step, so a request never sees half of it."""
        if not mapping:
            raise ValueError("concept_skill_map has no usable rows: run scripts/load_skill_mapping.py --write")
        if any(not 0 <= i < self.n for i in mapping.values()):
            raise ValueError("concept_skill_map has an index outside the skill map")
        self._map = dict(mapping)          # replaced whole, never edited in place

    @property
    def mapping(self) -> dict[str, int]:
        return self._map

    def skill_of(self, concept_id: str) -> int | None:
        """The AKT skill index for a pack concept or a learning-graph concept, or None when unmapped (always for an
        NCERT chapter id: a chapter is a mix of skills, see learner_model.chapter_score)."""
        return self._map.get(concept_id)

    def predict(self, concept_id: str, attempts: list[tuple[str, bool]]) -> float | None:
        """Chance of a correct next answer on `concept_id`, from the learner's ordered (concept, correct)
        history. None when the concept is unmapped or no mapped answer exists yet."""
        target = self.skill_of(concept_id)
        mapped = ((self.skill_of(c), ok) for c, ok in attempts)
        history = [(s, int(ok)) for s, ok in mapped if s is not None][-MAX_HISTORY:]
        if target is None or not history:
            return None
        torch = self._torch
        skills = torch.tensor([[s for s, _ in history]], dtype=torch.long)
        answers = torch.tensor([[s + self.n * ok for s, ok in history]], dtype=torch.long)
        targets = torch.tensor([[s for s, _ in history][1:] + [target]], dtype=torch.long)
        # NCERT questions have no ASSISTments question id: use the neutral padding difficulty entry.
        questions = torch.full_like(skills, self.model.n_questions)
        with torch.inference_mode():
            return float(self.model(skills, answers, targets, ex_q=questions, tgt_q=questions)[0, -1].sigmoid())


_tracer: Tracer | None = None
_tried = False


def get_tracer() -> Tracer | None:
    """The shared tracer, or None when KT_MODEL is not 'akt' or it could not be loaded."""
    global _tracer, _tried
    if os.environ.get("KT_MODEL", "").lower() != "akt":
        return None
    if not _tried:
        _tried = True
        try:
            _tracer = Tracer()
        except Exception as exc:  # missing torch, files or map rows, checksum mismatch: fall back quietly
            log.warning("AKT unavailable, using smoothed accuracy: %s", exc)
    return _tracer


def reload_map() -> int | None:
    """Re-read the concept -> skill map from the database, after a review or a loader run. A tracer that failed to
    load (for example because the table was empty) gets another try. Returns the number of mapped concepts, or
    None when AKT is off or still cannot load. Each server process keeps its own copy, so with several workers
    a restart is the way to refresh them all."""
    global _tried
    if _tracer is None:
        _tried = False
        tracer = get_tracer()
    else:
        tracer = _tracer
        tracer.set_map(_read_map())
    if tracer is None:
        return None
    log.info("AKT concept map loaded: %d concepts", len(tracer.mapping))
    return len(tracer.mapping)
