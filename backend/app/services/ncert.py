"""Route and retrieve approved NCERT evidence in Supabase."""
import json
import logging
import os
import re
from functools import lru_cache
from pathlib import Path
from threading import Lock
from urllib.parse import urldefrag, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ..db import engine
from ..request_log import logged
from ..schemas import Chapter, ChapterTopics, Material, Resource
from . import math_text

COURSE_ID = "ncert"
COURSE_TITLE = "NCERT Classes 6–10 · Maths and Science"
RELEASE = "3371af5f8052352316dad173"
MODEL = "Qwen/Qwen3-Embedding-0.6B"
REVISION = "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3"
QUERY_PREFIX = "Instruct: Given a question, retrieve relevant passages that answer the question\nQuery: "
EMBEDDING_DIMENSION = 1024
# shortcut: these scores come from a small routing benchmark, recalibrate on fresh student queries.
MIN_SCORE = 0.60
PREREQUISITE_MIN_SCORE = 0.45   # shortcut: passage-to-passage similarity; 0.55 found nothing (best match 0.497), not yet calibrated on the corpus
FOLLOWUP_MIN_SCORE = 0.35       # shortcut: message-to-active-passage similarity for follow-ups, not yet calibrated
CHAPTER_MARGIN = 0.025
# Score bands for opening a topic, from the 29 Nov retrieval calibration (170 queries). The scores
# are specific to this encoder and release: recalibrate when either changes.
HIGH_SCORE = 0.675              # at or above: open the topic directly
RECOVERY_MIN_SCORE = 0.55       # MIN_SCORE down to this: only inside a known class and subject, and only after the
                                # learner confirms the topic (it recovered real evidence, e.g. q124 at 0.589)
GRAPH_COURSE_KEY = "ncert-class-6-10-maths-science"   # learning_graph run built over the whole corpus
log = logging.getLogger(__name__)
_info_log = logging.getLogger("uvicorn.error")  # info lines show under uvicorn; no app logging config exists
_encoder_lock = Lock()

_ELIGIBLE = """
        FROM ncert_research.passages p
        JOIN ncert_research.releases r USING (release_id)
        WHERE p.release_id = :release
          AND r.review_status = 'approved'
          AND r.embedding_model = :model AND r.embedding_revision = :revision
          AND p.review_status = 'approved'
          AND NOT p.review_flags && ARRAY['answer_risk', 'replacement_character']
          AND btrim(p.heading) !~* '^(ans(wer)?s?|solutions?)([.:[:space:]]|$)'
          AND btrim(p.heading) !~* '^(a note to the reader|preface|foreword|table of contents|acknowledg(e)?ments)$'
          AND length(btrim(regexp_replace(p.content, :image_pattern, '', 'g'))) >= 80
          AND NOT (p.passage_id = ANY(CAST(:answer_pages AS text[])))   -- solution sections (ANSWER_PAGES)
          AND (CAST(:grade AS smallint) IS NULL OR p.grade = :grade)
          AND (CAST(:subject AS text) IS NULL OR p.subject = :subject)
          AND (CAST(:book_code AS text) IS NULL OR p.book_code = :book_code)
          AND (CAST(:chapter AS integer) IS NULL OR p.chapter = :chapter)
"""
# Topics are the passage headings of each chapter, shown as public.ncert_topics says (label, position, hidden);
# headings it does not list come after, in page order.
_CATALOGUE = text("""
    WITH headings AS (
        SELECT p.grade, p.subject, p.book_code, p.chapter, p.heading, min(p.physical_page) AS first_page
""" + _ELIGIBLE + """
        GROUP BY p.grade, p.subject, p.book_code, p.chapter, p.heading
    )
    SELECT h.grade, h.subject, h.book_code, h.chapter,
           array_agg(h.heading ORDER BY t.position NULLS LAST, h.first_page, h.heading) AS topics,
           json_object_agg(h.heading, t.label) FILTER (WHERE t.label IS NOT NULL) AS topic_labels
    FROM headings h
    LEFT JOIN public.ncert_topics t ON t.book_code = h.book_code AND t.chapter = h.chapter AND t.heading = h.heading
    WHERE t.hidden IS NOT TRUE
    GROUP BY h.grade, h.subject, h.book_code, h.chapter
    ORDER BY h.book_code, h.chapter
""")
_PASSAGE_FIELDS = """
    p.passage_id, p.grade, p.subject, p.book_code, p.chapter, p.heading,
    p.physical_page, p.source_url, p.content
"""
_TOPIC_PASSAGE = text("SELECT " + _PASSAGE_FIELDS + _ELIGIBLE + """
    AND p.heading = :heading
    ORDER BY p.physical_page, (position(p.heading in split_part(ltrim(p.content), chr(10), 1)) > 0) DESC,
             p.passage_id
    LIMIT :limit
""")
_BY_ID = text("SELECT " + _PASSAGE_FIELDS + _ELIGIBLE + " AND p.passage_id = :passage_id LIMIT 1")
_PASSAGES = text("""
    WITH eligible AS (
        SELECT """ + _PASSAGE_FIELDS + """,
               p.embedding <=> CAST(:embedding AS vector) AS distance
""" + _ELIGIBLE + """
    ), ranked AS (
        SELECT *, row_number() OVER (
            PARTITION BY grade, subject, book_code, chapter ORDER BY distance, passage_id
        ) AS position
        FROM eligible
    )
    SELECT *, 1 - distance AS score FROM ranked
    WHERE position <= :per_chapter
    ORDER BY distance, passage_id
    LIMIT :limit
""")
# Earlier topics (lower class, earlier chapter, or earlier in the same chapter) closest in meaning to one passage.
# Fallback when the learning graph has no concept for a topic: derived at run time from the stored embeddings.
_PREREQUISITES = text("""
    WITH eligible AS (
        SELECT """ + _PASSAGE_FIELDS + """,
               1 - (p.embedding <=> (SELECT c.embedding FROM ncert_research.passages c
                                     WHERE c.release_id = :release AND c.passage_id = :passage_id)) AS score
""" + _ELIGIBLE + """
          AND p.passage_id <> :passage_id
          AND p.heading <> :heading
          AND (p.grade, p.book_code, p.chapter, p.physical_page)
              < (CAST(:cur_grade AS smallint), CAST(:cur_book AS text), CAST(:cur_chapter AS integer),
                 CAST(:cur_page AS integer))
    ), ranked AS (
        SELECT *, row_number() OVER (PARTITION BY grade, book_code, chapter ORDER BY score DESC, passage_id) AS position
        FROM eligible
    )
    SELECT * FROM ranked WHERE position = 1 AND score >= :min_score
    ORDER BY score DESC, passage_id
    LIMIT :limit
""")
# Prerequisites from the learning graph (learning_graph schema, built from this release). The current topic's
# concepts are the graph nodes whose evidence quotes a chunk under the same heading; each approved edge into one of
# them names a prerequisite concept, and that concept's own evidence passages are the topics to step back to.
# Only topics before this one are offered: a lower class, another book of the same class, or earlier in this book.
# One row per topic, strongest edge first.
# The graph run to read: the newest whole-corpus run built from this release that has approved edges,
# or the run graph_run() names. Shared with ncert_graph.
GRAPH_RUN = """
    run AS (
        SELECT g.run_id FROM learning_graph.graph_runs g
        WHERE g.course_key = :course_key AND g.metadata->'source_scope'->>'release' = :release
          AND (CAST(:run_id AS text) IS NULL OR g.run_id = :run_id)
          AND EXISTS (SELECT 1 FROM learning_graph.prerequisite_edges e
                      WHERE e.run_id = g.run_id AND e.review_status = 'approved')
        ORDER BY g.created_at DESC
        LIMIT 1
    )"""
_GRAPH_PREREQUISITES = text("""
    WITH """ + GRAPH_RUN + """, here AS (
        SELECT DISTINCT n.concept_id, n.name
        FROM run JOIN learning_graph.graph_nodes n ON n.run_id = run.run_id
        CROSS JOIN LATERAL jsonb_array_elements(n.evidence) ev
        JOIN ncert_research.passages c ON c.release_id = :release AND c.passage_id = ev->>'source_id'
        WHERE c.book_code = :cur_book AND c.chapter = :cur_chapter AND c.heading = :heading
    ), needed AS (
        SELECT e.prerequisite_id, e.confidence, e.reason, h.name AS for_concept
        FROM run JOIN learning_graph.prerequisite_edges e ON e.run_id = run.run_id
        JOIN here h ON h.concept_id = e.concept_id
        WHERE e.review_status = 'approved'
          AND e.prerequisite_id NOT IN (SELECT concept_id FROM here)
    ), sources AS (
        SELECT n.concept_id, n.name AS concept, d.reason, d.for_concept, d.confidence, ev->>'source_id' AS passage_id
        FROM needed d
        JOIN run ON true
        JOIN learning_graph.graph_nodes n ON n.run_id = run.run_id AND n.concept_id = d.prerequisite_id
        CROSS JOIN LATERAL jsonb_array_elements(n.evidence) ev
    ), eligible AS (
        SELECT """ + _PASSAGE_FIELDS + _ELIGIBLE + """
          AND p.passage_id IN (SELECT passage_id FROM sources)
          AND (p.grade < CAST(:cur_grade AS smallint)          -- a lower class, or the same class in another book,
               OR (p.grade = CAST(:cur_grade AS smallint)      -- or earlier in this book: never a later chapter
                   AND (p.book_code <> :cur_book
                        OR (p.chapter, p.physical_page) <= (CAST(:cur_chapter AS integer), CAST(:cur_page AS integer)))))
          AND NOT (p.book_code = :cur_book AND p.chapter = :cur_chapter AND p.heading = :heading)
    ), per_concept AS (      -- one topic per prerequisite concept: a teaching section before a summary or exercise
        SELECT p.*, s.concept_id, s.concept, s.reason, s.for_concept, s.confidence AS score,
               row_number() OVER (PARTITION BY s.concept_id
                                  ORDER BY s.confidence DESC,
                                           p.heading ~* '(summary|exercise|what have we (discussed|learnt))',
                                           p.physical_page, p.passage_id) AS position
        FROM sources s JOIN eligible p ON p.passage_id = s.passage_id
    ), per_topic AS (
        SELECT *, row_number() OVER (PARTITION BY book_code, chapter, heading
                                     ORDER BY score DESC, passage_id) AS topic_position
        FROM per_concept WHERE position = 1
    )
    SELECT * FROM per_topic WHERE topic_position = 1
    ORDER BY score DESC, grade, book_code, chapter, physical_page, passage_id
    LIMIT :limit
""")
# The graph concepts of one topic: nodes whose evidence quotes a chunk under that heading (as `here` above).
_TOPIC_CONCEPTS = text("""
    WITH """ + GRAPH_RUN + """
    SELECT DISTINCT n.concept_id
    FROM run JOIN learning_graph.graph_nodes n ON n.run_id = run.run_id
    CROSS JOIN LATERAL jsonb_array_elements(n.evidence) ev
    JOIN ncert_research.passages c ON c.release_id = :release AND c.passage_id = ev->>'source_id'
    WHERE c.book_code = :cur_book AND c.chapter = :cur_chapter AND c.heading = :heading
    ORDER BY n.concept_id
""")
# The passage to open for one graph concept: one of its evidence passages, a teaching section before a summary or
# exercise, earliest in the textbooks. Adds the concept's name.
_CONCEPT_PASSAGE = text("WITH " + GRAPH_RUN + """, quoted AS (
        SELECT n.name, e->>'source_id' AS passage_id
        FROM run JOIN learning_graph.graph_nodes n ON n.run_id = run.run_id AND n.concept_id = :concept_id
        CROSS JOIN LATERAL jsonb_array_elements(n.evidence) e
    )
    SELECT """ + _PASSAGE_FIELDS + """, (SELECT name FROM quoted LIMIT 1) AS concept""" + _ELIGIBLE + """
      AND p.passage_id IN (SELECT passage_id FROM quoted)
    ORDER BY p.heading ~* '(summary|exercise|what have we (discussed|learnt))', p.grade, p.book_code, p.chapter,
             p.physical_page, p.passage_id
    LIMIT 1
""")
_SIMILARITY = text("""
    SELECT 1 - (p.embedding <=> CAST(:embedding AS vector)) AS score
""" + _ELIGIBLE + """
    AND p.passage_id = :passage_id
""")
_CHUNK_SCORES = text("""
    SELECT p.passage_id, 1 - (p.embedding <=> CAST(:embedding AS vector)) AS score
""" + _ELIGIBLE + """
    AND p.passage_id = ANY(:passage_ids)
""")
_IMAGE = r"!\[[^]]*\]\([^)]*\)"


def _answer_pages() -> list[str]:
    """Passage ids of the solution sections bundled into the chapter PDFs (the Class 6-8 maths books), which the
    release's answer_risk flag and heading filter miss (e.g. calibration q102). Made by eval/ncert/find_answer_pages.py
    for one release: a list made for another release is ignored, with a warning."""
    path = Path(__file__).with_name("ncert_answer_pages.json")
    if not path.exists():
        return []
    listed = json.loads(path.read_text(encoding="utf-8"))
    if listed.get("release") != RELEASE:
        log.warning("ncert_answer_pages.json is for release %s, not %s: answer pages are not excluded. "
                    "Rerun eval/ncert/find_answer_pages.py.", listed.get("release"), RELEASE)
        return []
    return [pid for section in listed["sections"] for pid in section["passage_ids"]]


ANSWER_PAGES = _answer_pages()
# Titles follow the indexed PDFs in the corpus inventory.
_CHAPTER_TITLES = json.loads(Path(__file__).with_name("ncert_chapter_titles.json").read_text(encoding="utf-8"))


def configured() -> bool:
    # The corpus lives in the ncert_research schema of the app's own DATABASE_URL database.
    return os.getenv("NCERT_ENABLED", "").lower() in ("1", "true", "yes")


@lru_cache(maxsize=1)
def _encoder():
    import torch
    from transformers import AutoModel, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(MODEL, revision=REVISION, padding_side="left")
    model = AutoModel.from_pretrained(MODEL, revision=REVISION, use_safetensors=True).eval()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model.to(device)
    model.config.use_cache = False
    return tokenizer, model, device


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _remote_embedding(query: str, url: str, key: str) -> list[float]:
    target = urlsplit(url)
    if (target.scheme != "https" or not target.hostname or target.username is not None
            or target.password is not None or target.query or target.fragment
            or not re.fullmatch(r"[!-~]{1,512}", key)):
        raise ValueError("Configure a valid NCERT embedding HTTPS URL and API key.")

    request = Request(f"{url.rstrip('/')}/embed", data=json.dumps({"query": query}).encode(),
                      headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    with logged(build_opener(_NoRedirect()).open)(request, timeout=25) as response:
        result = json.loads(response.read(65536))
    if not isinstance(result, dict) or result.get("model") != MODEL or result.get("revision") != REVISION:
        raise ValueError("The NCERT embedding model does not match the corpus.")
    vector = result.get("embedding")
    if (not isinstance(vector, list) or len(vector) != EMBEDDING_DIMENSION
            or any(type(value) not in (int, float) or not -1 <= value <= 1 for value in vector)
            or abs(sum(value * value for value in vector) - 1) > 0.001):
        raise ValueError("The NCERT embedding vector is invalid.")
    return vector


def embed(query: str) -> list[float]:
    url = os.getenv("NCERT_EMBEDDING_URL", "").strip()
    key = os.getenv("NCERT_EMBEDDING_API_KEY", "")
    if url or key or os.getenv("APP_ENV", "").strip().lower() == "production":
        return _remote_embedding(query, url, key)

    import torch

    with _encoder_lock:
        tokenizer, model, device = _encoder()
    inputs = tokenizer(QUERY_PREFIX + query, truncation=True, max_length=2048,
                       return_tensors="pt").to(device)
    with torch.inference_mode():
        hidden = model(**inputs).last_hidden_state[:, -1].float()
        return torch.nn.functional.normalize(hidden, dim=1)[0].tolist()


def _query(statement, scope: dict, **extra) -> list[dict]:
    if not configured():
        raise HTTPException(503, "NCERT retrieval is not configured.")
    params = {key: scope.get(key) for key in ("grade", "subject", "book_code", "chapter")}
    params.update(release=RELEASE, revision=REVISION, model=MODEL, image_pattern=_IMAGE, answer_pages=ANSWER_PAGES, **extra)
    try:
        with engine.begin() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            conn.execute(text("SET LOCAL statement_timeout = '12s'"))
            conn.execute(text("SET LOCAL search_path = pg_catalog, extensions, public"))
            return [dict(row) for row in conn.execute(statement, params).mappings()]
    except (SQLAlchemyError, OSError, ValueError) as error:
        log.warning("NCERT database unavailable (%s)", type(error).__name__)
        raise HTTPException(503, "The NCERT evidence database is unavailable.") from None


def catalogue(grade: int, subject: str) -> list[ChapterTopics]:
    chapters = _query(_CATALOGUE, {"grade": grade, "subject": subject})
    for chapter in chapters:
        chapter["title"] = _CHAPTER_TITLES.get(chapter["book_code"], {}).get(str(chapter["chapter"]))
        chapter["topic_labels"] = chapter.get("topic_labels") or {}
    return [ChapterTopics.model_validate(chapter) for chapter in chapters]


def topic_passage(scope: dict, heading: str) -> dict | None:
    if any(scope.get(field) is None for field in ("grade", "subject", "book_code", "chapter")):
        return None
    limit = _topic_passage_limit()
    rows = _query(_TOPIC_PASSAGE, scope, heading=heading, limit=limit)
    log.warning("topic_passage SQL (%d rows):\n%s;", len(rows), _runnable_sql(_TOPIC_PASSAGE, scope, heading=heading, limit=limit))
    if not rows:
        return None
    # The first chunk opens the topic and keeps its id, page and link; later chunks extend its text. The chunks are
    # kept too, so the reply writer can be given the ones that fit the learner's message (focus()).
    return {**rows[0], "content": "\n\n".join(row["content"] for row in rows),
            "chunks": [{"passage_id": row["passage_id"], "physical_page": row["physical_page"],
                        "content": row["content"]} for row in rows]}


def scoped(filters: dict) -> bool:
    """Whether a search was limited to one class and subject."""
    return bool(filters.get("grade") and filters.get("subject"))


def band(score: float, is_scoped: bool) -> str:
    """How a topic found with `score` may be opened:
      "open"    - directly (HIGH_SCORE or more, or MIN_SCORE or more inside a known class and subject);
      "confirm" - ask the learner first ("Do you mean ...?"): MIN_SCORE to HIGH_SCORE with no known class and
                  subject, where a wrong pick is likelier, or RECOVERY_MIN_SCORE to MIN_SCORE inside a known one;
      "none"    - not a match.
    The calibration found that raising the floor to HIGH_SCORE cut wrong picks from 5 to 1 of 21 but held 7 more
    good ones; asking keeps the good ones and stops the wrong ones."""
    if score >= HIGH_SCORE or (score >= MIN_SCORE and is_scoped):
        return "open"
    if score >= MIN_SCORE or (score >= RECOVERY_MIN_SCORE and is_scoped):
        return "confirm"
    return "none"


# "A vs B", "difference between A and B", "compare A and/with/to B", "how is A different from B".
_COMPARISON = [re.compile(pattern, re.I) for pattern in (
    r"\bdiff(?:erence|erences|er)\s+between\s+(?P<a>.+?)\s+and\s+(?P<b>.+)",
    r"\bcompare\s+(?P<a>.+?)\s+(?:and|with|to)\s+(?P<b>.+)",
    r"\bhow\s+(?:is|are|does|do)\s+(?P<a>.+?)\s+differ(?:ent)?\s+from\s+(?P<b>.+)",
    r"^(?:explain\s+)?(?P<a>.+?)\s+(?:vs\.?|versus|compared\s+(?:to|with))\s+(?P<b>.+)",
)]
_FILLER = re.compile(r"^(?:the|a|an|explain|what(?:'s| is| are))\s+", re.I)
_QUALIFIER = re.compile(r"\s+(?:in|for|of|when|at|during|on)\s+.*$", re.I)


def comparison_sides(query: str) -> tuple[str, str] | None:
    """The two things a comparison question asks about, each to be searched on its own; None for any other message.
    The calibration found one search per side put both sides in the evidence for 6/6 comparisons, against 1/6 for
    the whole question. A side borrows the other's head noun when it has none ("simple and compound interest" ->
    "simple interest", "Newton's second versus third law" -> "Newton's second law"). Sides without a word, such as
    "the difference between 45 and 18", are a sum, not a comparison."""
    for pattern in _COMPARISON:
        found = pattern.search(query.strip().rstrip("?.! "))
        if not found:
            continue
        a, b = (_FILLER.sub("", found[side].strip(" ,;:")) for side in ("a", "b"))
        if not all(re.search(r"[a-z]{3}", side, re.I) for side in (a, b)) or a.casefold() == b.casefold():
            return None
        head = _QUALIFIER.sub("", b).split()
        if len(head) >= 2 and len(a.split()) <= 2 and head[-1].casefold() not in a.casefold().split():
            a = f"{a} {head[-1]}"
        return a, b
    return None


def rank_sides(sides: tuple[str, str], scope: dict) -> list[dict] | None:
    """The best passage for each side, or None unless every side has one that band() would open without asking
    (a comparison is not worth a "Do you mean ...?" per side; the whole question is searched instead)."""
    is_scoped = scoped(scope)
    picked = []
    for side in sides:
        rows = rank(side, scope, limit=1)
        if not rows or band(rows[0]["score"], is_scoped) != "open":
            return None
        picked.append(rows[0])
    return picked


def comparison_passage(rows: list[dict]) -> dict:
    """One passage to teach a comparison from: the shared passage when both sides found the same one (a summary
    that states both), else each side's passage under its own heading. Identity (chapter, concept, citation) is
    the first side's; "sides" keeps both so a follow-up can reopen them (tutor._current_passage)."""
    if len({row["passage_id"] for row in rows}) == 1:
        return rows[0]
    content = "\n\n".join(f"### {topic_title(row['heading'])} (Class {row['grade']} {row['subject']}, "
                          f"chapter {row['chapter']})\n\n{row['content']}" for row in rows)
    first = {key: value for key, value in rows[0].items() if key != "chunks"}
    return {**first, "content": content, "sides": rows}


def evidence_min_score() -> float:
    """How close in meaning a chunk of the open topic must be to the learner's message to be kept
    (NCERT_EVIDENCE_MIN_SCORE, default 0.55: the lower band of the 29 Nov calibration, for a search already inside
    the known topic). The closest chunk is always kept."""
    try:
        return float(os.getenv("NCERT_EVIDENCE_MIN_SCORE", "0.55"))
    except ValueError:
        return 0.55


def _chunk_scores(passage: dict, query: str) -> dict[str, float]:
    """Cosine similarity between `query` and each chunk of a topic, by passage id."""
    try:
        vector = embed(query)
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        log.warning("NCERT encoder unavailable (%s: %s)", type(error).__name__, error)
        raise HTTPException(503, "The NCERT question encoder is unavailable.") from None
    ids = [chunk["passage_id"] for chunk in passage["chunks"]]
    rows = _query(_CHUNK_SCORES, chapter_of(passage).model_dump(), embedding=str(vector), passage_ids=ids)
    return {row["passage_id"]: float(row["score"]) for row in rows}


def focus(passage: dict, query: str) -> tuple[dict, str]:
    """The passage with only the chunks relevant to `query`, and what was kept ("" when it is unchanged).

    A whole topic (topic_passage, up to NCERT_TOPIC_PASSAGES chunks) may hold parts that do not bear on the learner's
    message, such as an opening activity. Every chunk scoring at least evidence_min_score() against `query` is kept,
    and always the closest one, in page order and whole: a narrow question gets one or two chunks, a broad one the
    whole topic. A vague message ("ok", "explain that again") matches no chunk well (best below
    FOLLOWUP_MIN_SCORE), so the whole topic is kept, as it is when the encoder is down. One chunk is unchanged."""
    chunks = passage.get("chunks") or []
    if len(chunks) < 2 or not query.strip():
        return passage, ""
    try:
        scores = _chunk_scores(passage, query)
    except HTTPException:
        return passage, f"the whole topic, {len(chunks)} parts (the encoder was unavailable)"
    best = max(scores.values(), default=0.0)
    if best < FOLLOWUP_MIN_SCORE:
        return passage, f"the whole topic, {len(chunks)} parts (no part matched the message well, best {best:.2f})"
    cutoff = evidence_min_score()
    chosen = [c for c in chunks if scores.get(c["passage_id"], -1.0) >= cutoff or scores.get(c["passage_id"]) == best]
    if len(chosen) == len(chunks):
        return passage, f"the whole topic, {len(chunks)} parts (all matched the message)"
    return ({**passage, "content": "\n\n".join(c["content"] for c in chosen), "chunks": chosen},
            f"{len(chosen)} of {len(chunks)} parts, those matching the message (score {cutoff:.2f} or more, "
            f"best {best:.2f})")


def _runnable_sql(statement, scope: dict, **extra) -> str:
    """Debug aid: the statement with its values inlined, ready to paste into the SQL editor. The answer-page id list
    is elided (hundreds of ids, in ncert_answer_pages.json), like the query embedding."""
    params = {key: scope.get(key) for key in ("grade", "subject", "book_code", "chapter")}
    params.update(release=RELEASE, revision=REVISION, model=MODEL, image_pattern=_IMAGE,
                  answer_pages=f"<{len(ANSWER_PAGES)} answer-page ids from ncert_answer_pages.json>", **extra)
    return str(statement.bindparams(**params).compile(dialect=engine.dialect, compile_kwargs={"literal_binds": True}))


def _topic_passage_limit() -> int:
    """How many chunks of one topic to teach from (NCERT_TOPIC_PASSAGES, default 5)."""
    try:
        return max(1, int(os.getenv("NCERT_TOPIC_PASSAGES", "5")))
    except ValueError:
        return 5


def chapter_title(scope: dict) -> str:
    return _CHAPTER_TITLES.get(scope.get("book_code"), {}).get(str(scope.get("chapter")), "") or ""


def book_of(code: str) -> tuple[int, str] | None:
    """The class and subject of an NCERT book code, None for a code that is not one. Codes start with the class
    (f = 6 ... j = 10); maths books are gp/mh, science cu/sc (e.g. jemh1 is Class 10 maths)."""
    if len(code) < 4 or not "f" <= code[0] <= "j":
        return None
    subject = {"gp": "maths", "mh": "maths", "cu": "science", "sc": "science"}.get(code[2:4])
    return (ord(code[0]) - ord("a") + 1, subject) if subject else None


def chapter_count(grade: int, subject: str) -> int:
    """Chapters in a class and subject across its books, from the titles file (0 if it lists none)."""
    return sum(len(titles) for code, titles in _CHAPTER_TITLES.items() if book_of(code) == (grade, subject))


def topic_title(heading: str) -> str:
    return math_text.readable(re.sub(r"^\s*\d+(?:\.\d+)+\.?\s+", "", heading)).strip()


def cited_passage(chapter: dict, passage_id: str) -> dict | None:
    rows = _query(_BY_ID, chapter, passage_id=passage_id)
    return rows[0] if rows else None


def rank(query: str, scope: dict, limit: int = 5, *, chapters: bool = False) -> list[dict]:
    if not configured():
        raise HTTPException(503, "NCERT retrieval is not configured.")
    try:
        vector = embed(query)
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        log.warning("NCERT encoder unavailable (%s: %s)", type(error).__name__, error)
        raise HTTPException(503, "The NCERT question encoder is unavailable.") from None
    params = dict(limit=limit, per_chapter=1 if chapters else limit)
    rows = _query(_PASSAGES, scope, embedding=str(vector), **params)
    # The vector is elided (thousands of floats); swap in a real embedding to run it by hand.
    _info_log.info("rank SQL (%d rows) for %r:\n%s;", len(rows), query,
                   _runnable_sql(_PASSAGES, scope, embedding=f"<query embedding, {len(vector)} dims>", **params))
    return rows


def similarity(query: str, chapter: dict, passage_id: str) -> float:
    """Cosine similarity between a message and one passage (0.0 if the passage is not found)."""
    if not configured():
        raise HTTPException(503, "NCERT retrieval is not configured.")
    try:
        vector = embed(query)
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        log.warning("NCERT encoder unavailable (%s: %s)", type(error).__name__, error)
        raise HTTPException(503, "The NCERT question encoder is unavailable.") from None
    rows = _query(_SIMILARITY, chapter, embedding=str(vector), passage_id=passage_id)
    score = float(rows[0]["score"]) if rows else 0.0
    _info_log.info("similarity SQL (score %.3f) for passage %s:\n%s;", score, passage_id,
                   _runnable_sql(_SIMILARITY, chapter, embedding=f"<query embedding, {len(vector)} dims>",
                                 passage_id=passage_id))
    return score


def graph_enabled() -> bool:
    """The teammate-built prerequisite graph is used unless NCERT_GRAPH=0."""
    return os.getenv("NCERT_GRAPH", "1").strip().lower() not in ("0", "false", "no", "off")


def graph_run() -> str | None:
    """The run NCERT_GRAPH_RUN pins (None: the newest approved run)."""
    return os.getenv("NCERT_GRAPH_RUN", "").strip() or None


def graph_prerequisites(row: dict, limit: int = 2) -> list[dict]:
    """Topics holding the approved graph prerequisites of this passage's concepts. Rows add concept, for_concept,
    reason and score (edge confidence). [] when the topic has no graph concepts or the graph tables are missing."""
    params = dict(course_key=GRAPH_COURSE_KEY, run_id=graph_run(), heading=row["heading"],
                  cur_grade=row["grade"], cur_book=row["book_code"], cur_chapter=row["chapter"],
                  cur_page=row["physical_page"], limit=limit)
    try:
        rows = _query(_GRAPH_PREREQUISITES, {}, **params)
    except HTTPException:
        log.warning("graph_prerequisites SQL failed for %r:\n%s;", row["heading"],
                    _runnable_sql(_GRAPH_PREREQUISITES, {}, **params))
        return []
    _info_log.info("graph_prerequisites SQL (%d rows) for %r:\n%s;", len(rows), row["heading"],
                   _runnable_sql(_GRAPH_PREREQUISITES, {}, **params))
    found = [{**r, "source": "graph"} for r in rows]
    _log_picked(row, found)
    return found


def topic_concepts(topic: dict) -> list[str]:
    """Learning-graph concept ids of one topic ({"book_code", "chapter", "heading"}). [] when the graph is off,
    has no concept for the topic, or cannot be read."""
    if not graph_enabled():
        return []
    params = dict(course_key=GRAPH_COURSE_KEY, run_id=graph_run(), heading=topic["heading"],
                  cur_book=topic["book_code"], cur_chapter=topic["chapter"])
    try:
        return [r["concept_id"] for r in _query(_TOPIC_CONCEPTS, {}, **params)]
    except HTTPException:
        log.warning("topic_concepts SQL failed for %r", topic["heading"])
        return []


def concept_passage(concept_id: str) -> dict | None:
    """The passage that teaches one learning-graph concept, with its name under "concept". None when the concept
    has no eligible evidence passage or the graph cannot be read."""
    try:
        rows = _query(_CONCEPT_PASSAGE, {}, course_key=GRAPH_COURSE_KEY, run_id=graph_run(), concept_id=concept_id)
    except HTTPException:
        log.warning("concept_passage SQL failed for %r", concept_id)
        return None
    return rows[0] if rows else None


def _log_picked(row: dict, found: list[dict]) -> None:
    """Debug aid: the prerequisite topics picked for one topic, one line each."""
    lines = [f"  [{r['source']}] Class {r['grade']} {r['book_code']} ch {r['chapter']} p {r['physical_page']} "
             f"{r['heading']!r} score={float(r['score']):.3f}"
             + (f" concept={r.get('concept')!r} for={r.get('for_concept')!r}" if r["source"] == "graph" else "")
             for r in found]
    _info_log.info("prerequisites picked for %r: %d topic(s)%s", row["heading"], len(found),
                   "".join("\n" + line for line in lines))


def prerequisites(row: dict, limit: int = 2) -> list[dict]:
    """Topics this passage builds on. The learning graph is asked first; when it has nothing for this topic, fall
    back to earlier topics of the same subject nearest in meaning (embeddings). [] when neither finds one."""
    if graph_enabled():
        found = graph_prerequisites(row, limit)
        if found:
            return found
    else:
        _info_log.info("prerequisites: learning graph off (NCERT_GRAPH=0), using embeddings")
    scope = {"subject": row["subject"]}
    params = dict(passage_id=row["passage_id"], heading=row["heading"],
                  cur_grade=row["grade"], cur_book=row["book_code"], cur_chapter=row["chapter"],
                  cur_page=row["physical_page"], min_score=PREREQUISITE_MIN_SCORE, limit=limit)
    rows = _query(_PREREQUISITES, scope, **params)
    _info_log.info("embedding prerequisites SQL (%d rows) for %r:\n%s;", len(rows), row["heading"],
                   _runnable_sql(_PREREQUISITES, scope, **params))
    found = [{**r, "source": "embedding"} for r in rows]
    _log_picked(row, found)
    return found


def chapter_of(row: dict) -> Chapter:
    return Chapter.model_validate(row)


def concept_id(row: dict) -> str:
    return f"{row['grade']}-{row['subject']}-{row['book_code']}-{row['chapter']}"


def passage_text(row: dict) -> str:
    return math_text.readable(re.sub(_IMAGE, "", row["content"])).strip()


def resource(row: dict) -> Resource:
    url, _ = urldefrag(row["source_url"])
    if urlsplit(url).scheme == "https":
        url = f"{url}#page={row['physical_page']}"
    else:
        url = ""
    subject = "Maths" if row["subject"] == "maths" else "Science"
    return Resource(source=f"NCERT Class {row['grade']} {subject}, Chapter {row['chapter']} · {math_text.readable(row['heading'])}",
                    page=str(row["physical_page"]), url=url, passage_id=row["passage_id"])


def material(row: dict) -> Material:
    citation = resource(row)
    return Material(source=citation.source, page=citation.page, url=citation.url, text=passage_text(row))
