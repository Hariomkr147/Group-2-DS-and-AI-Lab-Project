"""Back up the Study Desk database and original readings, or restore to a new database."""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from tutor.storage import ROOT, pool


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def postgres_command(binary, options, dsn):
    config = conninfo_to_dict(dsn)
    environment = os.environ.copy()
    password = config.pop("password", None)
    if password:
        environment["PGPASSWORD"] = password
    subprocess.run([str(binary), "--no-password", "--dbname", make_conninfo(**config), *options],
                   env=environment, check=True)


def copy_originals(keys, source, destination):
    destination.mkdir()
    for key in keys:
        original = source / key
        if not original.is_file() or original.is_symlink():
            raise ValueError(f"Missing original {key}.")
        target = destination / key
        shutil.copyfile(original, target)
        if sha256(target) != key:
            raise ValueError(f"Original {key} has an invalid checksum.")


def valid_hash(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def create_backup(destination, dsn, originals, pg_dump):
    destination = destination.resolve()
    if destination.exists():
        raise FileExistsError("Choose a new backup directory.")
    with TemporaryDirectory(prefix=".tutor-backup-", dir=destination.parent) as working:
        staging = Path(working)
        database = staging / "database.dump"
        with psycopg.connect(dsn) as connection:
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            snapshot = connection.execute("SELECT pg_export_snapshot()").fetchone()[0]
            keys = [row[0] for row in connection.execute("""
                SELECT sha FROM universal.sources UNION
                SELECT file->>'sha' FROM universal.imports, LATERAL jsonb_array_elements(files) AS file
                ORDER BY 1
            """).fetchall()]
            if any(not valid_hash(key) for key in keys):
                raise ValueError("The database has a source with an invalid content hash.")
            postgres_command(pg_dump, ["--format=custom", "--schema=universal", "--no-owner", "--no-acl",
                                       "--file", str(database), "--snapshot", snapshot], dsn)
            copy_originals(keys, originals, staging / "originals")
        manifest = {"format": 1, "created_at": datetime.now(timezone.utc).isoformat(),
                    "database_sha256": sha256(database), "originals": keys}
        (staging / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        if destination.exists():
            raise FileExistsError("The backup directory already exists.")
        staging.rename(destination)
    return manifest


def verify_backup(directory):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("format") != 1 or not valid_hash(manifest.get("database_sha256")):
        raise ValueError("Invalid backup manifest.")
    keys = manifest.get("originals")
    if not isinstance(keys, list) or any(not valid_hash(key) for key in keys) or keys != sorted(set(keys)):
        raise ValueError("Invalid original-file list in the backup manifest.")
    database = directory / "database.dump"
    if not database.is_file() or database.is_symlink() or sha256(database) != manifest["database_sha256"]:
        raise ValueError("The database backup checksum does not match the manifest.")
    verify_originals(keys, directory / "originals")
    return manifest


def verify_originals(keys, directory):
    if not directory.is_dir() or directory.is_symlink() or {path.name for path in directory.iterdir()} != set(keys):
        raise ValueError("The original files do not match the backup.")
    for key in keys:
        path = directory / key
        if not path.is_file() or path.is_symlink() or sha256(path) != key:
            raise ValueError(f"Original {key} has an invalid checksum.")


def restore_backup(directory, dsn, originals, pg_restore):
    directory, originals = directory.resolve(), originals.resolve()
    if originals == directory or directory in originals.parents:
        raise ValueError("Restore originals to a directory outside the backup.")
    manifest = verify_backup(directory)
    keys = manifest["originals"]
    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute("SELECT pg_advisory_lock(522313415)")
        occupied = connection.execute("""
            SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname='universal') OR EXISTS (
                SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE c.relkind IN ('r','v','p','m','f','S') AND n.nspname NOT IN ('pg_catalog','information_schema')
                  AND n.nspname NOT LIKE 'pg_%'
            )
        """).fetchone()[0]
        if occupied:
            raise ValueError("Restore into a dedicated empty PostgreSQL database.")
        if originals.exists():
            verify_originals(keys, originals)
        else:
            with TemporaryDirectory(prefix=".tutor-restore-", dir=originals.parent) as working:
                staged = Path(working) / "originals"
                copy_originals(keys, directory / "originals", staged)
                staged.rename(originals)
        connection.execute("CREATE EXTENSION IF NOT EXISTS vector")
        postgres_command(pg_restore, ["--single-transaction", "--exit-on-error", "--no-owner", "--no-acl",
                                      str(directory / "database.dump")], dsn)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("create", "verify", "restore"):
        command = commands.add_parser(name)
        command.add_argument("directory", type=Path)
        if name in ("create", "restore"):
            command.add_argument("--bin", type=Path, default=Path(), help="PostgreSQL executable directory")
        if name == "restore":
            command.add_argument("--originals", type=Path, required=True)
    args = parser.parse_args()
    suffix = ".exe" if os.name == "nt" else ""
    try:
        if args.command == "create":
            manifest = create_backup(args.directory, pool.conninfo, ROOT, args.bin / ("pg_dump" + suffix))
        elif args.command == "restore":
            dsn = os.getenv("TUTOR_RESTORE_DATABASE_URL")
            if not dsn:
                raise ValueError("Set TUTOR_RESTORE_DATABASE_URL to the new database.")
            manifest = restore_backup(args.directory, dsn, args.originals, args.bin / ("pg_restore" + suffix))
        else:
            manifest = verify_backup(args.directory)
    except (OSError, ValueError, psycopg.Error) as exc:
        parser.error(str(exc))
    except subprocess.CalledProcessError as exc:
        parser.error(f"The PostgreSQL command failed with exit code {exc.returncode}.")
    print(f"Backup {args.command} completed for {len(manifest['originals'])} original files.")


if __name__ == "__main__":
    main()
