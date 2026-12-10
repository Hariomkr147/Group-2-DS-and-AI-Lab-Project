"""Export eligible, opted-in objective practice events for one pack to a local file."""
import argparse
import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from tutor.storage import pool, transaction


def export_events(db, pack, output):
    if not db.execute("SELECT 1 FROM packs WHERE id=%s", (pack,)).fetchone():
        raise ValueError("Choose a pack from this database.")
    salt = secrets.token_bytes(32)
    rows = db.execute("""
        WITH eligible AS (
            SELECT ss.learner,a.request,a.item,i.version,i.skill,a.submitted_at,
                   (a.result->>'correct')::boolean AS correct,a.result->>'mastery_model' AS mastery_model,
                   a.result->>'scorer' AS scorer
            FROM attempts a JOIN sessions ss ON ss.id=a.session JOIN learners l ON l.id=ss.learner
            JOIN items i ON i.id=a.item JOIN versions v ON v.id=i.version
            WHERE v.pack=%s AND l.kt_consent_at IS NOT NULL AND a.submitted_at>=l.kt_consent_at
              AND a.result->>'counted'='true' AND a.result->>'correct' IN ('true','false')
              AND a.result->>'mastery_model' IS NOT NULL AND a.result->>'scorer' IS NOT NULL AND i.essay_rubric IS NULL
        )
        SELECT learner, item, version, skill, correct, mastery_model, scorer,
               row_number() OVER series AS opportunity,
               floor(extract(epoch FROM (submitted_at - first_value(submitted_at) OVER series)) / 86400)::int AS day
        FROM eligible
        WINDOW series AS (PARTITION BY learner ORDER BY submitted_at,request)
        ORDER BY learner,opportunity
    """, (pack,))
    count = 0
    for row in rows:
        learner = row.pop("learner")
        row["learner"] = hmac.new(salt, learner.bytes, hashlib.sha256).hexdigest()
        output.write(json.dumps(row, default=str) + "\n")
        count += 1
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pack", type=UUID)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        with TemporaryDirectory(prefix=".practice-export-", dir=args.output.parent) as staging:
            temporary = Path(staging) / "events.jsonl"
            with pool, transaction() as db:
                db.execute("SET TRANSACTION READ ONLY")
                descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                    count = export_events(db, args.pack, output)
            os.link(temporary, args.output)
        print(f"Exported {count} opted-in practice events.")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
