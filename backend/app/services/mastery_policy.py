"""Per-concept mastery settings, kept in the concept_policies table.

mastery_threshold     readiness at or above it counts as mastered. Default 0.7.
backtrack_on_mastery  False: a weak prerequisite alone does not send the learner back to it; the learner must also
                      have got this concept wrong several times in a row (see controller.decide).

The defaults below are written at startup for concepts that have no row yet; a row edited in the database is
never overwritten. Read on demand (one small query per decision), so an edit takes effect on the next answer.
"""
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import ConceptPolicyRow

DEFAULT_THRESHOLD = 0.7

# Sample-pack concepts with settings from the AKT wiring spec.
DEFAULTS = [
    ConceptPolicyRow(concept_id="multiplication", mastery_threshold=0.8, backtrack_on_mastery=True,
                     note="Spec: multiplication mastery threshold 0.8."),
    ConceptPolicyRow(concept_id="division", mastery_threshold=0.75, backtrack_on_mastery=True,
                     note="Spec: division mastery threshold 0.75."),
    ConceptPolicyRow(concept_id="fractions", mastery_threshold=None, backtrack_on_mastery=False,
                     note="Spec: do not step back to prerequisites on mastery level alone."),
]


@dataclass(frozen=True)
class Policy:
    threshold: float = DEFAULT_THRESHOLD
    backtrack_on_mastery: bool = True


def seed(db: Session) -> None:
    """Add the default rows that are missing. Existing rows are left as they are."""
    have = set(db.scalars(select(ConceptPolicyRow.concept_id)))
    for row in DEFAULTS:
        if row.concept_id not in have:
            db.add(ConceptPolicyRow(concept_id=row.concept_id, mastery_threshold=row.mastery_threshold,
                                    backtrack_on_mastery=row.backtrack_on_mastery, note=row.note))
    db.commit()


def policies(db: Session, concept_ids: Iterable[str]) -> dict[str, Policy]:
    """The policy of each concept, in one query. Concepts with no row get the defaults."""
    ids = list(dict.fromkeys(concept_ids))
    rows = db.scalars(select(ConceptPolicyRow).where(ConceptPolicyRow.concept_id.in_(ids))).all() if ids else []
    found = {r.concept_id: Policy(DEFAULT_THRESHOLD if r.mastery_threshold is None else r.mastery_threshold,
                                  r.backtrack_on_mastery) for r in rows}
    return {c: found.get(c, Policy()) for c in ids}


def threshold(db: Session, concept_id: str) -> float:
    return policies(db, [concept_id])[concept_id].threshold
