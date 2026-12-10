"""Fit pooled BKT on CUDA and evaluate next-response predictions on held-out learners."""
from collections import Counter, defaultdict
from hashlib import blake2b
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import json

import numpy as np
import requests
import torch

from benchmark.kt_check import BKT_GUESS, BKT_INITIAL, BKT_LEARN, BKT_SLIP, DATA_SHA256, SOURCE, Scores, paired_interval, read_events, scored_by_learner


DOWNLOAD = "https://drive.usercontent.google.com/download?id=1NNXHFRxcArrU0ZJSb9BIL56vmUt5FhlE&export=download&confirm=t"
PARAMETERS = ("initial", "learn", "guess", "slip")
LOW = np.array([.01, .001, .025, .025])
HIGH = np.array([.95, .60, .64, .34])
SPLIT = "universal-tutor-assistments-kt-v1"
BASELINE = [BKT_INITIAL, BKT_LEARN, BKT_GUESS, BKT_SLIP]


def partition(events):
    splits = {"train": [], "validation": [], "test": []}
    learner_counts = Counter()
    exclusions = Counter()
    for learner, attempts in scored_by_learner(events, exclusions):
        number = int.from_bytes(blake2b(f"{SPLIT}:{learner}".encode(), digest_size=8).digest(), "big") % 100
        split = "train" if number < 70 else "validation" if number < 85 else "test"
        by_skill = defaultdict(list)
        for skill, correct in attempts:
            by_skill[skill].append(correct)
        learner_index = learner_counts[split]
        learner_counts[split] += 1
        splits[split].extend((learner_index, sequence) for sequence in by_skill.values())
    return splits, learner_counts, exclusions


def time_steps(records):
    ordered = sorted(records, key=lambda row: -len(row[1]))
    active = len(ordered)
    for t in range(len(ordered[0][1])):
        while active and len(ordered[active - 1][1]) <= t:
            active -= 1
        learners, values = zip(*((learner, sequence[t]) for learner, sequence in ordered[:active]), strict=True)
        actual = torch.tensor(values, dtype=torch.bool, device="cuda")
        yield np.asarray(learners, dtype=np.int32), actual


def predict(parameters, steps):
    initial, learn, guess, slip = torch.as_tensor(np.asarray(parameters), device="cuda", dtype=torch.float32).T.unsqueeze(-1)
    mastery = initial.expand(-1, len(steps[0][1]))
    for _, correct in steps:
        mastery = mastery[:, :len(correct)]
        probability = mastery * (1 - slip) + (1 - mastery) * guess
        yield probability
        numerator = mastery * torch.where(correct, 1 - slip, slip)
        posterior = numerator / torch.where(correct, probability, 1 - probability)
        mastery = posterior + (1 - posterior) * learn


def log_loss(parameters, steps):
    loss = torch.zeros(len(parameters), device="cuda")
    count = 0
    for (_, actual), prediction in zip(steps, predict(parameters, steps), strict=True):
        loss -= torch.where(actual, prediction, 1 - prediction).log().sum(dim=1)
        count += len(actual)
    return (loss / count).cpu().numpy()


def fit(train, validation):
    rng = np.random.default_rng(182)
    candidates = np.vstack([BASELINE, rng.uniform(LOW, HIGH, size=(511, 4))])
    train_scores = log_loss(candidates, train)
    for scale in (.12, .05, .02):
        leaders = candidates[np.argsort(train_scores)[:8]]
        centers = np.repeat(leaders, 64, axis=0)
        trial = np.clip(centers + rng.normal(0, scale, centers.shape) * (HIGH - LOW), LOW, HIGH)
        candidates = np.vstack([candidates, trial])
        train_scores = np.concatenate([train_scores, log_loss(trial, train)])
    best_training = np.argsort(train_scores)[:16]
    validation_scores = log_loss(candidates[best_training], validation)
    winner = int(np.argmin(validation_scores))
    index = best_training[winner]
    return candidates[index], {"candidates": len(candidates), "training_log_loss": float(train_scores[index]),
                               "validation_log_loss": float(validation_scores[winner])}


def accuracy_prior(train, validation):
    first = train[0][1]
    mean = float(first.float().mean().item())
    strength = torch.tensor([.5, 1., 2., 4., 8., 16.], device="cuda").unsqueeze(-1)
    history = torch.zeros(len(validation[0][1]), device="cuda")
    scores = torch.zeros(len(strength), device="cuda")
    for t, (_, actual) in enumerate(validation):
        history = history[:len(actual)]
        probability = (history + mean * strength) / (t + strength)
        scores -= torch.where(actual, probability, 1 - probability).log().sum(dim=1)
        history = history + actual
    return mean, float(strength[int(scores.argmin().item())].item())


def evaluate(parameters, prior, steps, learner_count):
    names = ("fixed_bkt", "calibrated_bkt", "beta_1_1", "fitted_beta")
    metrics = defaultdict(lambda: {name: Scores() for name in names})
    differences = {name: np.zeros(learner_count) for name in ("fixed_bkt", "fitted_beta")}
    counts = np.zeros(learner_count, dtype=np.int64)
    mean, strength = prior
    history = torch.zeros(len(steps[0][1]), device="cuda")
    for t, ((learners, actual), bkt) in enumerate(zip(steps, predict([BASELINE, parameters], steps), strict=True)):
        history = history[:len(actual)]
        probabilities = torch.cat([bkt, ((history + 1) / (t + 2)).unsqueeze(0),
                                   ((history + mean * strength) / (t + strength)).unsqueeze(0)])
        history = history + actual
        for row, grade, learner in zip(probabilities.T.cpu().tolist(), actual.cpu().tolist(), learners, strict=True):
            bands = ["all", "follow_up" if t else "first_for_skill"]
            if t >= 3:
                bands.append("three_or_more_prior")
            for band in bands:
                for name, probability in zip(names, row, strict=True):
                    metrics[band][name].observe(probability, grade)
            counts[learner] += 1
            for name, baseline in (("fixed_bkt", row[0]), ("fitted_beta", row[3])):
                differences[name][learner] += (row[1] - grade) ** 2 - (baseline - grade) ** 2
    intervals = {name: {"delta": round(float(delta.sum() / counts.sum()), 6),
                        "cluster_bootstrap_95pct": paired_interval(list(zip(delta.tolist(), counts.tolist(), strict=True)))}
                 for name, delta in differences.items()}
    return {band: {name: scores.report() for name, scores in runs.items()} for band, runs in metrics.items()}, intervals


def main():
    if not torch.cuda.is_available():
        raise RuntimeError("This calibration requires a Kaggle CUDA accelerator.")
    started = perf_counter()
    with TemporaryDirectory(prefix="kt-public-") as folder:
        raw = Path(folder) / "assistments.csv"
        with requests.get(DOWNLOAD, stream=True, timeout=(20, 90)) as download:
            download.raise_for_status()
            with raw.open("wb") as handle:
                for chunk in download.iter_content(1 << 20):
                    handle.write(chunk)
        events = read_events(raw)
    splits, learner_counts, exclusions = partition(events)
    covariates = {key: list(time_steps(records)) for key, records in splits.items()}
    print("Data verified and partitioned by learner", dict(learner_counts), flush=True)
    params, selection = fit(covariates["train"], covariates["validation"])
    print("Parameter selection complete", selection, flush=True)
    prior = accuracy_prior(covariates["train"], covariates["validation"])
    metrics, intervals = evaluate(params, prior, covariates["test"], learner_counts["test"])
    report = {
        "source": SOURCE, "dataset_sha256": DATA_SHA256, "accelerator": torch.cuda.get_device_name(),
        "torch_version": torch.__version__, "split_version": SPLIT, "source_rows": len(events), "rows_excluded": exclusions,
        "splits": {key: {"learners": learner_counts[key], "skill_sequences": len(records),
                         "attempts": sum(len(sequence) for _, sequence in records)} for key, records in splits.items()},
        "fixed_bkt": dict(zip(PARAMETERS, BASELINE, strict=True)),
        "calibrated_bkt": dict(zip(PARAMETERS, params.tolist(), strict=True)),
        "fitted_beta": {"mean": prior[0], "strength": prior[1]},
        "selection": selection, "test_metrics": metrics, "test_brier_delta_calibrated_minus_baseline": intervals,
        "elapsed_seconds": round(perf_counter() - started, 2),
    }
    Path("/kaggle/working/kt-calibration.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("Created aggregate KT report", flush=True)


if __name__ == "__main__":
    main()
