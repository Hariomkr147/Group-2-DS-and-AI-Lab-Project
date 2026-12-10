import hashlib
import os
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

load_dotenv()
ROOT = Path(os.getenv("TUTOR_ORIGINALS", ".runtime/originals"))
pool = ConnectionPool(
    os.getenv("DATABASE_URL", "postgresql://tutor:tutor@127.0.0.1:55441/tutor"),
    kwargs={"row_factory": dict_row, "options": "-c search_path=universal,public,extensions"},
    min_size=1,
    max_size=12,
    open=False,
)


def start():
    pool.open(wait=True)
    if os.getenv("TUTOR_INIT_SCHEMA", "1") == "1":
        with transaction() as db:
            db.execute(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))


@contextmanager
def transaction():
    with pool.connection() as db:
        yield db


def digest(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def save_original(body: bytes) -> str:
    import tempfile

    sha = digest(body)
    ROOT.mkdir(parents=True, exist_ok=True)
    if not (ROOT / sha).exists():
        with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as tmp:
            tmp.write(body)
        try:
            os.replace(tmp.name, ROOT / sha)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return sha
