"""Predicted vs actual on judged NCERT answers: does AKT beat smoothed accuracy on our own learners?

Reads the answer_predictions table (written by tutor.judge_and_record: each prediction is made from the answers
BEFORE the one it predicts) and reports, for each predictor:
  n      answers scored
  right  share answered right
  AUC    does the score rank right answers above wrong ones (0.5 = chance; needs both outcomes)
  Brier  mean squared error of the probability (lower is better)
  ECE    calibration error over 10 equal-width bins (lower is better)

Three comparisons:
  1. AKT vs smoothed accuracy, on the answers where AKT made a prediction (same answers, fair comparison).
  2. The chapter score the panel shows vs smoothed accuracy, on every logged answer.
  3. AKT per skill, with the ASSISTments skill id, so weak skills can be dropped from the gate.

--csv writes the AKT rows in the format of the handover's eval_skill_reliability.py
(user_id, problem_id, skill_id, correct, p_correct), so the same per-skill gate can run on NCERT data.
Labels come from the answer judge (a model reading the tutor's reply), so they carry its errors.

    python scripts/eval_predictions.py [--model PREFIX] [--min-n 30] [--csv out.csv]
"""
import argparse
import csv
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def auc(y: list[int], p: list[float]) -> float | None:
    """Area under the ROC curve by average ranks (ties share their rank). None without both outcomes."""
    pos = sum(y)
    neg = len(y) - pos
    if not pos or not neg:
        return None
    order = sorted(range(len(p)), key=p.__getitem__)
    ranks = [0.0] * len(p)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and p[order[j + 1]] == p[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return (sum(r for r, label in zip(ranks, y) if label) - pos * (pos + 1) / 2) / (pos * neg)


def brier(y: list[int], p: list[float]) -> float:
    return sum((pi - yi) ** 2 for yi, pi in zip(y, p)) / len(y)


def ece(y: list[int], p: list[float], bins: int = 10) -> float:
    groups: dict[int, list[tuple[int, float]]] = defaultdict(list)
    for yi, pi in zip(y, p):
        groups[min(int(pi * bins), bins - 1)].append((yi, pi))
    return sum(abs(sum(a for a, _ in g) / len(g) - sum(b for _, b in g) / len(g)) * len(g)
               for g in groups.values()) / len(y)


def metrics(y: list[int], p: list[float]) -> dict:
    if not y:
        return {"n": 0}
    return {"n": len(y), "right": sum(y) / len(y), "auc": auc(y, p), "brier": brier(y, p), "ece": ece(y, p)}


def _fmt(m: dict) -> str:
    if not m["n"]:
        return "n=0"
    a = "  n/a" if m["auc"] is None else f"{m['auc']:.3f}"
    return f"n={m['n']:<5} right={m['right']:.2f}  AUC={a}  Brier={m['brier']:.3f}  ECE={m['ece']:.3f}"


def load(db, model: str | None = None) -> list[dict]:
    from sqlalchemy import select

    from app.db import AnswerPredictionRow, KtSkillRow
    query = (select(AnswerPredictionRow, KtSkillRow.assistments_skill_id, KtSkillRow.name)
             .outerjoin(KtSkillRow, KtSkillRow.checkpoint_index == AnswerPredictionRow.akt_skill)
             .order_by(AnswerPredictionRow.answer_id))
    if model:
        query = query.where(AnswerPredictionRow.model.startswith(model))
    return [{"answer_id": r.answer_id, "learner_id": r.learner_id, "chapter_id": r.chapter_id,
             "akt_concept": r.akt_concept, "akt_skill": r.akt_skill, "skill_id": sid, "skill_name": name,
             "p_akt": r.p_akt, "p_accuracy": r.p_accuracy, "p_chapter": r.p_chapter, "correct": int(r.correct)}
            for r, sid, name in db.execute(query).all()]


def report(rows: list[dict], min_n: int = 30) -> dict:
    """The three comparisons as numbers (also used by the tests)."""
    akt = [r for r in rows if r["p_akt"] is not None]
    y_akt, y_all = [r["correct"] for r in akt], [r["correct"] for r in rows]
    per_skill = defaultdict(list)
    for r in akt:
        per_skill[(r["akt_skill"], r["skill_id"], r["skill_name"])].append(r)
    return {
        "akt": metrics(y_akt, [r["p_akt"] for r in akt]),
        "accuracy_same_answers": metrics(y_akt, [r["p_accuracy"] for r in akt]),
        "chapter": metrics(y_all, [r["p_chapter"] for r in rows]),
        "accuracy_all": metrics(y_all, [r["p_accuracy"] for r in rows]),
        "skills": {key: {**metrics([r["correct"] for r in g], [r["p_akt"] for r in g]), "enough": len(g) >= min_n}
                   for key, g in sorted(per_skill.items(), key=lambda kv: -len(kv[1]))},
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", help="only predictions made with AKT weights whose checksum starts with this")
    ap.add_argument("--min-n", type=int, default=30, help="answers a skill needs before its numbers mean much")
    ap.add_argument("--csv", help="write AKT rows for the handover's eval_skill_reliability.py")
    a = ap.parse_args(argv)

    from app.db import SessionLocal
    with SessionLocal() as db:
        rows = load(db, a.model)
    if not rows:
        print("No logged predictions yet: they are written as the tutor judges NCERT answers.")
        return 0
    r = report(rows, a.min_n)
    print(f"{len(rows)} judged NCERT answers from {len({x['learner_id'] for x in rows})} learners\n")
    print("1. On answers AKT scored (same answers for both)")
    print(f"   AKT               {_fmt(r['akt'])}")
    print(f"   smoothed accuracy {_fmt(r['accuracy_same_answers'])}")
    print("2. On every logged answer")
    print(f"   chapter score     {_fmt(r['chapter'])}")
    print(f"   smoothed accuracy {_fmt(r['accuracy_all'])}")
    print(f"3. AKT per skill (fewer than {a.min_n} answers marked *)")
    for (index, sid, name), m in r["skills"].items():
        print(f"   {'' if m['enough'] else '*'}skill {sid} (index {index}) {name or '?'}: {_fmt(m)}")
    if a.csv:
        akt = [x for x in rows if x["p_akt"] is not None]
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["user_id", "problem_id", "skill_id", "correct", "p_correct"])
            w.writerows([x["learner_id"], x["answer_id"], x["skill_id"], x["correct"], x["p_akt"]] for x in akt)
        print(f"\nwrote {len(akt)} rows to {a.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
