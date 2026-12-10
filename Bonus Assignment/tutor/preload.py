"""Load a published syllabus and its readings into the Study Desk library from local files."""
import argparse
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

from psycopg.types.json import Jsonb

from tutor.importer import SUPPORTED_SUFFIXES, parser_key, run_once
from tutor.retrieval import INDEX_KEY
from tutor.seed import key
from tutor.storage import digest, pool, save_original, start, transaction


def source_manifest(outline, readings):
    files = []
    for path, scope in [(outline, "outline"), *((reading, "reading") for reading in readings)]:
        if path.suffix.lower() not in SUPPORTED_SUFFIXES:
            raise ValueError(f"Unsupported source format: {path.name}.")
        with path.open("rb") as source:
            payload = source.read(12 * 1024 * 1024 + 1)
        if not payload or len(payload) > 12 * 1024 * 1024:
            raise ValueError(f"Use a nonempty file of up to 12 MiB for {path.name}.")
        files.append({"title": path.stem[:160], "filename": path.name, "scope": scope, "sha": save_original(payload),
                      "effective": None, "expires": None, "url": None})
    if len({(item["scope"], item["sha"]) for item in files}) != len(files):
        raise ValueError("Remove duplicate reading files.")
    return files


def preload(title, edition, language, files):
    owner = key("owner")
    pack = key(title)
    version = key(f"{title}:preloaded:{edition}")
    with transaction() as db:
        db.execute("INSERT INTO learners(id,token_hash) VALUES (%s,%s) ON CONFLICT DO NOTHING", (owner, digest(uuid4().bytes)))
        db.execute("INSERT INTO packs(id,owner,title,public) VALUES (%s,%s,%s,true) ON CONFLICT DO NOTHING", (pack, owner, title))
        entry = db.execute("SELECT owner,public FROM packs WHERE id=%s FOR UPDATE", (pack,)).fetchone()
        if entry["owner"] != owner or not entry["public"]:
            raise ValueError("Choose a new title for a library pack.")
        existing = db.execute("""
            SELECT i.status,i.files,v.language,v.index_key FROM imports i JOIN versions v ON v.id=i.version
            WHERE v.id=%s
        """, (version,)).fetchone()
        if existing:
            if existing["files"] != files or existing["language"] != language:
                raise ValueError("This edition was loaded from different files or in a different language. Choose a new edition name.")
            if existing["status"] == "published":
                return
            if existing["index_key"] != INDEX_KEY:
                raise ValueError("Choose a new edition name to index these files with the current model.")
            if existing["status"] == "failed":
                raise ValueError("The saved preload failed. Use corrected files and a new edition name.")
        else:
            db.execute("INSERT INTO versions(id,pack,edition,language,outline,index_key,parser_key) VALUES (%s,%s,%s,%s,'[]',%s,%s)",
                       (version, pack, edition, language, INDEX_KEY, parser_key(files)))
            db.execute("INSERT INTO imports(id,version,files) VALUES (%s,%s,%s)", (version, version, Jsonb(files)))

    deadline = monotonic() + 120
    while monotonic() < deadline:
        run_once([version])
        with transaction() as db:
            db.execute("SELECT id FROM packs WHERE id=%s FOR UPDATE", (pack,))
            job = db.execute("""
                SELECT i.status,i.notes,v.outline
                FROM imports i JOIN versions v ON v.id=i.version WHERE v.id=%s FOR UPDATE OF i
            """, (version,)).fetchone()
            if job["status"] == "published":
                return
            if job["status"] == "failed":
                raise ValueError("Indexing failed. " + " ".join(job["notes"]))
            if job["status"] == "review":
                readings = db.execute("""
                    SELECT s.filename, EXISTS (SELECT 1 FROM passages p WHERE p.source=s.id) AS searchable
                    FROM sources s WHERE s.version=%s AND s.scope='reading' ORDER BY s.filename,s.id
                """, (version,)).fetchall()
                if not job["outline"] or not readings:
                    raise ValueError("Use an outline with at least one topic and readings with searchable text.")
                empty_readings = [row["filename"] for row in readings if not row["searchable"]]
                if empty_readings:
                    raise ValueError("No searchable text in these readings: " + ", ".join(empty_readings)
                                     + ". Use corrected files and a new edition name.")
                db.execute("UPDATE imports SET status='published' WHERE version=%s", (version,))
                db.execute("UPDATE packs SET active=%s WHERE id=%s", (version, pack))
                return
        sleep(1)
    raise ValueError("Indexing is still running. Repeat the same command to finish the preload.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--title", required=True)
    parser.add_argument("--edition", required=True)
    parser.add_argument("--language", default="English")
    parser.add_argument("outline", type=Path)
    parser.add_argument("readings", type=Path, nargs="+")
    args = parser.parse_args()
    title, edition, language = (value.strip() for value in (args.title, args.edition, args.language))
    if not (2 <= len(title) <= 160 and 1 <= len(edition) <= 120 and 1 <= len(language) <= 40 and len(args.readings) <= 9):
        parser.error("Supply a title, edition and language, one outline and up to nine readings.")
    try:
        files = source_manifest(args.outline, args.readings)
        start()
        try:
            preload(title, edition, language, files)
        finally:
            pool.close()
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Library edition available: {title} · {edition}")


if __name__ == "__main__":
    main()
