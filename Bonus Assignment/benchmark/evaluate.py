"""Run a retrieval comparison from labelled passage IDs on Kaggle or locally."""
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path


SMOKE = {
    "passages": {
        "outliers": "The arithmetic mean uses each value, so one very large observation can move it far upwards. The median depends on order and is usually less sensitive.",
        "conditional": "Conditional probability updates probability given partial information: P(A given B) equals P(A and B) divided by P(B), when P(B) is positive.",
        "variance": "Variance summarizes average squared distance from the mean. For unbiased sample variance divide by n minus one.",
        "cabinet": "In India's parliamentary system the Council of Ministers is collectively responsible to the House of the People. A loss of the confidence of that house matters for the government's continuation.",
        "lists": "The Constitution's Seventh Schedule distributes legislative subjects between the Union, State and Concurrent Lists.",
        "money": "A Money Bill must first be introduced in the Lok Sabha. The Rajya Sabha can make recommendations within fourteen days.",
    },
    "queries": [
        {"id": "q1", "slice": "iitm/en", "question": "A billionaire joins a salary survey. Which measure still describes a typical worker?", "relevant": ["outliers"]},
        {"id": "q2", "slice": "iitm/en", "question": "If B is known to occur, what do I divide the intersection by?", "relevant": ["conditional"]},
        {"id": "q3", "slice": "iitm/hi", "question": "प्रतिदर्श प्रसरण में हर में n माइनस एक कब आता है?", "relevant": ["variance"]},
        {"id": "q4", "slice": "upsc/en", "question": "Why must India's cabinet keep the confidence of the elected chamber?", "relevant": ["cabinet"]},
        {"id": "q5", "slice": "upsc/hi", "question": "केंद्र और राज्यों के बीच विधायी विषयों का बंटवारा कहां मिलता है?", "relevant": ["lists"]},
        {"id": "q6", "slice": "upsc/hinglish", "question": "Rajya Sabha ko money bill par sifarish dene ke liye kitne din milte hain?", "relevant": ["money"]},
        {"id": "q7", "slice": "upsc/en", "question": "Compare the role of the Lok Sabha in government confidence and when introducing a Money Bill.", "relevant": ["cabinet", "money"]},
    ],
}
MODELS = [
    "BAAI/bge-small-en-v1.5", "BAAI/bge-m3",
    "Qwen/Qwen3-Embedding-0.6B", "Qwen/Qwen3-Embedding-8B",
]
INSTRUCTION = "Find a course passage that answers the student's study question."


def score(rankings, queries):
    totals = {}
    for ranking, row in zip(rankings, queries, strict=True):
        relevant = set(row["relevant"])
        best = sum(1 / math.log2(i + 2) for i in range(min(5, len(relevant))))
        gained = sum(1 / math.log2(i + 2) for i, key in enumerate(ranking[:5]) if key in relevant)
        totals.setdefault(row["slice"], []).append(
            (gained / best, len(set(ranking[:20]) & relevant) / len(relevant), int(relevant <= set(ranking[:5])))
        )
    return {
        label: {"n": len(values), **{name: sum(column) / len(values) for name, column in zip(
            ("ndcg_at_5", "recall_at_20", "all_evidence_at_5"), zip(*values)
        )}}
        for label, values in totals.items()
    }


def main():
    if Path("/kaggle/working").is_dir():
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "-q", "sentence-transformers==5.1.2", "transformers==4.57.3"],
            check=True,
        )
    import gc
    import re

    import numpy as np
    import torch
    from huggingface_hub import HfApi, snapshot_download
    from sentence_transformers import CrossEncoder, SentenceTransformer

    path = os.getenv("BENCHMARK_DATA")
    benchmark = json.loads(Path(path).read_text(encoding="utf-8")) if path else SMOKE
    output = Path(os.getenv("BENCHMARK_OUTPUT", "/kaggle/working/metrics.json" if Path("/kaggle/working").is_dir() else "benchmark/results/metrics.json"))
    output.parent.mkdir(parents=True, exist_ok=True)
    queries = benchmark["queries"]
    documents = benchmark["passages"]
    keys = list(documents)
    question_texts = [q["question"] for q in queries]
    device = "cuda" if torch.cuda.is_available() else "cpu"
    report = {
        "kind": "labelled" if path else "synthetic smoke test",
        "device": torch.cuda.get_device_name(0) if device == "cuda" else device,
        "models": {},
    }
    candidates = [
        [i for i, key in enumerate(keys) if key.startswith(row.get("source_prefix", ""))]
        for row in queries
    ]
    if any(not set(row["relevant"]) <= {keys[i] for i in group} for row, group in zip(queries, candidates, strict=True)):
        raise ValueError("A relevant passage is outside the query's source scope.")
    query_terms = [set(re.findall(r"\w+", text.lower())) for text in question_texts]
    passage_terms = [set(re.findall(r"\w+", text.lower())) for text in documents.values()]
    lexical = [
        [keys[i] for i in sorted(group, key=lambda i: -len(terms & passage_terms[i])) if terms & passage_terms[i]]
        for terms, group in zip(query_terms, candidates, strict=True)
    ]
    report["lexical"] = score(lexical, queries)
    for model_id in filter(None, os.getenv("BENCHMARK_MODELS", ",".join(MODELS)).split(",")):
        start = time.monotonic()
        model = None
        try:
            revision = (
                Path(snapshot_download(model_id, local_files_only=True)).name
                if os.getenv("HF_HUB_OFFLINE") == "1" else HfApi().model_info(model_id).sha
            )
            kwargs = {"torch_dtype": torch.float16} if device == "cuda" else {}
            model = SentenceTransformer(model_id, revision=revision, model_kwargs=kwargs,
                                        device=device, trust_remote_code=False)
            model.max_seq_length = 512
            texts = question_texts
            if "Qwen3" in model_id:
                texts = [f"Instruct: {INSTRUCTION}\nQuery: {text}" for text in texts]
            if "bge-small" in model_id:
                texts = ["Represent this sentence for searching relevant passages: " + text for text in texts]
            vectors = model.encode(list(documents.values()), batch_size=4, normalize_embeddings=True)
            encoded = model.encode(texts, batch_size=4, normalize_embeddings=True)
            rankings = [
                [keys[i] for i in sorted(group, key=lambda i: -row[i])]
                for row, group in zip(encoded @ vectors.T, candidates, strict=True)
            ]
            hybrid = []
            for lexical_rank, dense_rank in zip(lexical, rankings, strict=True):
                fused = {}
                for ranking in (lexical_rank, dense_rank):
                    for rank, key in enumerate(ranking[:20], 1):
                        fused[key] = fused.get(key, 0) + 1 / (60 + rank)
                hybrid.append(sorted(fused, key=fused.get, reverse=True))
            report["models"][model_id] = {
                "revision": revision, "dimension": vectors.shape[1], "elapsed_seconds": time.monotonic() - start,
                "dense": score(rankings, queries), "hybrid": score(hybrid, queries),
                "retrieved": {q["id"]: rank[:20] for q, rank in zip(queries, hybrid)},
            }
        except Exception as exc:
            report["models"][model_id] = {"error": type(exc).__name__, "detail": str(exc)[:280]}
        finally:
            model = None
            gc.collect()
            if device == "cuda":
                torch.cuda.empty_cache()
            output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            print(model_id, report["models"][model_id].get("error", "complete"), flush=True)
    reranker_id = os.getenv("BENCHMARK_RERANKER", "BAAI/bge-reranker-v2-m3").strip()
    if not reranker_id:
        return
    reranker = None
    try:
        revision = HfApi().model_info(reranker_id).sha
        reranker = CrossEncoder(reranker_id, revision=revision, device=device, max_length=512)
        for data in report["models"].values():
            if "retrieved" not in data:
                continue
            reordered = []
            for row in queries:
                candidates = data["retrieved"][row["id"]]
                pairs = [(row["question"], documents[key]) for key in candidates]
                predictions = reranker.predict(pairs, batch_size=4, show_progress_bar=False)
                reordered.append([candidates[i] for i in np.argsort(-np.asarray(predictions))])
            data["reranked"] = score(reordered, queries)
        report["reranker"] = {"id": reranker_id, "revision": revision}
    except Exception as exc:
        report["reranker"] = {"id": reranker_id, "error": type(exc).__name__, "detail": str(exc)[:280]}
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
