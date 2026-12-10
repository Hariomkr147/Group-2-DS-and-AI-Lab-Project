import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import akt  # noqa: E402


def main() -> int:
    try:
        tracer = akt.Tracer()
    except Exception as exc:
        print(f"FAIL: AKT could not load -> {type(exc).__name__}: {exc}")
        return 1
    concepts = sorted(tracer.mapping)
    print(f"OK: AKT loaded, {tracer.n} skills, {len(concepts)} concepts mapped")
    concept = next((c for c in concepts if c.startswith("C0")), concepts[0])
    right = tracer.predict(concept, [(concept, True)] * 4)
    wrong = tracer.predict(concept, [(concept, False)] * 4)
    print(f"concept {concept} (skill {tracer.skill_of(concept)})")
    print(f"  after 4 right answers: p = {right:.3f}")
    print(f"  after 4 wrong answers: p = {wrong:.3f}")
    if right is None or wrong is None or right <= wrong:
        print("WARNING: right-history should score higher than wrong-history")
        return 2
    print("sanity check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())