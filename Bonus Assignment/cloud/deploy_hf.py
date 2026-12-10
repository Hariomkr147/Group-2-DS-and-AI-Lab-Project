"""Deploy the packaged Study Desk to a private Hugging Face Docker Space."""
import argparse
from io import BytesIO
from pathlib import Path
from secrets import token_urlsafe
from time import sleep

import httpx2
from dotenv import dotenv_values
from huggingface_hub import CommitOperationAdd, HfApi, get_token
from psycopg import connect, sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo


ROOT = Path(__file__).resolve().parents[1]
ROLE = "study_desk_space"


def hub_call(action, *args, **kwargs):
    for attempt in range(4):
        try:
            return action(*args, **kwargs)
        except httpx2.TransportError:
            if attempt == 3:
                raise
            sleep(2 ** attempt)


def scoped_database(admin_dsn):
    settings = conninfo_to_dict(admin_dsn)
    password = token_urlsafe(36)
    role = sql.Identifier(ROLE)
    with connect(make_conninfo(admin_dsn, sslmode="require", connect_timeout=10)) as db:
        if not db.execute("SELECT to_regclass('universal.packs')").fetchone()[0]:
            raise ValueError("Initialize the universal tutor schema before deploying.")
        if not db.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (ROLE,)).fetchone():
            db.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(password)))
        else:
            db.execute(sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(password)))
        db.execute(sql.SQL("GRANT USAGE ON SCHEMA universal TO {}").format(role))
        db.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA universal TO {}").format(role))
    project_suffix = settings.get("user", "").partition(".")[2]
    username = f"{ROLE}.{project_suffix}" if project_suffix else ROLE
    runtime = make_conninfo(**{
        **settings, "user": username, "password": password, "sslmode": "require", "connect_timeout": "10",
    })
    with connect(runtime) as db:
        db.execute("SELECT count(*) FROM universal.packs").fetchone()
    return runtime


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database_config", type=Path)
    parser.add_argument("--space", default="universal-study-desk")
    parser.add_argument("--code-only", action="store_true", help="Update code on an already configured Space.")
    args = parser.parse_args()
    settings = dotenv_values(ROOT / ".env")
    hf_token = settings.get("HF_TOKEN") or get_token()
    gemini_key = settings.get("GEMINI_API_KEY")
    if not hf_token or not gemini_key:
        raise ValueError("Configure Hugging Face and Gemini credentials before deploying.")
    api = HfApi(token=hf_token)
    owner = hub_call(api.whoami)["name"]
    repository = f"{owner}/{args.space}"
    hub_call(api.create_repo, repository, repo_type="space", space_sdk="docker", private=True, exist_ok=True)
    if not hub_call(api.space_info, repository).private:
        raise ValueError("This Space must be private to serve the course material.")
    if not args.code_only:
        runtime_dsn = scoped_database(dotenv_values(args.database_config)["DATABASE_URL"])
        for key, value in {"DATABASE_URL": runtime_dsn, "GEMINI_API_KEY": gemini_key, "HF_TOKEN": hf_token}.items():
            hub_call(api.add_space_secret, repository, key=key, value=value)
        for key in ("GUARD_MODEL", "ANSWER_MODEL", "HF_ANSWER_REASONING_EFFORT", "GEMINI_REQUESTS_PER_MINUTE",
                    "HF_TUTOR_SPACE_URL", "HF_TUTOR_FALLBACK_MODEL",
                    "EMBED_MODEL", "EMBED_REVISION", "EMBED_DIM", "EMBED_PROVIDER"):
            if settings.get(key):
                hub_call(api.add_space_variable, repository, key=key, value=settings[key])
    files = [ROOT / name for name in ("Dockerfile", ".dockerignore", "requirements.txt", "index.html", "tsconfig.json",
                                      "vite.config.ts", "package.json", "package-lock.json")]
    files.extend(path for path in (ROOT / "tutor").glob("*") if path.suffix in {".py", ".sql"})
    files.extend(path for path in (ROOT / "web").rglob("*") if path.is_file())
    files.append(ROOT / "cloud" / "kaggle_pdf.py")
    operations = [CommitOperationAdd(path_in_repo=path.relative_to(ROOT).as_posix(), path_or_fileobj=path) for path in files]
    operations.append(CommitOperationAdd(path_in_repo="README.md", path_or_fileobj=BytesIO(
        b"---\ntitle: Study Desk\nsdk: docker\napp_port: 7860\n---\n\nPrivate Socratic study workspace.\n",
    )))
    hub_call(api.create_commit, repository, repo_type="space", operations=operations, commit_message="Deploy Study Desk")
    print(f"https://huggingface.co/spaces/{repository}", flush=True)


if __name__ == "__main__":
    main()
