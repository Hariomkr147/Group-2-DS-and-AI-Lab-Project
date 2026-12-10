import os
import re
import time
from pathlib import Path
from uuid import uuid4

import pymupdf
from psycopg.types.json import Jsonb

from tutor.html_source import html_text
from tutor.office_source import OfficeSourceError, read_office
from tutor.retrieval import INDEX_KEY, embed, vector_sql
from tutor.storage import ROOT, pool, start, transaction

PARSER_KEY = "course-text-v4"
SUPPORTED_SUFFIXES = {".pdf", ".md", ".txt", ".html", ".vtt", ".docx", ".pptx"}
NUMBERED_SOURCE_LABELS = {".pdf": "Page", ".pptx": "Slide"}


def numbered_source_label(filename):
    return NUMBERED_SOURCE_LABELS.get(Path(filename).suffix.lower())


def parser_key(files):
    return "course-text-v5" if any(numbered_source_label(file["filename"]) == "Slide" for file in files) else PARSER_KEY


def extract(filename: str, content: bytes, notes: list[str], *, outline=False):
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        with pymupdf.open(stream=content, filetype="pdf") as pdf:
            if len(pdf) > 500:
                raise ValueError("Split PDFs into files of up to 500 pages.")
            for page in pdf:
                locator = f"Page {page.number + 1}"
                body = page.get_text(sort=True).strip()
                if len(body) < 40 and (tessdata := os.getenv("TESSDATA_PREFIX")):
                    try:
                        textpage = page.get_textpage_ocr(dpi=200, full=not body, tessdata=tessdata,
                                                        language=os.getenv("TUTOR_OCR_LANGUAGES", "eng"))
                        scanned = page.get_text(sort=True, textpage=textpage).strip()
                    except (RuntimeError, ValueError):
                        notes.append(f"{filename} · {locator}: OCR failed. Check the original and the installed OCR language data.")
                    else:
                        if len(scanned) > len(body) and sum(char.isalnum() for char in scanned) >= 4:
                            body = scanned
                            notes.append(f"{filename} · {locator}: review OCR text, especially numbers, equations and tables.")
                yield locator, body
        return
    if suffix == ".pptx":
        yield from read_office(content, suffix)
        return
    text = read_office(content, suffix) if suffix == ".docx" else content.decode("utf-8-sig")
    if suffix == ".vtt":
        for cue in re.split(r"\n\s*\n", text):
            lines = cue.splitlines()
            for i, line in enumerate(lines):
                if "-->" in line:
                    yield line, " ".join(lines[i + 1:])
                    break
        return
    if suffix == ".html":
        text, warnings = html_text(text, outline)
        notes.extend(f"{filename} · {warning}" for warning in warnings)
    sections = re.split(r"(?m)(?=^#{1,6}\s)", text)
    for ordinal, section in enumerate(sections, 1):
        section = section.strip()
        if section:
            heading = section.splitlines()[0]
            yield heading.lstrip("# ").strip()[:150] if heading.startswith("#") else f"Section {ordinal}", section


def outline_from(text: str):
    outline = []
    parents = []
    for line in text.splitlines():
        heading = re.match(r"^(#{1,6})\s+(.+)", line.strip())
        bullet = re.match(r"^\s*(?:[-*]|\d+\.)\s+(.+)", line)
        if not (heading or bullet):
            continue
        depth = len(heading[1]) if heading else (parents[-1][0] + 1 if parents else 1)
        if heading:
            while parents and parents[-1][0] >= depth:
                parents.pop()
        key = f"topic-{len(outline) + 1}"
        outline.append({"id": key, "title": (heading[2] if heading else bullet[1])[:160], "parent": parents[-1][1] if parents else None})
        if heading:
            parents.append((depth, key))
    if not outline:
        titles = [line.strip()[:160] for line in text.splitlines() if 5 <= len(line.strip()) <= 160][:30]
        outline = [{"id": f"topic-{i}", "title": title, "parent": None} for i, title in enumerate(titles, 1)]
    return outline[:200]


def chunks(body):
    words = re.findall(r"\S+\s*", body)
    for start_at in range(0, len(words), 220):
        yield "".join(words[max(0, start_at - 30):start_at + 220]).strip()


def process(job):
    version = job["version"]
    prepared = []
    notes = []
    layout = []
    for file in sorted(job["files"], key=lambda entry: entry["scope"] != "outline"):
        try:
            records = list(extract(file["filename"], (ROOT / file["sha"]).read_bytes(), notes,
                                   outline=file["scope"] == "outline"))
        except OfficeSourceError as exc:
            raise OfficeSourceError(f"{file['filename']} · {exc}") from exc
        if file["scope"] == "outline":
            layout = outline_from("\n".join(body for _, body in records))
        passages = []
        missing_pages = []
        numbered = numbered_source_label(file["filename"])
        for number, (locator, body) in enumerate(records, 1):
            if not body.strip():
                if numbered:
                    missing_pages.append(number)
                else:
                    notes.append(f"{file['filename']} · {locator} has no extracted text.")
            passages.extend((locator, chunk) for chunk in chunks(body))
        if not passages and not numbered:
            notes.append(f"{file['filename']} has no searchable text.")
        source = uuid4()
        embedded = []
        for start in range(0, len(passages), 24):
            batch = passages[start:start + 24]
            vectors = embed([body for _, body in batch])
            for i, ((locator, body), vector) in enumerate(zip(batch, vectors, strict=True)):
                topics = [
                    topic["id"] for topic in layout
                    if topic["title"].casefold() in (locator + " " + body).casefold()
                ]
                embedded.append((uuid4(), source, start + i, locator, body, topics, vector_sql(vector)))
        prepared.append((file, source, embedded, missing_pages))

    with transaction() as db:
        current = db.execute("""
            SELECT id FROM imports WHERE id=%s AND status='running' AND lease=%s FOR UPDATE
        """, (job["id"], job["lease"])).fetchone()
        if current is None:
            return
        db.execute("UPDATE versions SET outline=%s,parser_key=%s WHERE id=%s", (Jsonb(layout), parser_key(job["files"]), version))
        for file, source, embedded, missing_pages in prepared:
            db.execute(
                "INSERT INTO sources(id,version,title,filename,sha,scope,effective,expires,url,missing_pages) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (source, version, file["title"], file["filename"], file["sha"], file["scope"],
                 file["effective"], file["expires"], file.get("url"), missing_pages),
            )
            with db.cursor() as cur:
                cur.executemany(
                    "INSERT INTO passages(id,source,ordinal,locator,body,topics,embedding) VALUES (%s,%s,%s,%s,%s,%s,%s::vector)",
                    embedded,
                )
        db.execute("UPDATE imports SET status='review', notes=%s, lease=NULL,retry_at=NULL WHERE id=%s", (Jsonb(notes), job["id"]))


def run_once(edition_ids=None):
    with transaction() as db:
        db.execute("""
            UPDATE imports SET status='failed',notes='["Retry limit reached"]',lease=NULL,retry_at=NULL
            WHERE status='running' AND attempts>=3 AND lease<now()
        """)
        job = db.execute("""
            UPDATE imports SET status='running', attempts=attempts+1, lease=now()+interval '30 minutes', retry_at=NULL
            WHERE id = (
                SELECT i.id FROM imports i JOIN versions v ON v.id=i.version
                WHERE v.index_key=%s AND (%s::uuid[] IS NULL OR i.version=ANY(%s::uuid[]))
                  AND attempts<3 AND ((status='queued' AND (retry_at IS NULL OR retry_at<=now()))
                      OR (status='running' AND lease<now()))
                ORDER BY i.id LIMIT 1 FOR UPDATE OF i SKIP LOCKED
            ) RETURNING id,version,files,attempts,lease
        """, (INDEX_KEY, edition_ids, edition_ids)).fetchone()
    if not job:
        return False
    try:
        process(job)
    except (ValueError, UnicodeError, OSError, RuntimeError) as exc:
        status = "queued" if isinstance(exc, (OSError, RuntimeError)) and job["attempts"] < 3 else "failed"
        reason = (str(exc) if isinstance(exc, OfficeSourceError) else
                  "The worker could not read or index a source. Verify the format and embedding configuration.")
        with transaction() as db:
            db.execute("""
                UPDATE imports SET status=%s,notes=%s,lease=NULL,
                    retry_at=CASE WHEN %s THEN now()+%s*interval '1 second' END
                WHERE id=%s AND status='running' AND lease=%s
            """, (status, Jsonb([reason]), status == "queued", 5 * job["attempts"] ** 2, job["id"], job["lease"]))
    return True


if __name__ == "__main__":
    start()
    next_cleanup = 0
    try:
        while True:
            if time.monotonic() >= next_cleanup:
                with transaction() as db:
                    db.execute("""
                        UPDATE turn_claims SET verification=NULL,verification_until=NULL
                        WHERE verification_until<=now()
                    """)
                next_cleanup = time.monotonic() + 60
            if not run_once():
                time.sleep(1)
    finally:
        pool.close()
