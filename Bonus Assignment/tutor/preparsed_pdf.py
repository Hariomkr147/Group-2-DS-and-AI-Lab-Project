"""Publish a Kaggle-parsed PDF as a page-cited library edition."""
import argparse
import json
import re
from pathlib import Path
from time import sleep
from uuid import uuid4

import pymupdf
from psycopg.types.json import Jsonb

from cloud.kaggle_pdf import BAD_GLYPH
from tutor.retrieval import INDEX_KEY, embed, vector_sql
from tutor.seed import key
from tutor.storage import digest, pool, start, transaction


PARSER = "kaggle-pdf-pages-v1"
WORDS = re.compile(r"[^\W\d_]{4,}", re.UNICODE)
DISPLAY_MATH = re.compile(r"\$\$(.*?)\$\$", re.DOTALL)
TEX_TOKEN = re.compile(r"\\(begin|end)\s*\{([A-Za-z*]+)\}|\\[{}\\]|[{}]")


def balanced_display_math(markdown):
    if markdown.count("$$") % 2:
        return False
    for formula in DISPLAY_MATH.findall(markdown):
        groups = []
        for match in TEX_TOKEN.finditer(formula):
            command, environment = match.groups()
            token = match[0]
            if command == "begin" or token == "{":
                groups.append(environment or "}")
            elif command == "end" or token == "}":
                if not groups or groups.pop() != (environment or "}"):
                    return False
        if groups:
            return False
    return True


def page_text(page):
    native = page["native"].strip()
    layout = (page.get("markdown") or "").replace("<!-- image -->", "").strip()
    if layout and not BAD_GLYPH.search(layout) and balanced_display_math(layout):
        native_words = set(WORDS.findall(native.casefold()))
        layout_words = set(WORDS.findall(layout.casefold()))
        if (len(native_words & layout_words) >= len(native_words) * 0.75
                and (page.get("formulas") or not page["native_bad_glyphs"])):
            return layout, "layout"
    if page["native_bad_glyphs"]:
        # Keep prose when a matrix or equation cannot be reconstructed from the PDF text layer.
        safe = [block["text"] for block in page["native_blocks"] if not BAD_GLYPH.search(block["text"])]
        copy = "\n\n".join(safe)
        if len(copy) < 45:
            return "", "unavailable"
        return copy + "\n\nSome mathematical layout on this page is available only in the original PDF.", "prose"
    return native, "native"


def prepare(manifest, source):
    sha = digest(source)
    if manifest.get("format") != 1 or manifest.get("sha256") != sha:
        raise ValueError("The page manifest must match the exact original PDF.")
    pages = manifest["pages"]
    with pymupdf.open(stream=source, filetype="pdf") as pdf:
        count = len(pdf)
    if [page["page"] for page in pages] != list(range(1, count + 1)):
        raise ValueError("The manifest must have every PDF page in physical order.")
    outline = []
    levels = []
    starts = {}
    for position, row in enumerate(manifest["bookmarks"], start=1):
        while levels and levels[-1][0] >= row["level"]:
            levels.pop()
        identifier = f"topic-{position}"
        outline.append({"id": identifier, "title": row["title"][:160], "parent": levels[-1][1] if levels else None})
        levels.append((row["level"], identifier))
        starts[row["page"]] = [*starts.get(row["page"], []), *(topic for _, topic in levels)]
    if not outline or not pages:
        raise ValueError("The PDF must contain a bookmarked outline and a page manifest.")
    prepared = []
    missing_pages = []
    counts = {"layout": 0, "native": 0, "prose": 0}
    topics = []
    for page in pages:
        number = page["page"]
        topics = list(dict.fromkeys(starts.get(number, topics)))
        if not page["chapter"]:
            continue
        body, method = page_text(page)
        if len(body) < 45:
            if len(page["native"].strip()) >= 45:
                missing_pages.append(number)
            continue
        context = page.get("section") or page["chapter"]
        pagination = f"\nPrinted page {page['label']}" if page.get("label") and page["label"] != str(number) else ""
        if reviewed := page.get("reviewed_formula"):
            body += "\n\nChecked against the original PDF page:\n" + reviewed
        prepared.append((number, f"Page {number}", f"Section: {context}{pagination}\n\n{body}", topics))
        counts[method] += 1
    if not prepared:
        raise ValueError("No course pages passed the text and layout checks.")
    return sha, outline, prepared, missing_pages, counts


def publish(title, edition, filename, source, sha, outline, pages, missing, counts):
    owner = key("owner")
    pack = key(title)
    version = key(f"{title}:preparsed:{edition}")
    content_id = digest(json.dumps([outline, pages], ensure_ascii=False).encode("utf-8"))
    with transaction() as db:
        prior = db.execute("SELECT files FROM imports WHERE version=%s AND status='published'", (version,)).fetchone()
        if prior:
            if (prior["files"][0].get("sha"), prior["files"][0].get("content_id")) != (sha, content_id):
                raise ValueError("That edition already contains a different parse. Pick a new edition name.")
            return
    vectors = []
    for offset in range(0, len(pages), 24):
        batch = [row[2] for row in pages[offset:offset + 24]]
        for attempt in range(3):
            try:
                vectors.extend(vector_sql(vector) for vector in embed(batch))
                break
            except (OSError, RuntimeError):
                if attempt == 2:
                    raise
                sleep(2 ** attempt)
        print(f"Indexed {len(vectors)} of {len(pages)} page passages.", flush=True)
    source_id = uuid4()
    with transaction() as db:
        db.execute("INSERT INTO learners(id,token_hash) VALUES (%s,%s) ON CONFLICT DO NOTHING", (owner, digest(uuid4().bytes)))
        db.execute("INSERT INTO packs(id,owner,title,public) VALUES (%s,%s,%s,true) ON CONFLICT DO NOTHING", (pack, owner, title))
        locked = db.execute("SELECT owner,public,active FROM packs WHERE id=%s FOR UPDATE", (pack,)).fetchone()
        if locked["owner"] != owner or not locked["public"]:
            raise ValueError("Choose an unused title for this library pack.")
        prior = db.execute("SELECT files FROM imports WHERE version=%s AND status='published'", (version,)).fetchone()
        if prior:
            if (prior["files"][0].get("sha"), prior["files"][0].get("content_id")) != (sha, content_id):
                raise ValueError("That edition already contains a different parse. Pick a new edition name.")
            return
        db.execute("INSERT INTO versions(id,pack,edition,language,outline,index_key,parser_key) VALUES (%s,%s,%s,'English',%s,%s,%s)",
                   (version, pack, edition, Jsonb(outline), INDEX_KEY, PARSER))
        db.execute("INSERT INTO original_blobs(sha,body) VALUES (%s,%s) ON CONFLICT DO NOTHING", (sha, source))
        db.execute("INSERT INTO sources(id,version,title,filename,sha,scope,missing_pages) VALUES (%s,%s,%s,%s,%s,'reading',%s)",
                   (source_id, version, title, filename, sha, missing))
        with db.cursor() as cursor, cursor.copy(
            "COPY passages (id,source,ordinal,locator,body,topics,embedding) FROM STDIN"
        ) as copy:
            for page, vector in zip(pages, vectors, strict=True):
                copy.write_row((uuid4(), source_id, *page, vector))
        files = [{"sha": sha, "title": title, "filename": filename, "scope": "reading", "content_id": content_id}]
        notes = [f"Page extraction: {counts}. PDF-only pages: {missing}."]
        db.execute("INSERT INTO imports(id,version,files,status,notes) VALUES (%s,%s,%s,'published',%s)",
                   (version, version, Jsonb(files), Jsonb(notes)))
        db.execute("UPDATE packs SET active=%s WHERE id=%s", (version, pack))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--title", required=True)
    parser.add_argument("--edition", required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    source = args.pdf.read_bytes()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    sha, outline, pages, missing, counts = prepare(manifest, source)
    print(json.dumps({"pdf_pages": len(manifest["pages"]), "outline_topics": len(outline), "indexed_pages": len(pages),
                      "pdf_only_pages": missing, "text_methods": counts}), flush=True)
    if not args.check:
        start()
        try:
            publish(args.title, args.edition, args.pdf.name, source, sha, outline, pages, missing, counts)
        finally:
            pool.close()


if __name__ == "__main__":
    main()
