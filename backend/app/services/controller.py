"""Tutor controller: picks the next step.

Stub: fixed rules, which the report keeps as the baseline. Replace `decide` with
the trained controller model; it receives the same inputs and returns a Decision.

After a wrong answer, stepping back to a prerequisite depends on the learner's own skills
(readiness from learner_model, thresholds from mastery_policy):
  1. Strong on this concept (readiness at or above its mastery threshold): a slip. Hint, never step back.
  2. The misconception detector confirmed an error that is a gap in a prerequisite ("subtracts_instead_of_dividing"
     on a fractions question points at division; misconception.gap_concept): step back to it at once, unless the
     learner has already mastered it. This is evidence beyond mastery, so it applies to Fractions too.
  3. A prerequisite the learner has answered, scoring below its own threshold, is a gap. Step back to
     the weakest such prerequisite at once; but only once the learner has also got this concept wrong MAX_TRIES
     times in a row when the concept has backtrack_on_mastery off (Fractions), or when the detector placed the
     error in this concept itself (the gap is here, not below).
  4. A prerequisite the learner has not answered is not counted as weak, even when AKT could estimate it from other
     skills. After MAX_TRIES wrong answers in a row on this concept,
     step back to check it: one right answer there climbs straight back up.
  5. Otherwise hint, then probe.
"""
from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..db import SessionRow
from ..schemas import Action, Concept
from . import course_store, learner_model, mastery_policy, misconception, trace

WEAK = 0.6          # readiness below this shows as "struggling" on the learning graph
MAX_TRIES = 2       # wrong answers in a row on one concept before moving on to a probe


@dataclass
class Decision:
    action: Action
    concept_id: str
    reason: str = ""        # why it stepped back, for the trace


def decide(db: Session, session: SessionRow, correct: bool, error: str | None = None) -> Decision:
    """Decide after the learner answered a question on session.current_concept. `error` is the misconception
    detector's rule name for a wrong answer (misconception.detect), when it found one."""
    cur = session.current_concept
    if correct:
        session.tries = 0
        if cur == session.target_concept:
            return Decision(Action.DONE, cur)
        stack = list(session.stack)
        nxt = stack.pop() if stack else session.target_concept
        session.stack = stack
        return Decision(Action.ADVANCE, nxt)

    session.tries += 1
    concept = course_store.get_concept(db, session.course_id, cur)
    back = prerequisite_to_revisit(db, session.learner_id, session.course_id, concept, session.tries, error)
    if back:
        session.stack = [*session.stack, cur]
        session.tries = 0
        return Decision(Action.BACKTRACK, *back)
    action = Action.HINT if session.tries <= MAX_TRIES else Action.PROBE
    return Decision(action, cur)


def prerequisite_to_revisit(db: Session, learner_id: str, course_id: str, concept: Concept,
                            wrong_in_a_row: int, error: str | None = None) -> tuple[str, str] | None:
    """(prerequisite, reason) to step back to after a wrong answer on `concept`, or None to stay (rules in the
    module docstring). `error` is the misconception detector's rule name, if it found one. The scores, thresholds
    and decision are reported as a `prerequisite_check` trace event."""
    if not concept.prerequisites:
        return None
    policy = mastery_policy.policies(db, [concept.id, *concept.prerequisites])
    here = learner_model.concept_readiness(db, learner_id, course_id, concept.id)
    readiness = {p: learner_model.concept_readiness(db, learner_id, course_id, p) for p in concept.prerequisites}
    gap = misconception.gap_concept(error)
    repeated = wrong_in_a_row >= MAX_TRIES
    target, reason = _choose(concept, policy, here, readiness, gap, error, repeated)
    trace.emit("prerequisite_check", "Prerequisite check",
               f"{'step back to ' + target if target else 'stay on ' + concept.id}: {reason}",
               data={"course": "pack",
                     "concept": _scored(concept.id, here, policy[concept.id].threshold)
                     | {"backtrack_on_mastery": policy[concept.id].backtrack_on_mastery},
                     "prerequisites": [_scored(p, readiness[p], policy[p].threshold) for p in concept.prerequisites],
                     "misconception": {"name": error, "gap_in": gap} if error else None,
                     "wrong_in_a_row": wrong_in_a_row, "repeat_limit": MAX_TRIES,
                     "decision": "step_back" if target else "stay", "target": target, "reason": reason})
    return (target, reason) if target else None


def standing(score: float | None, threshold: float) -> str:
    """untried (no answers on it), gap (below its threshold) or known."""
    return "untried" if score is None else "gap" if score < threshold else "known"


def _scored(concept_id: str, score: float | None, threshold: float) -> dict:
    return {"id": concept_id, "score": None if score is None else round(score, 3), "threshold": threshold,
            "standing": standing(score, threshold)}


def _choose(concept: Concept, policy: dict, here: float | None, readiness: dict[str, float | None],
            gap: str | None, error: str | None, repeated: bool) -> tuple[str | None, str]:
    """(prerequisite to step back to or None, why), by the rules in the module docstring."""
    if here is not None and here >= policy[concept.id].threshold:
        return None, f"strong on {concept.id} ({here:.2f} >= {policy[concept.id].threshold}): a slip, not a gap"
    if gap in readiness and (readiness[gap] is None or readiness[gap] < policy[gap].threshold):
        return gap, f"the error ({error.replace('_', ' ')}) is a gap in {gap}"
    weak = sorted((p_ready, i, p) for i, (p, p_ready) in enumerate(readiness.items())
                  if p_ready is not None and p_ready < policy[p].threshold)
    on_mastery = policy[concept.id].backtrack_on_mastery and gap != concept.id
    if weak and (repeated or on_mastery):
        p_ready, _, p = weak[0]
        return p, f"{p} is below its mastery threshold ({p_ready:.2f} < {policy[p].threshold})"
    unseen = [p for p, p_ready in readiness.items() if p_ready is None]
    if unseen and repeated:
        return unseen[0], f"{unseen[0]} has not been tried yet, after {MAX_TRIES} wrong answers in a row here"
    if gap in readiness:
        return None, f"the error points at {gap}, but {gap} is already mastered"
    if weak:
        why = ("the error is in this concept itself" if gap == concept.id
               else f"{concept.id} does not step back on mastery alone")
        return None, f"{weak[0][2]} is below its threshold, but {why}: waiting for {MAX_TRIES} wrong answers in a row"
    if unseen:
        return None, f"{', '.join(unseen)} not tried yet: checked only after {MAX_TRIES} wrong answers in a row"
    return None, "every prerequisite is known: the gap is in this concept"
