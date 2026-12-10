import json
import logging
import os
import re
from functools import lru_cache
from itertools import zip_longest
from time import sleep
from unicodedata import category
from urllib.request import Request, urlopen

import numpy as np
from httpx2 import HTTPError
from huggingface_hub import InferenceClient, get_token
from tutor.storage import digest, transaction

MODEL = os.getenv("EMBED_MODEL", "Qwen/Qwen3-Embedding-0.6B")
REVISION = os.getenv("EMBED_REVISION") or None
DIM = int(os.getenv("EMBED_DIM", "1024"))
PROVIDER = os.getenv("EMBED_PROVIDER", "deepinfra")
ENDPOINT = os.getenv("EMBED_ENDPOINT")
BGE_SMALL = MODEL == "BAAI/bge-small-en-v1.5"
QWEN = "Qwen3-Embedding" in MODEL
INSTRUCTION = "Find a course passage that answers the student's study question."
HOST = f"tei-{digest(ENDPOINT.encode())[:12]}" if ENDPOINT else f"hf-{PROVIDER}"
INDEX_KEY = f"{MODEL}@{REVISION or 'default'}:{DIM}:v1:{HOST}"
logger = logging.getLogger(__name__)
QUESTION_BOUNDARY = re.compile(
    r"\?\s+(?=\S)|\s+(?:and|also)\s+(?=(?:why|how|what|when|where|which|who|whether|explain|compare|describe|define)\b)",
    re.IGNORECASE,
)
EXERCISE_REFERENCE = re.compile(r"\b(question|example|exercise|problem)\s+(?:#\s*)?([0-9]+(?:\.[0-9]+)*)\b", re.I)
FALLBACK_STOP_WORDS = frozenset(
    "a an and are as at be by can could did do does for from had has have how in is it of on or our should that "
    "the their there this to was were what when where which who why will with would you your previous question "
    "selected topic practice context".split()
)


def lexical_words(text):
    return "".join(char if char.isalnum() or char == "_" or category(char).startswith("M") else " "
                   for char in text).split()


def fallback_keywords(text):
    return " ".join(word for word in lexical_words(text) if word.casefold() not in FALLBACK_STOP_WORDS)


@lru_cache(maxsize=1)
def hosted_client():
    if not (token := get_token()):
        raise RuntimeError("Configure HF_TOKEN or sign in with the Hugging Face CLI.")
    return InferenceClient(model=MODEL, provider=PROVIDER, token=token, timeout=25)


def hosted_embeddings(texts):
    for attempt in range(2):
        try:
            return hosted_client().feature_extraction(texts)
        except HTTPError as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if attempt or (status is not None and status < 500):
                raise RuntimeError("Hugging Face embedding request failed.") from exc
            sleep(0.25)


def prewarm():
    try:
        embed(["Syllabus reading"], query=True)
    except Exception as exc:
        logger.warning("Embedding prewarm failed: %s", type(exc).__name__)
        return False
    return True


def embed(texts: list[str], *, query=False):
    if query and BGE_SMALL:
        texts = ["Represent this sentence for searching relevant passages: " + t for t in texts]
    if query and QWEN:
        texts = [f"Instruct: {INSTRUCTION}\nQuery: {t}" for t in texts]
    if ENDPOINT:
        headers = {"Content-Type": "application/json"}
        if token := os.getenv("HF_TOKEN"):
            headers["Authorization"] = f"Bearer {token}"
        with urlopen(Request(ENDPOINT, json.dumps({"inputs": texts}).encode(), headers), timeout=25) as response:
            vectors = np.array(json.load(response), dtype=np.float32)
    else:
        vectors = np.asarray(hosted_embeddings(texts), dtype=np.float32)
    if vectors.ndim != 2 or vectors.shape[0] != len(texts) or vectors.shape[1] < DIM:
        raise ValueError("Unexpected embedding shape")
    vectors = vectors[:, :DIM]
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    if not np.isfinite(vectors).all() or (norms == 0).any():
        raise ValueError("Invalid embedding values")
    return vectors / norms


def vector_sql(vector):
    return json.dumps(vector.tolist(), separators=(",", ":"))


def index_for(version):
    if version["index_key"] == INDEX_KEY:
        return "base"
    with transaction() as db:
        ready = db.execute(
            "SELECT 1 FROM edition_indexes WHERE edition=%s AND index_key=%s", (version["id"], INDEX_KEY)
        ).fetchone()
    return "alternate" if ready else None


def load_passages(version, ids, as_of):
    with transaction() as db:
        rows = db.execute("""
            SELECT p.id,p.body,p.locator,p.topics,s.title,s.scope,s.effective,s.expires
            FROM passages p JOIN available_sources s ON s.id=p.source
            WHERE s.version=%s AND p.id=ANY(%s::uuid[])
              AND (s.effective IS NULL OR s.effective<=%s) AND (s.expires IS NULL OR s.expires>=%s)
        """, (version, ids, as_of, as_of)).fetchall()
    by_id = {row["id"]: row for row in rows}
    return [by_id[key] for key in ids if key in by_id]


def search(version, text, *, limit=8, use_dense=True, alternate=False, topic=None, as_of=None):
    question, separator, context = text.partition("\n")
    parts = [part.strip(" ,;") for part in QUESTION_BOUNDARY.split(question, maxsplit=2)]
    queries = [text]
    if len(parts) > 1 and all(len(lexical_words(part)) >= 3 for part in parts):
        queries.extend(part + separator + context for part in parts)
    vectors = [None] * len(queries)
    if use_dense:
        try:
            vectors = [vector_sql(vector) for vector in embed(queries, query=True)]
        except (OSError, RuntimeError, ValueError):
            pass
    rankings = [ranked_search(version, query, vector, limit, use_dense, alternate, topic, as_of)
                for query, vector in zip(queries, vectors, strict=True)]
    if len(rankings) == 1:
        return rankings[0]

    merged = {}
    for group in zip_longest(*rankings):
        for row in group:
            if row is not None:
                retained = merged.setdefault(row["id"], row)
                for hit in ("dense_hit", "lexical_hit"):
                    retained[hit] = bool(retained.get(hit) or row.get(hit))
    return list(merged.values())[:limit]


def ranked_search(version, text, dense, limit, use_dense, alternate, topic, as_of):
    terms = " | ".join(lexical_words(text.casefold())[:60])
    base = """
        SELECT p.id, p.source, p.ordinal, p.body, p.locator, p.topics, p.terms,
               s.title, s.scope, s.effective, s.expires
        FROM passages p JOIN available_sources s ON s.id=p.source
        WHERE s.version=%s
    """
    filters = (version,)
    if as_of is None:
        base += " AND (s.effective IS NULL OR s.effective<=CURRENT_DATE)"
    else:
        base += " AND (s.effective IS NULL OR s.effective<=%s) AND (s.expires IS NULL OR s.expires>=%s)"
        filters = (version, as_of, as_of)
    order = "ts_rank_cd(terms, to_tsquery('simple', %s)) DESC, id"
    keyword_params = (terms, terms)
    if not use_dense:
        order = ("(to_tsvector('simple', locator) @@ phraseto_tsquery('simple', %s)) DESC, "
                 "(terms @@ phraseto_tsquery('simple', %s)) DESC, "
                 "ts_rank_cd(terms, to_tsquery('simple', %s)) DESC, title, ordinal, id")
        keyword_params = (terms, text, text, terms)
    ranks = {}
    with transaction() as db:
        keyword = db.execute(
            f"""SELECT * FROM ({base}) p WHERE terms @@ to_tsquery('simple', %s)
                ORDER BY {order} LIMIT 20""",
            (*filters, *keyword_params),
        ).fetchall() if terms else []
        neighbors = []
        exact = []
        if reference := EXERCISE_REFERENCE.search(text.partition("\n")[0]):
            label, number = reference.groups()
            pattern = rf"\m{label}[[:space:]]+{re.escape(number)}\M(?!\.[0-9])"
            exact = db.execute(
                f"""SELECT * FROM ({base}) p WHERE scope='reading' AND body ~* %s
                    ORDER BY title,ordinal,id LIMIT 3""", (*filters, pattern),
            ).fetchall()
        if dense:
            if alternate:
                neighbors = db.execute(
                    f"""SELECT base.*, pe.embedding <=> %s::vector AS distance
                        FROM ({base}) base JOIN passage_embeddings pe ON base.id=pe.passage
                        WHERE pe.index_key=%s ORDER BY distance, base.id LIMIT 20""",
                    (dense, *filters, INDEX_KEY),
                ).fetchall()
            else:
                neighbors = db.execute(
                    f"""SELECT base.*, p.embedding <=> %s::vector AS distance
                        FROM ({base}) base JOIN passages p USING (id)
                        ORDER BY distance, base.id LIMIT 20""",
                    (dense, *filters),
                ).fetchall()
    for result in (keyword, neighbors):
        for rank, row in enumerate(result, start=1):
            item = ranks.setdefault(row["id"], [row, 0.0])
            item[1] += 1 / (60 + rank)
    literal_hits = {row["id"] for row in keyword}
    dense_hits = {row["id"] for row in neighbors}
    fused = sorted(ranks.values(), key=lambda pair: -(pair[1] + (0.004 if topic in pair[0]["topics"] else 0)))[:20]
    ranked = [
        {**row, "lexical_hit": row["id"] in literal_hits, "dense_hit": row["id"] in dense_hits}
        for row, _ in fused[:limit]
    ]
    if exact:
        exact_ids = {row["id"] for row in exact}
        ranked = ([{**row, "lexical_hit": True, "dense_hit": row["id"] in dense_hits} for row in exact]
                  + [row for row in ranked if row["id"] not in exact_ids])[:limit]
    if not ranked or not use_dense:
        return ranked
    candidate = ranked[0]
    with transaction() as db:
        nearby = db.execute(
            f"""SELECT * FROM ({base}) p WHERE source=%s AND ordinal BETWEEN %s AND %s AND ordinal<>%s
                ORDER BY ordinal""",
            (*filters, candidate["source"], candidate["ordinal"] - 1, candidate["ordinal"] + 1, candidate["ordinal"]),
        ).fetchall()
    used = {row["id"] for row in ranked}
    section = candidate["body"].split("\n", 1)[0]
    pdf_section = section.startswith("Section: ") and candidate["locator"] == f"Page {candidate['ordinal']}"
    return ranked + [row for row in nearby if row["id"] not in used and (
        row["locator"] == candidate["locator"] or pdf_section and row["locator"] == f"Page {row['ordinal']}"
        and row["body"].split("\n", 1)[0] == section
    )]
