"""Build an alternate retrieval index for published editions."""
import argparse
from uuid import UUID

from tutor.retrieval import INDEX_KEY, embed, vector_sql
from tutor.storage import pool, start, transaction


def reindex(edition):
    with transaction() as db:
        version = db.execute("""
            SELECT v.index_key,
                   EXISTS(SELECT 1 FROM edition_indexes WHERE edition=v.id AND index_key=%s) AS ready
            FROM versions v JOIN imports i ON i.version=v.id
            WHERE v.id=%s AND i.status='published'
        """, (INDEX_KEY, edition)).fetchone()
    if version is None:
        raise ValueError("Choose a published edition.")
    if version["index_key"] == INDEX_KEY or version["ready"]:
        return 0

    staged = 0
    while True:
        with transaction() as db:
            missing = db.execute("""
                SELECT p.id,p.body FROM passages p JOIN sources s ON s.id=p.source
                WHERE s.version=%s AND NOT EXISTS (
                    SELECT 1 FROM passage_embeddings pe WHERE pe.passage=p.id AND pe.index_key=%s
                )
                ORDER BY p.id LIMIT 24
            """, (edition, INDEX_KEY)).fetchall()
        if not missing:
            break

        vectors = embed([row["body"] for row in missing])
        with transaction() as db, db.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO passage_embeddings(passage,index_key,embedding) VALUES (%s,%s,%s::vector)
                ON CONFLICT DO NOTHING
            """, [(row["id"], INDEX_KEY, vector_sql(vector)) for row, vector in zip(missing, vectors, strict=True)])
            staged += cursor.rowcount

    with transaction() as db:
        ready = db.execute("""
            INSERT INTO edition_indexes(edition,index_key)
            SELECT %s,%s WHERE NOT EXISTS (
                SELECT 1 FROM sources s JOIN passages p ON p.source=s.id
                WHERE s.version=%s AND NOT EXISTS (
                    SELECT 1 FROM passage_embeddings pe WHERE pe.passage=p.id AND pe.index_key=%s
                )
            )
            ON CONFLICT DO NOTHING RETURNING edition
        """, (edition, INDEX_KEY, edition, INDEX_KEY)).fetchone()
        if ready is None and not db.execute(
            "SELECT 1 FROM edition_indexes WHERE edition=%s AND index_key=%s", (edition, INDEX_KEY)
        ).fetchone():
            raise RuntimeError("The edition still has unindexed passages. Run the command again.")
    return staged


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--edition", type=UUID)
    target.add_argument("--public-pilots", action="store_true")
    args = parser.parse_args()
    start()
    try:
        if args.public_pilots:
            with transaction() as db:
                targets = db.execute("SELECT active FROM packs WHERE public AND active IS NOT NULL").fetchall()
            editions = [row["active"] for row in targets]
        else:
            editions = [args.edition]
        for edition in editions:
            count = reindex(edition)
            print(f"{edition} {INDEX_KEY} ready · {count} passages added", flush=True)
    finally:
        pool.close()


if __name__ == "__main__":
    main()
