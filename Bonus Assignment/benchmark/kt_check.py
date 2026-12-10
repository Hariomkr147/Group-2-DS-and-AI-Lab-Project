"""Replay fixed knowledge-tracing parameters on independent ASSISTments responses."""
import argparse
import csv
import hashlib
import json
import math
import random
from collections import Counter, defaultdict
from itertools import groupby
from pathlib import Path

from tutor.practice import BKT_GUESS, BKT_INITIAL, BKT_LEARN, BKT_SLIP, BKT_VERSION, mastery_step


SOURCE = "https://sites.google.com/site/assistmentsdata/home/2009-2010-assistment-data/skill-builder-data-2009-2010"
DATA_SHA256 = "162ef8d2d28bcbfea6591a282994062bd8d5eaa00636544292a0d268dca6e5da"
OBJECTIVE_TYPES = {"algebra", "choose_1", "choose_n", "fill_in_1"}


def read_events(path):
    with path.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != DATA_SHA256:
            raise ValueError("Use the official corrected, collapsed ASSISTments CSV with the recorded checksum.")
    with path.open(encoding="latin-1", newline="") as file:
        return sorted(
            (int(row["user_id"]), int(row["order_id"]), int(row["problem_id"]), row["skill_id"],
             row["original"], row["first_action"], row["correct"], row["answer_type"])
            for row in csv.DictReader(file)
        )


class Scores:
    def __init__(self):
        self.rows = 0
        self.brier = self.log_loss = self.accuracy = 0
        self.bins = [[0, 0.0, 0] for _ in range(10)]

    def observe(self, probability, correct):
        self.rows += 1
        error = (probability - correct) ** 2
        self.brier += error
        self.log_loss -= math.log(probability if correct else 1 - probability)
        self.accuracy += (probability >= .5) == correct
        bucket = self.bins[min(int(probability * 10), 9)]
        bucket[0] += 1
        bucket[1] += probability
        bucket[2] += correct
        return error

    def report(self):
        bins = [{"lower_probability": index / 10, "count": count, "predicted": round(predicted / count, 5),
                 "observed": round(observed / count, 5)}
                for index, (count, predicted, observed) in enumerate(self.bins) if count]
        calibration_error = sum(abs(predicted - observed) for count, predicted, observed in self.bins if count)
        return {"count": self.rows, "brier": round(self.brier / self.rows, 6), "log_loss": round(self.log_loss / self.rows, 6),
                "accuracy": round(self.accuracy / self.rows, 6), "calibration_error": round(calibration_error / self.rows, 6),
                "calibration_bins": bins}


def paired_interval(learner_totals):
    """Bootstrap pairs by learner so repeated responses are resampled together."""
    generator = random.Random(23)
    trials = []
    for _ in range(1000):
        drawn = generator.choices(learner_totals, k=len(learner_totals))
        trials.append(sum(delta for delta, _ in drawn) / sum(count for _, count in drawn))
    trials.sort()
    return [round(trials[24], 6), round(trials[974], 6)]


def scored_by_learner(events, exclusions):
    for learner, records in groupby(events, key=lambda event: event[0]):
        seen = set()
        opportunities = []
        for _, _, problem, skill, original, first_action, grade, answer_type in records:
            if original != "1":
                exclusions["scaffolding"] += 1
                continue
            if problem in seen:
                exclusions["repeated_problem"] += 1
                continue
            seen.add(problem)
            if first_action != "0":
                exclusions["assistance_first"] += 1
                continue
            if not skill.isdecimal() or grade not in {"0", "1"} or answer_type not in OBJECTIVE_TYPES:
                exclusions["not_objective_single_skill"] += 1
                continue

            opportunities.append((skill, grade == "1"))
        if opportunities:
            yield learner, opportunities


def replay(events):
    exclusions = Counter()
    skills = set()
    metrics = defaultdict(lambda: {"bkt": Scores(), "smoothed_accuracy": Scores()})
    follow_up_deltas = []
    learners = 0
    for _, opportunities in scored_by_learner(events, exclusions):
        state = {}
        delta, follow_ups = 0, 0
        for skill, correct in opportunities:
            mastery, completed, successes = state.get(skill, (BKT_INITIAL, 0, 0))
            bkt_prediction = mastery * (1 - BKT_SLIP) + (1 - mastery) * BKT_GUESS
            accuracy_prediction = (successes + 1) / (completed + 2)
            band = "follow_up" if completed else "first_for_skill"
            for label in ("all", band):
                left = metrics[label]["bkt"].observe(bkt_prediction, correct)
                right = metrics[label]["smoothed_accuracy"].observe(accuracy_prediction, correct)
            if completed:
                delta += left - right
                follow_ups += 1
            if completed >= 3:
                metrics["three_or_more_prior"]["bkt"].observe(bkt_prediction, correct)
                metrics["three_or_more_prior"]["smoothed_accuracy"].observe(accuracy_prediction, correct)
            state[skill] = mastery_step(mastery, correct), completed + 1, successes + correct
            skills.add(skill)
        learners += bool(state)
        if follow_ups:
            follow_up_deltas.append((delta, follow_ups))

    return {"learners": learners, "skills": len(skills), "rows_excluded": exclusions,
            "metrics": {band: {name: scores.report() for name, scores in models.items()} for band, models in metrics.items()},
            "follow_up_brier_delta_bkt_minus_accuracy": {
                "learners": len(follow_up_deltas),
                "delta": round(sum(delta for delta, _ in follow_up_deltas) / sum(count for _, count in follow_up_deltas), 6),
                "cluster_bootstrap_95pct": paired_interval(follow_up_deltas),
            }}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        events = read_events(args.data)
        report = {"source": SOURCE, "sha256": DATA_SHA256, "source_rows": len(events),
                  "bkt": {"version": BKT_VERSION, "initial": BKT_INITIAL, "learn": BKT_LEARN, "guess": BKT_GUESS, "slip": BKT_SLIP},
                  "accuracy_prior": [1, 1], **replay(events)}
        with args.output.open("x", encoding="utf-8") as file:
            json.dump(report, file, indent=2)
        print(args.output)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
