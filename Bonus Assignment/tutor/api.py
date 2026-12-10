import asyncio
import json
import os
import re
import secrets
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Body, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, HttpUrl, ValidationError, model_validator
from starlette.background import BackgroundTask

from tutor.answers import EXERCISE_REQUEST, PROMPT_VERSION, RETRY_STUDY, answer, pipeline_configuration, result
from tutor import follow_up as tutoring_follow_up, learner_safety
from tutor.edition_changes import compare_editions
from tutor.essays import Criterion, bind_rubric, give_feedback, rubric_review
from tutor.gemini_usage import automatic_retry_time
from tutor.importer import SUPPORTED_SUFFIXES, chunks, numbered_source_label, parser_key
from tutor.practice import BKT_INITIAL, BKT_VERSION, MIN_MASTERY_OPPORTUNITIES, diagnostic_status, mastery_step, recommend
from tutor.retrieval import INDEX_KEY, embed, prewarm, vector_sql
from tutor.storage import ROOT, digest, pool, save_original, start, transaction


@asynccontextmanager
async def lifespan(app):
    start()
    warming = None
    if os.getenv("EMBED_PREWARM") == "1":
        warming = asyncio.create_task(asyncio.to_thread(prewarm))
    app.state.embedding_warmup = warming
    try:
        yield
    finally:
        if warming and not warming.done():
            warming.cancel()
        pool.close()


learner_router = APIRouter()
operator_router = APIRouter()


class PackIn(BaseModel):
    title: str = Field(min_length=2, max_length=160)


class InviteIn(BaseModel):
    title: str = Field(min_length=2, max_length=100)


class JoinIn(BaseModel):
    code: str = Field(pattern=r"^[a-zA-Z0-9_-]{36}$")
    label: str = Field(min_length=1, max_length=80)


class AvailabilityIn(BaseModel):
    available: bool


class DiagnosticIn(BaseModel):
    action: Literal["start", "skip"]


class PracticeSharing(BaseModel):
    enabled: bool


class SourceIn(BaseModel):
    scope: Literal["outline", "reading"]
    title: str = Field(min_length=1, max_length=160)
    effective: date | None = None
    expires: date | None = None
    url: HttpUrl | None = None


class Topic(BaseModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    title: str = Field(min_length=1, max_length=160)
    parent: str | None = None
    aliases: list[str] = Field(default_factory=list, max_length=12)
    prerequisites: list[str] = Field(default_factory=list, max_length=12)


def numeric_value(text):
    text = text.strip().replace("−", "-")
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,2}|/\d+)?%?", text, flags=re.ASCII):
        raise ValueError("Enter a decimal, fraction or percentage.")
    try:
        return Fraction(text.removesuffix("%")) / (100 if text.endswith("%") else 1)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError("Enter a finite decimal, fraction or percentage.") from exc


class NumericKey(BaseModel):
    value: str = Field(min_length=1, max_length=64)
    absolute_tolerance: str = Field(default="0", min_length=1, max_length=64)

    @model_validator(mode="after")
    def check_values(self):
        numeric_value(self.value)
        if numeric_value(self.absolute_tolerance) < 0:
            raise ValueError("Absolute tolerance must be nonnegative.")
        return self


class Item(BaseModel):
    skill: str
    prompt: str = Field(min_length=1, max_length=1600)
    choices: list[str] = Field(default_factory=list, max_length=6)
    answer: int | None = Field(default=None, ge=0)
    numeric: NumericKey | None = None
    rubric: list[Criterion] | None = Field(default=None, min_length=1, max_length=6)
    hint: str = Field(min_length=1, max_length=1600)
    explanation: str = Field(min_length=1, max_length=2400)


class PublishIn(BaseModel):
    version: UUID
    outline: list[Topic] | None = Field(default=None, max_length=200)
    items: list[Item] = Field(default_factory=list, max_length=200)
    review_revision: int | None = Field(default=None, ge=0)
    compared_against: UUID | None = None


class DraftReviewIn(BaseModel):
    review_revision: int = Field(ge=0)
    outline: list[Topic] = Field(max_length=200)
    passage: UUID | None = None
    topic_ids: list[Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]] | None = Field(default=None, max_length=200)


class SessionIn(BaseModel):
    pack: UUID
    resume: bool = False


class SourcePreview(BaseModel):
    body: str
    locator: str
    title: str
    filename: str
    effective: date | None
    expires: date | None = None
    url: HttpUrl | None = None


class SourceTextIn(BaseModel):
    body: str = Field(min_length=1, max_length=12000)
    passage: UUID | None = None
    revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    page: int | None = Field(default=None, ge=1, le=500)

    @model_validator(mode="after")
    def check_target(self):
        if not self.body.strip():
            raise ValueError("Enter text from the original source.")
        if self.page is None and self.passage is not None and self.revision is not None:
            if len(self.body.split()) > 250 or len(self.body) > 6000:
                raise ValueError("Keep a passage correction within 250 words and 6,000 characters.")
        elif self.page is None or self.passage is not None or self.revision is not None:
            raise ValueError("Choose a passage or a missing page or slide.")
        return self


class MessageIn(BaseModel):
    request: UUID
    text: str = Field(min_length=1, max_length=2400)
    mode: Literal["ask", "practice", "review"] = "ask"
    item: UUID | None = None
    topic: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def require_question(self):
        if not self.text.strip():
            raise ValueError("Write a question before sending.")
        return self


class RetryTurnIn(BaseModel):
    token: UUID


class DeviceLinkIn(BaseModel):
    code: str = Field(pattern=r"^[A-Za-z0-9_-]{32}$")
    label: str = Field(min_length=1, max_length=70)


class AttemptIn(BaseModel):
    request: UUID
    item: UUID
    choice: int | None = Field(default=None, ge=0, le=5)
    value: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def check_response(self):
        if (self.choice is None) == (self.value is None):
            raise ValueError("Submit one choice or one numeric value.")
        return self


class FeedbackIn(BaseModel):
    reason: Literal["incorrect", "citation", "scope", "unclear"]
    detail: str = Field(default="", max_length=800)


class EssayIn(BaseModel):
    request: UUID
    item: UUID
    text: str = Field(min_length=1, max_length=4000)


def found(row):
    if row is None:
        raise HTTPException(404, "This resource is unavailable.")
    return row


def learner_token(authorization: Annotated[str | None, Header()] = None,
                  x_study_learner: Annotated[str | None, Header()] = None):
    token = x_study_learner or (authorization[7:] if authorization and authorization.startswith("Bearer ") else None)
    if not token or len(token) > 121:
        raise HTTPException(401, "Start a learner profile.")
    return token


LearnerToken = Annotated[str, Depends(learner_token)]


def learner(token: LearnerToken):
    with transaction() as db:
        key = digest(token.encode())
        row = db.execute("""
            SELECT id FROM learners WHERE token_hash=%s
            UNION ALL SELECT learner AS id FROM learner_devices WHERE token_hash=%s
            LIMIT 1
        """, (key, key)).fetchone()
    if not row:
        raise HTTPException(401, "This learner profile is unavailable.")
    return row["id"]


Learner = Annotated[UUID, Depends(learner)]


def editor(user: Learner, x_editor_token: Annotated[str | None, Header()] = None):
    expected = os.getenv("TUTOR_EDITOR_TOKEN", "")
    if not expected or not secrets.compare_digest((x_editor_token or "").encode(), expected.encode()):
        raise HTTPException(403, "Enter a valid editor passphrase.")
    return user


Editor = Annotated[UUID, Depends(editor)]


def pack_access(alias):
    return f"""({alias}.owner=%s OR {alias}.public OR EXISTS (
        SELECT 1 FROM workspace_memberships wm WHERE wm.workspace={alias}.owner AND wm.learner=%s
    ))"""


@operator_router.get("/v1/me/workspace")
def owned_workspace(user: Editor):
    with transaction() as db:
        workspace = db.execute("SELECT title FROM workspaces WHERE owner=%s", (user,)).fetchone()
        members = db.execute("""
            SELECT learner,label,joined_at FROM workspace_memberships WHERE workspace=%s ORDER BY joined_at,learner
        """, (user,)).fetchall()
        invites = db.execute("""
            SELECT id,expires_at FROM workspace_invites
            WHERE workspace=%s AND used_by IS NULL AND expires_at>now() ORDER BY expires_at
        """, (user,)).fetchall()
    return {"title": workspace["title"] if workspace else "", "members": members, "invites": invites}


@operator_router.post("/v1/me/workspace/invites", status_code=201)
def create_invite(body: InviteIn, user: Editor):
    title = body.title.strip()
    if len(title) < 2:
        raise HTTPException(422, "Enter a classroom name.")
    code = secrets.token_urlsafe(27)
    with transaction() as db:
        db.execute("""
            INSERT INTO workspaces(owner,title) VALUES (%s,%s) ON CONFLICT (owner) DO UPDATE SET title=EXCLUDED.title
        """, (user, title))
        invite = db.execute("""
            INSERT INTO workspace_invites(id,workspace,code_hash,expires_at)
            VALUES (%s,%s,%s,now()+interval '24 hours') RETURNING id,expires_at
        """, (uuid4(), user, digest(code.encode()))).fetchone()
    return {**invite, "code": code}


@learner_router.post("/v1/workspaces/join")
def join_workspace(body: JoinIn, user: Learner):
    name = body.label.strip()
    if not name:
        raise HTTPException(422, "Enter a display name for the course owner.")
    with transaction() as db:
        invitation = found(db.execute("""
            UPDATE workspace_invites SET used_by=%s
            WHERE code_hash=%s AND used_by IS NULL AND expires_at>now() AND workspace<>%s
            RETURNING workspace
        """, (user, digest(body.code.encode()), user)).fetchone())
        workspace = invitation["workspace"]
        db.execute("""
            INSERT INTO workspace_memberships(workspace,learner,label) VALUES (%s,%s,%s)
            ON CONFLICT (workspace,learner) DO UPDATE SET label=EXCLUDED.label
        """, (workspace, user, name))
        record = db.execute("SELECT title FROM workspaces WHERE owner=%s", (workspace,)).fetchone()
    return record


@operator_router.delete("/v1/me/workspace/invites/{invite}", status_code=204)
def cancel_invite(invite: UUID, user: Editor):
    with transaction() as db:
        found(db.execute("""
            DELETE FROM workspace_invites WHERE id=%s AND workspace=%s AND used_by IS NULL RETURNING id
        """, (invite, user)).fetchone())


@operator_router.delete("/v1/me/workspace/members/{member}", status_code=204)
def remove_member(member: UUID, user: Editor):
    with transaction() as db:
        found(db.execute("""
            DELETE FROM workspace_memberships WHERE workspace=%s AND learner=%s RETURNING learner
        """, (user, member)).fetchone())


@learner_router.get("/v1/health")
def health(request: Request):
    warmup = request.app.state.embedding_warmup
    warm = warmup.result() if warmup is not None and warmup.done() else None
    return {"ok": True, "gemini_configured": bool(os.getenv("GEMINI_API_KEY")),
            "index": INDEX_KEY, "embedding_warm": warm, "pipeline": pipeline_configuration()}


@learner_router.post("/v1/learners", status_code=201)
def profile():
    token = secrets.token_urlsafe(32)
    with transaction() as db:
        db.execute("INSERT INTO learners(id,token_hash) VALUES (%s,%s)", (uuid4(), digest(token.encode())))
    return {"token": token}


@learner_router.get("/v1/me/practice-sharing", response_model=PracticeSharing)
def practice_sharing(user: Learner):
    with transaction() as db:
        return found(db.execute("SELECT kt_consent_at IS NOT NULL AS enabled FROM learners WHERE id=%s", (user,)).fetchone())


@learner_router.put("/v1/me/practice-sharing", response_model=PracticeSharing)
def set_practice_sharing(body: PracticeSharing, user: Learner):
    with transaction() as db:
        return found(db.execute("""
            UPDATE learners SET kt_consent_at=CASE WHEN %s THEN COALESCE(kt_consent_at,clock_timestamp()) ELSE NULL END
            WHERE id=%s RETURNING kt_consent_at IS NOT NULL AS enabled
        """, (body.enabled, user)).fetchone())


@learner_router.post("/v1/me/device-link", status_code=201)
def create_device_link(response: Response, user: Learner):
    code = secrets.token_urlsafe(24)
    with transaction() as db:
        link = db.execute("""
            INSERT INTO learner_device_links(learner,code_hash,expires_at)
            VALUES (%s,%s,now()+interval '10 minutes')
            ON CONFLICT (learner) DO UPDATE SET code_hash=EXCLUDED.code_hash,expires_at=EXCLUDED.expires_at
            RETURNING expires_at
        """, (user, digest(code.encode()))).fetchone()
    response.headers["Cache-Control"] = "no-store"
    return {"code": code, "expires_at": link["expires_at"]}


@learner_router.post("/v1/device-link/redeem", status_code=201)
def redeem_device_link(body: DeviceLinkIn, response: Response):
    name = body.label.strip()
    if not name:
        raise HTTPException(422, "Enter a name for this browser.")
    token = secrets.token_urlsafe(32)
    with transaction() as db:
        link = found(db.execute("""
            DELETE FROM learner_device_links WHERE code_hash=%s AND expires_at>now() RETURNING learner
        """, (digest(body.code.encode()),)).fetchone())
        db.execute("INSERT INTO learner_devices(id,learner,token_hash,label) VALUES (%s,%s,%s,%s)",
                   (uuid4(), link["learner"], digest(token.encode()), name))
    response.headers["Cache-Control"] = "no-store"
    return {"token": token}


@learner_router.get("/v1/me/linked-devices")
def linked_devices(user: Learner, token: LearnerToken):
    with transaction() as db:
        return db.execute("""
            SELECT id,label,linked_at,token_hash=%s AS current FROM learner_devices
            WHERE learner=%s ORDER BY linked_at DESC,id DESC
        """, (digest(token.encode()), user)).fetchall()


@learner_router.delete("/v1/me/linked-devices/{device}", status_code=204)
def unlink_device(device: UUID, user: Learner):
    with transaction() as db:
        found(db.execute("DELETE FROM learner_devices WHERE id=%s AND learner=%s RETURNING id", (device, user)).fetchone())


@learner_router.get("/v1/packs")
def packs(request: Request, user: Learner):
    with transaction() as db:
        return db.execute(f"""
            SELECT p.id,p.title,p.active,p.owner=%s AS owned,v.edition,v.language,v.outline,
                (SELECT count(*) FROM available_sources s WHERE s.version=p.active AND s.scope='reading') AS readings
            FROM packs p LEFT JOIN versions v ON p.active=v.id
            WHERE (%s AND p.owner=%s) OR (p.active IS NOT NULL AND {pack_access("p")})
            ORDER BY p.title, p.id
        """, (user, request.app.state.editor_enabled, user, user, user)).fetchall()


@operator_router.post("/v1/packs", status_code=201)
def create_pack(body: PackIn, user: Editor):
    with transaction() as db:
        return db.execute("INSERT INTO packs(id,owner,title) VALUES (%s,%s,%s) RETURNING id,title",
                          (uuid4(), user, body.title.strip())).fetchone()


def matching_import(db, pack, edition, language, files, *, exclude=None):
    return db.execute("""
        SELECT i.id,i.version,i.status FROM imports i JOIN versions v ON v.id=i.version
        WHERE v.pack=%s AND v.edition=%s AND v.language=%s AND v.index_key=%s AND v.parser_key=%s
          AND i.files=%s AND i.status<>'failed' AND i.id IS DISTINCT FROM %s::uuid
        ORDER BY v.created_at DESC LIMIT 1
    """, (pack, edition, language, INDEX_KEY, parser_key(files), Jsonb(files), exclude)).fetchone()


@operator_router.post("/v1/packs/{pack}/imports", status_code=202)
def upload(pack: UUID, user: Editor, metadata: Annotated[str, Form()], files: Annotated[list[UploadFile], File()]):
    from pydantic import TypeAdapter

    try:
        info = json.loads(metadata)
        sources = TypeAdapter(list[SourceIn]).validate_python(info["sources"])
        edition, language = str(info["edition"]).strip(), str(info["language"]).strip()
    except (ValueError, KeyError, TypeError):
        raise HTTPException(422, "Supply edition, language and source details.")
    if not (1 <= len(edition) <= 120 and 1 <= len(language) <= 40 and 1 <= len(files) <= 10 and len(files) == len(sources)):
        raise HTTPException(422, "Supply an edition, a language and one to ten described files.")
    if sum(source.scope == "outline" for source in sources) != 1:
        raise HTTPException(422, "Choose one syllabus outline file.")
    with transaction() as db:
        found(db.execute("SELECT id FROM packs WHERE id=%s AND owner=%s", (pack, user)).fetchone())
    received = []
    keys = set()
    for file, source in zip(files, sources, strict=True):
        filename = Path(file.filename or "").name
        if Path(filename).suffix.lower() not in SUPPORTED_SUFFIXES:
            raise HTTPException(422, "Upload a PDF, Word (.docx), PowerPoint (.pptx), Markdown, text, HTML or WebVTT file.")
        if source.effective and source.expires and source.expires < source.effective:
            raise HTTPException(422, "Source expiry precedes its effective date.")
        content = file.file.read(12 * 1024 * 1024 + 1)
        if not content or len(content) > 12 * 1024 * 1024:
            raise HTTPException(422, "Use nonempty files up to 12 MiB.")
        sha = save_original(content)
        key = (sha, source.scope)
        if key in keys:
            raise HTTPException(422, "Remove duplicate files.")
        keys.add(key)
        received.append({**source.model_dump(mode="json"), "sha": sha, "filename": filename})
    with transaction() as db:
        db.execute("SELECT id FROM packs WHERE id=%s FOR UPDATE", (pack,))
        existing = matching_import(db, pack, edition, language, received)
        if existing:
            return existing
        version, job = uuid4(), uuid4()
        db.execute("INSERT INTO versions(id,pack,edition,language,outline,index_key,parser_key) VALUES (%s,%s,%s,%s,'[]',%s,%s)",
                   (version, pack, edition, language, INDEX_KEY, parser_key(received)))
        db.execute("INSERT INTO imports(id,version,files) VALUES (%s,%s,%s)", (job, version, Jsonb(received)))
    return {"id": job, "version": version, "status": "queued"}


def import_job(db, job, user, *, lock=False):
    query = """
        SELECT i.id,i.status,i.notes,i.retry_at,i.review_revision,v.id AS version,v.outline,v.edition,p.id AS pack,
            v.language,v.index_key,i.files,COALESCE(i.lease<=now(),TRUE) AS lease_expired
        FROM imports i JOIN versions v ON v.id=i.version JOIN packs p ON p.id=v.pack
        WHERE i.id=%s AND p.owner=%s
    """
    return found(db.execute(query + (" FOR UPDATE OF i" if lock else ""), (job, user)).fetchone())


def import_retry_reason(row):
    if row["status"] == "failed":
        return "failed"
    if row["status"] == "running" and row["lease_expired"]:
        return "interrupted"
    if row["status"] == "queued" and row["index_key"] != INDEX_KEY:
        return "model_changed"
    return None


@operator_router.post("/v1/jobs/{job}/retry", status_code=202)
def retry_import(job: UUID, user: Editor):
    with transaction() as db:
        found(db.execute("""
            SELECT p.id FROM imports i JOIN versions v ON v.id=i.version JOIN packs p ON p.id=v.pack
            WHERE i.id=%s AND p.owner=%s FOR UPDATE OF p
        """, (job, user)).fetchone())
        row = import_job(db, job, user, lock=True)
        if import_retry_reason(row) is None:
            if row["status"] in ("queued", "running"):
                return {"id": job, "version": row["version"], "status": row["status"]}
            raise HTTPException(409, "This edition is ready for review or has already been published.")
        existing = matching_import(db, row["pack"], row["edition"], row["language"], row["files"], exclude=job)
        if existing:
            return existing
        db.execute("UPDATE versions SET index_key=%s,parser_key=%s WHERE id=%s", (INDEX_KEY, parser_key(row["files"]), row["version"]))
        db.execute("UPDATE imports SET status='queued',notes='[]',attempts=0,lease=NULL,retry_at=NULL WHERE id=%s", (job,))
    return {"id": job, "version": row["version"], "status": "queued"}


@operator_router.get("/v1/jobs/{job}")
def get_job(job: UUID, user: Editor):
    with transaction() as db:
        row = import_job(db, job, user)
        data = {key: row[key] for key in ("id", "version", "status", "notes", "outline", "edition", "pack", "retry_at", "review_revision")}
        data["retry_reason"] = import_retry_reason(row)
        data["sources"] = db.execute("""
            SELECT s.id,s.title,s.scope,s.filename,s.missing_pages,count(p.id) AS passages,
                   EXISTS(SELECT 1 FROM source_withdrawals w WHERE w.pack=%s AND w.sha=s.sha) AS withdrawn,
                   (array_agg(p.body ORDER BY p.ordinal) FILTER (WHERE p.id IS NOT NULL))[1] AS preview,
                   (array_agg(p.locator ORDER BY p.ordinal) FILTER (WHERE p.id IS NOT NULL))[1] AS locator,
                   (array_agg(p.id ORDER BY p.ordinal) FILTER (WHERE p.id IS NOT NULL))[1] AS citation_id
            FROM sources s LEFT JOIN passages p ON p.source=s.id WHERE s.version=%s GROUP BY s.id ORDER BY s.scope,s.title
        """, (data["pack"], data["version"])).fetchall()
        return data


@operator_router.put("/v1/sources/{source}/availability")
def change_source_availability(source: UUID, body: AvailabilityIn, user: Editor):
    with transaction() as db:
        info = found(db.execute("""
            SELECT s.sha,p.id AS pack FROM sources s JOIN versions v ON v.id=s.version
            JOIN packs p ON p.id=v.pack JOIN imports i ON i.version=v.id
            WHERE s.id=%s AND p.owner=%s AND i.status='published' AND s.scope='reading'
        """, (source, user)).fetchone())
        if body.available:
            db.execute("DELETE FROM source_withdrawals WHERE pack=%s AND sha=%s", (info["pack"], info["sha"]))
        else:
            db.execute("INSERT INTO source_withdrawals(pack,sha) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                       (info["pack"], info["sha"]))
    return {"available": body.available}


@operator_router.get("/v1/packs/{pack}/editions")
def editions(pack: UUID, user: Editor):
    with transaction() as db:
        current = found(db.execute("SELECT active FROM packs WHERE id=%s AND owner=%s", (pack, user)).fetchone())
        return db.execute("""
            SELECT v.id AS version,i.id AS job,v.edition,v.language,i.status,v.created_at,
                   COALESCE(v.id=%s,FALSE) AS active
            FROM versions v JOIN imports i ON i.version=v.id WHERE v.pack=%s
            ORDER BY v.created_at DESC, v.id DESC
        """, (current["active"], pack)).fetchall()


def job_source(db, job, source, user, *, lock=False):
    query = """
        SELECT s.filename,s.sha,s.missing_pages,i.status,v.index_key FROM imports i
        JOIN versions v ON v.id=i.version JOIN packs p ON p.id=v.pack
        JOIN sources s ON s.version=v.id WHERE i.id=%s AND p.owner=%s AND s.id=%s
    """
    return found(db.execute(query + (" FOR UPDATE OF i" if lock else ""), (job, user, source)).fetchone())


@operator_router.get("/v1/jobs/{job}/passages")
def job_passages(job: UUID, source: UUID, user: Editor, offset: Annotated[int, Query(ge=0)] = 0):
    with transaction() as db:
        info = job_source(db, job, source, user)
        rows = db.execute("""
            SELECT id,locator,body,topics,reviewed_topics FROM passages WHERE source=%s
            ORDER BY CASE WHEN %s AND locator ~ '^(Page|Slide) [0-9]+$' THEN split_part(locator,' ',2)::int ELSE 0 END, ordinal
            LIMIT 13 OFFSET %s
        """, (source, numbered_source_label(info["filename"]) is not None, offset)).fetchall()
    passages = [{**row, "revision": digest(row["body"].encode())} for row in rows[:12]]
    return {"passages": passages, "previous": max(0, offset - 12) if offset else None,
            "next": offset + 12 if len(rows) > 12 else None}


@operator_router.get("/v1/jobs/{job}/sources/{source}/original")
def job_original(job: UUID, source: UUID, user: Editor):
    with transaction() as db:
        row = job_source(db, job, source, user)
    return original_file(row)


def check_text_edit(db, job, source, user, body, *, lock=False):
    row = job_source(db, job, source, user, lock=lock)
    if row["status"] != "review":
        raise HTTPException(409, "Source text can only be edited before publication.")
    if row["index_key"] != INDEX_KEY:
        raise HTTPException(409, "This draft uses a different embedding model. Import its files in a new edition.")
    if body.page is not None:
        label = numbered_source_label(row["filename"])
        if not label:
            raise HTTPException(409, "This source has no numbered pages or slides to transcribe.")
        if body.page not in row["missing_pages"]:
            raise HTTPException(409, f"This {label.lower()} is no longer missing. Reload the source passages.")
    else:
        current = found(db.execute("SELECT body FROM passages WHERE id=%s AND source=%s", (body.passage, source)).fetchone())
        if digest(current["body"].encode()) != body.revision:
            raise HTTPException(409, "The passage was edited in another session. Reload the source passages.")
    return row


@operator_router.put("/v1/jobs/{job}/sources/{source}/text", status_code=204)
def edit_source_text(job: UUID, source: UUID, body: SourceTextIn, user: Editor):
    with transaction() as db:
        check_text_edit(db, job, source, user, body)
    pieces = list(chunks(body.body.strip())) if body.page is not None else [body.body.strip()]
    try:
        vectors = [vector_sql(vector) for vector in embed(pieces)]
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(503, "The search index could not update. Retry when the embedding model is available.") from exc
    with transaction() as db:
        row = check_text_edit(db, job, source, user, body, lock=True)
        if body.page is not None:
            locator = f"{numbered_source_label(row['filename'])} {body.page}"
            ordinal = db.execute("SELECT COALESCE(MAX(ordinal),-1)+1 AS next FROM passages WHERE source=%s", (source,)).fetchone()["next"]
            with db.cursor() as cur:
                cur.executemany("""
                    INSERT INTO passages(id,source,ordinal,locator,body,topics,embedding)
                    VALUES (%s,%s,%s,%s,%s,'{}',%s::vector)
                """, [(uuid4(), source, ordinal + i, locator, text, vector)
                       for i, (text, vector) in enumerate(zip(pieces, vectors, strict=True))])
            db.execute("UPDATE sources SET missing_pages=array_remove(missing_pages,%s) WHERE id=%s", (body.page, source))
        else:
            db.execute("UPDATE passages SET body=%s,topics='{}',reviewed_topics=NULL,embedding=%s::vector WHERE id=%s",
                       (pieces[0], vectors[0], body.passage))
        db.execute("UPDATE imports SET review_revision=review_revision+1 WHERE id=%s", (job,))
    return Response(status_code=204)


TOPIC_MATCH = """
    CASE WHEN p.reviewed_topics IS NOT NULL THEN topic->>'id'=ANY(p.reviewed_topics)
    ELSE (strpos(lower(p.locator || ' ' || p.body), lower(topic->>'title'))>0 OR EXISTS (
            SELECT 1 FROM jsonb_array_elements_text(COALESCE(topic->'aliases','[]')) AS a(value)
            WHERE a.value<>'' AND strpos(lower(p.locator || ' ' || p.body),lower(a.value))>0
    )) END
"""


@operator_router.post("/v1/jobs/{job}/coverage")
def draft_coverage(job: UUID, topics: Annotated[list[Topic], Body(max_length=200)], user: Editor):
    with transaction() as db:
        row = found(db.execute("""
            SELECT v.id,i.status FROM imports i JOIN versions v ON v.id=i.version JOIN packs p ON p.id=v.pack
            WHERE i.id=%s AND p.owner=%s AND i.status IN ('review','published')
        """, (job, user)).fetchone())
        match = "topic->>'id'=ANY(p.topics)" if row["status"] == "published" else TOPIC_MATCH
        counts = db.execute(f"""
            SELECT topic->>'id' AS topic,count(DISTINCT p.id) AS passages
            FROM jsonb_array_elements(%s::jsonb) topic
            JOIN available_sources s ON s.version=%s AND s.scope='reading'
            JOIN passages p ON p.source=s.id AND ({match})
            GROUP BY 1
        """, (Jsonb([topic.model_dump() for topic in topics]), row["id"])).fetchall()
    observed = {entry["topic"]: entry["passages"] for entry in counts}
    return {topic.id: observed.get(topic.id, 0) for topic in topics}


def validate_outline(outline):
    seen = set()
    for topic in outline:
        if topic["id"] in seen or (topic["parent"] is not None and topic["parent"] not in seen):
            raise HTTPException(422, "Topics need unique IDs and parents must precede their children.")
        seen.add(topic["id"])
    if not seen:
        raise HTTPException(422, "Add at least one syllabus topic.")
    remaining = {topic["id"]: set(topic.get("prerequisites", [])) for topic in outline}
    if any(ids - seen for ids in remaining.values()):
        raise HTTPException(422, "Prerequisites must refer to topics in this edition.")
    while remaining:
        ready = {topic for topic, ids in remaining.items() if not ids}
        if not ready:
            raise HTTPException(422, "Prerequisites must form a path without cycles.")
        remaining = {topic: ids - ready for topic, ids in remaining.items() if topic not in ready}
    return seen


@operator_router.put("/v1/jobs/{job}/review")
def save_draft_review(job: UUID, body: DraftReviewIn, user: Editor):
    with transaction() as db:
        draft = import_job(db, job, user, lock=True)
        if draft["status"] != "review" or draft["review_revision"] != body.review_revision:
            raise HTTPException(409, "The draft changed. Reopen the edition before saving.")
        outline = [topic.model_dump() for topic in body.outline]
        known = validate_outline(outline)
        if set(body.topic_ids or []) - known or (body.topic_ids is not None and body.passage is None):
            raise HTTPException(422, "Link a reading passage to topics in this outline.")
        if body.passage:
            reviewed = list(dict.fromkeys(body.topic_ids)) if body.topic_ids is not None else None
            found(db.execute("""
                UPDATE passages p SET reviewed_topics=%s
                FROM sources s WHERE p.id=%s AND p.source=s.id AND s.version=%s AND s.scope='reading'
                RETURNING p.id
            """, (reviewed, body.passage, draft["version"])).fetchone())
        db.execute("UPDATE versions SET outline=%s WHERE id=%s", (Jsonb(outline), draft["version"]))
        return db.execute("""
            UPDATE imports SET review_revision=review_revision+1 WHERE id=%s RETURNING review_revision
        """, (job,)).fetchone()


@operator_router.post("/v1/jobs/{job}/changes")
def draft_changes(job: UUID, topics: Annotated[list[Topic], Body(max_length=200)], user: Editor):
    outline = [topic.model_dump() for topic in topics]
    if outline:
        validate_outline(outline)
    with transaction() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        draft = import_job(db, job, user)
        if draft["status"] != "review":
            raise HTTPException(409, "Open an unpublished edition to check its changes.")
        active = db.execute("""
            SELECT v.id,v.edition,v.outline FROM packs p JOIN versions v ON v.id=p.active WHERE p.id=%s
        """, (draft["pack"],)).fetchone()
        if not active:
            return {"baseline": None, "sources": [], "topics": [], "items": []}
        sources = db.execute("""
            SELECT id,version,title,filename,sha,scope,effective,expires,url,missing_pages FROM sources
            WHERE version=ANY(%s::uuid[]) ORDER BY scope,filename,id
        """, ([active["id"], draft["version"]],)).fetchall()
        passages = db.execute(f"""
            SELECT p.id,p.source,p.locator,s.version,encode(sha256(convert_to(p.body,'UTF8')),'hex') AS body_hash,
                   CASE WHEN s.version=%s THEN p.topics ELSE ARRAY(
                     SELECT topic->>'id' FROM jsonb_array_elements(%s::jsonb) AS topic WHERE {TOPIC_MATCH}
                   ) END AS topics
            FROM passages p JOIN sources s ON s.id=p.source
            WHERE s.version=ANY(%s::uuid[]) ORDER BY p.source,p.ordinal
        """, (active["id"], Jsonb(outline), [active["id"], draft["version"]])).fetchall()
        items = db.execute("SELECT id,skill,prompt,essay_rubric FROM items WHERE version=%s ORDER BY skill,id",
                           (active["id"],)).fetchall()
    active_sources = [row for row in sources if row["version"] == active["id"]]
    draft_sources = [row for row in sources if row["version"] == draft["version"]]
    active_passages = [row for row in passages if row["version"] == active["id"]]
    draft_passages = [row for row in passages if row["version"] == draft["version"]]
    changes = compare_editions(active_sources, draft_sources, active_passages, draft_passages, active["outline"], outline, items)
    return {"baseline": {"id": active["id"], "edition": active["edition"]}, **changes}


@operator_router.post("/v1/packs/{pack}/publish")
def publish(pack: UUID, body: PublishIn, user: Editor):
    with transaction() as db:
        locked_pack = found(db.execute("SELECT active FROM packs WHERE id=%s AND owner=%s FOR UPDATE", (pack, user)).fetchone())
        if "compared_against" in body.model_fields_set and body.compared_against != locked_pack["active"]:
            raise HTTPException(409, "The active edition changed. Compare the draft again before publishing.")
        version = found(db.execute("""
            SELECT v.outline,i.status,i.review_revision FROM versions v JOIN imports i ON v.id=i.version
            WHERE v.id=%s AND v.pack=%s FOR UPDATE OF i
        """, (body.version, pack)).fetchone())
        if version["status"] == "published" and not body.items and body.outline is None:
            db.execute("UPDATE packs SET active=%s WHERE id=%s", (body.version, pack))
            return {"version": body.version}
        if version["status"] != "review":
            raise HTTPException(409, "This edition is unavailable for review.")
        if body.review_revision is not None and body.review_revision != version["review_revision"]:
            raise HTTPException(409, "The draft changed. Reopen the edition before publishing.")
        outline = [topic.model_dump() for topic in body.outline] if body.outline is not None else version["outline"]
        seen = validate_outline(outline)
        for item in body.items:
            multiple_choice = item.answer is not None and 2 <= len(item.choices) and item.answer < len(item.choices)
            modes = sum((multiple_choice, item.numeric is not None, item.rubric is not None))
            stray_choices = not multiple_choice and (item.answer is not None or item.choices)
            if item.skill not in seen or modes != 1 or stray_choices or any(not choice.strip() or len(choice) > 500 for choice in item.choices):
                raise HTTPException(422, "Practice items need a reviewed skill and one valid format: choices, numeric key, or written rubric.")
            try:
                rubric = bind_rubric(db, body.version, item.rubric) if item.rubric else None
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            db.execute("""
                INSERT INTO items(id,version,skill,prompt,choices,answer,hint,explanation,numeric_key,essay_rubric)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (uuid4(), body.version, item.skill, item.prompt, Jsonb(item.choices),
                  item.answer if item.answer is not None else -1, item.hint, item.explanation,
                  Jsonb(item.numeric.model_dump()) if item.numeric else None, Jsonb(rubric) if rubric else None))
        db.execute(f"""
            UPDATE passages p SET topics=ARRAY(
                SELECT topic->>'id' FROM jsonb_array_elements(%s) AS topic
                WHERE {TOPIC_MATCH}
            )
            FROM sources s WHERE s.version=%s AND s.id=p.source
        """, (Jsonb(outline), body.version))
        db.execute("UPDATE versions SET outline=%s WHERE id=%s", (Jsonb(outline), body.version))
        db.execute("UPDATE imports SET status='published' WHERE version=%s", (body.version,))
        db.execute("UPDATE packs SET active=%s WHERE id=%s", (body.version, pack))
        return {"version": body.version}


@learner_router.post("/v1/sessions", status_code=201)
def new_session(body: SessionIn, response: Response, user: Learner):
    with transaction() as db:
        pack = found(db.execute(f"""
            SELECT active FROM packs p WHERE id=%s AND active IS NOT NULL AND {pack_access("p")}
        """, (body.pack, user, user)).fetchone())
        if body.resume:
            db.execute("SELECT id FROM learners WHERE id=%s FOR UPDATE", (user,))
            prior = db.execute("""
                SELECT id FROM sessions WHERE learner=%s AND version=%s ORDER BY created_at DESC,id DESC LIMIT 1
            """, (user, pack["active"])).fetchone()
            if prior:
                response.status_code = 200
                return {"id": prior["id"], "version": pack["active"]}
        key = uuid4()
        db.execute("INSERT INTO sessions(id,learner,version) VALUES (%s,%s,%s)", (key, user, pack["active"]))
    return {"id": key, "version": pack["active"]}


@learner_router.get("/v1/packs/{pack}/saved-editions")
def saved_editions(pack: UUID, user: Learner):
    with transaction() as db:
        return db.execute(f"""
            SELECT v.id AS version,v.edition,v.language,ss.id AS session,
                   (SELECT count(*) FROM available_sources s WHERE s.version=v.id AND s.scope='reading') AS readings
            FROM packs p JOIN versions v ON v.pack=p.id
            JOIN LATERAL (
                SELECT s.id FROM sessions s WHERE s.version=v.id AND s.learner=%s
                ORDER BY s.created_at DESC,s.id DESC LIMIT 1
            ) ss ON TRUE
            WHERE p.id=%s AND v.id<>p.active AND {pack_access("p")}
            ORDER BY v.created_at DESC,v.id DESC
        """, (user, pack, user, user)).fetchall()


@learner_router.get("/v1/packs/{pack}/chats")
def saved_chats(pack: UUID, user: Learner, offset: Annotated[int, Query(ge=0)] = 0):
    page_size = 20
    with transaction() as db:
        rows = db.execute(f"""
            WITH history AS (
                SELECT s.id,s.created_at,s.version,v.edition,v.language
                FROM sessions s JOIN versions v ON v.id=s.version JOIN packs p ON p.id=v.pack
                WHERE p.id=%s AND s.learner=%s AND {pack_access("p")}
                ORDER BY s.created_at DESC,s.id DESC LIMIT %s OFFSET %s
            )
            SELECT h.*, first_turn.title,
                (SELECT count(*) FROM available_sources s WHERE s.version=h.version AND s.scope='reading') AS readings
            FROM history h
            LEFT JOIN LATERAL (
                SELECT CASE WHEN result->>'status'='safety_support' THEN 'Support resources'
                    ELSE left(regexp_replace(btrim(question), '[[:space:]]+', ' ', 'g'), 100) END AS title
                FROM messages WHERE session=h.id ORDER BY created_at,request LIMIT 1
            ) first_turn ON true
            ORDER BY h.created_at DESC,h.id DESC
        """, (pack, user, user, user, page_size + 1, offset)).fetchall()
    return {"chats": rows[:page_size], "has_more": len(rows) > page_size}


def session(db, key, user, *, lock=False):
    query = f"""
        SELECT v.*,p.title AS pack_title FROM sessions ss JOIN versions v ON v.id=ss.version JOIN packs p ON p.id=v.pack
        WHERE ss.id=%s AND ss.learner=%s AND {pack_access("p")}
    """
    return found(db.execute(query + (" FOR UPDATE OF ss" if lock else ""), (key, user, user, user)).fetchone())


def cited_ids(output):
    ids = {citation["id"] for citation in output.get("citations", [])}
    ids.update(criterion["citation"]["id"] for criterion in output.get("criteria", []))
    return ids


def available_ids(db, edition, outputs):
    ids = set().union(*(cited_ids(output) for output in outputs))
    if not ids:
        return set()
    return {str(row["id"]) for row in db.execute("""
        SELECT p.id FROM passages p JOIN available_sources s ON s.id=p.source
        WHERE s.version=%s AND p.id=ANY(%s::uuid[])
    """, (edition, list(ids))).fetchall()}


def accessible_answer(output, allowed):
    if cited_ids(output) <= allowed:
        return output
    trace = {key: value for key, value in output.get("trace", {}).items() if key != "stages"}
    if output.get("retry_token"):
        paragraphs = [part for part in output.get("paragraphs", []) if set(part["passage_ids"]) <= allowed]
        text = RETRY_STUDY if output.get("paragraphs") and not paragraphs else output["text"]
        return {**output, "text": text, "paragraphs": paragraphs,
                "citations": [entry for entry in output["citations"] if entry["id"] in allowed], "trace": trace}
    return {**result("missing_evidence", "This answer referenced a reading that is currently unavailable."), "trace": trace}


def recheck_token(output, runner, question=""):
    status = output["status"]
    failed_hint = status in {"unverified", "missing_evidence", "invalid_response"}
    missed_follow_up = status == "clarify" and tutoring_follow_up.needs_smaller_step(question)
    if runner is None or not (failed_hint or missed_follow_up):
        return None
    prompt = output.get("models", {}).get("prompt")
    token = output.get("retry_token")
    if prompt and prompt != PROMPT_VERSION and (not token or output.get("recheck_available")):
        return token or str(runner)
    return None


def present_answer(output, allowed, runner=None, question=""):
    presented = accessible_answer(output, allowed)
    if presented["status"] in {"unverified", "invalid_response"}:
        presented = {**presented, "text": EXERCISE_REQUEST}
    elif presented["status"] == "model_unavailable" and "verification service" in presented.get("text", "").casefold():
        presented = {**presented, "text": RETRY_STUDY}
    if token := recheck_token(output, runner, question):
        return {**presented, "retry_token": token, "recheck_available": True}
    return presented


def practice_items(db, user, version):
    return db.execute("""
        SELECT i.id,i.skill,i.prompt,i.choices,
            i.numeric_key IS NOT NULL AS numeric,i.essay_rubric IS NOT NULL AS essay,
            (SELECT jsonb_build_object('feedback', a.result, 'response', a.essay_response)
             FROM attempts a JOIN sessions ss ON ss.id=a.session
             WHERE ss.learner=%s AND a.item=i.id AND a.essay_response IS NOT NULL
             ORDER BY a.submitted_at DESC, a.request DESC LIMIT 1) AS saved_essay,
            EXISTS(SELECT 1 FROM attempts a JOIN sessions ss ON a.session=ss.id
                   WHERE ss.learner=%s AND a.item=i.id) AS completed,
            EXISTS(SELECT 1 FROM assistance h JOIN sessions ss ON ss.id=h.session
                   WHERE ss.learner=%s AND h.item=i.id) AS assisted,
            COALESCE(st.opportunities,0) AS opportunities, st.probability AS estimate
        FROM items i LEFT JOIN skill_state st ON st.learner=%s AND st.pack=%s
            AND st.skill=(i.version::text || ':' || i.skill)
        WHERE i.version=%s
        ORDER BY completed, COALESCE(st.probability,0.25), i.skill,i.id
    """, (user, user, user, user, version["pack"], version["id"])).fetchall()


def current_diagnostic(db, learner, version, items):
    stored = db.execute("SELECT items,skipped FROM practice_diagnostics WHERE learner=%s AND edition=%s",
                        (learner, version["id"])).fetchone()
    return diagnostic_status(stored, items, version["outline"])


@learner_router.post("/v1/sessions/{key}/diagnostic")
def diagnostic(key: UUID, body: DiagnosticIn, user: Learner):
    with transaction() as db:
        db.execute("SELECT id FROM learners WHERE id=%s FOR UPDATE", (user,))
        version = session(db, key, user)
        status = current_diagnostic(db, user, version, practice_items(db, user, version))
        if body.action == "skip" and status["status"] in {"offered", "active"}:
            db.execute("""
                INSERT INTO practice_diagnostics(learner,edition,items,skipped) VALUES (%s,%s,%s,true)
                ON CONFLICT (learner,edition) DO UPDATE SET skipped=true
            """, (user, version["id"], status["item_ids"]))
            return {"status": "skipped", "item_ids": []}
        if body.action == "start" and status["status"] == "offered":
            db.execute("INSERT INTO practice_diagnostics(learner,edition,items) VALUES (%s,%s,%s)",
                       (user, version["id"], status["item_ids"]))
            status["status"] = "active"
        return status


@learner_router.get("/v1/sessions/{key}")
def load_session(key: UUID, user: Learner):
    with transaction() as db:
        version = session(db, key, user)
        turns = db.execute("""
            SELECT m.request,m.question,m.result,f.reason AS reported,
                   CASE WHEN t.input IS NOT NULL THEN t.runner END AS recheck_runner
            FROM messages m LEFT JOIN answer_feedback f USING (session,request)
            LEFT JOIN turn_claims t USING (session,request)
            WHERE m.session=%s ORDER BY m.created_at,m.request
        """, (key,)).fetchall()
        items = practice_items(db, user, version)
        diagnostic_state = current_diagnostic(db, user, version, items)
        misses = db.execute("""
            SELECT i.skill,count(*) AS missed FROM attempts a JOIN items i ON i.id=a.item
            JOIN sessions ss ON ss.id=a.session
            WHERE ss.learner=%s AND i.version=%s
              AND a.result->>'counted'='true' AND a.result->>'correct'='false'
            GROUP BY i.skill
        """, (user, version["id"])).fetchall()
        recommendation = recommend(items, version["outline"], {row["skill"]: row["missed"] for row in misses})
        coverage = db.execute("""
            SELECT unnest(p.topics) AS topic, count(*) AS passages
            FROM passages p JOIN available_sources s ON s.id=p.source
            WHERE s.version=%s AND s.scope='reading'
            GROUP BY 1
        """, (version["id"],)).fetchall()
        outputs = [turn["result"] for turn in turns] + [item["saved_essay"]["feedback"] for item in items if item["saved_essay"]]
        allowed = available_ids(db, version["id"], outputs)
        for turn in turns:
            turn["result"] = present_answer(turn["result"], allowed, turn.pop("recheck_runner"), turn["question"])
        for item in items:
            item.pop("estimate")
            saved = item["saved_essay"]
            if saved and not cited_ids(saved["feedback"]) <= allowed:
                item["saved_essay"] = None
    return {"version": version["id"], "outline": version["outline"], "messages": turns, "items": items,
            "coverage": {row["topic"]: row["passages"] for row in coverage},
            "diagnostic": diagnostic_state, "recommendation": recommendation}


def pending_turn(claim, cached):
    return claim and claim["active"] and (cached is None or cached.get("retry_token") not in (None, str(claim["runner"])))


@learner_router.get("/v1/sessions/{key}/messages/{turn}")
def get_message(key: UUID, turn: UUID, response: Response, user: Learner):
    with transaction() as db:
        version = session(db, key, user)
        cached = db.execute("SELECT question,result FROM messages WHERE session=%s AND request=%s", (key, turn)).fetchone()
        claim = db.execute("""
            SELECT runner,expires_at>now() AS active,input IS NOT NULL AS can_recheck
            FROM turn_claims WHERE session=%s AND request=%s
        """, (key, turn)).fetchone()
        if pending_turn(claim, cached["result"] if cached else None):
            response.status_code = 202
            return result("pending", "")
        if cached:
            return present_answer(cached["result"], available_ids(db, version["id"], [cached["result"]]),
                                  claim["runner"] if claim and claim["can_recheck"] else None, cached["question"])
        found(claim)
        return result("retryable", "")


def progress_snapshot(key, turn, user):
    with transaction() as db:
        return found(db.execute(f"""
            SELECT t.runner,t.stages,t.expires_at>now() AS active,
                m.request IS NOT NULL AND NOT COALESCE(
                    t.expires_at>now() AND m.result->>'retry_token'<>t.runner::text,FALSE
                ) AS finished
            FROM sessions ss JOIN versions v ON v.id=ss.version JOIN packs p ON p.id=v.pack
            LEFT JOIN turn_claims t ON t.session=ss.id AND t.request=%s
            LEFT JOIN messages m ON m.session=ss.id AND m.request=%s
            WHERE ss.id=%s AND ss.learner=%s AND {pack_access("p")}
        """, (turn, turn, key, user, user, user)).fetchone())


@learner_router.get("/v1/sessions/{key}/messages/{turn}/progress", response_class=StreamingResponse)
def turn_progress(key: UUID, turn: UUID, user: Learner, after: UUID | None = None):
    initial = progress_snapshot(key, turn, user)

    async def events():
        start = monotonic()
        snapshot = initial
        runner = None
        sent = 0
        while monotonic() - start < 185:
            if not after or snapshot["runner"] != after:
                if snapshot["runner"] != runner:
                    runner = snapshot["runner"]
                    sent = 0
                for stage in (snapshot["stages"] or [])[sent:]:
                    yield f"data: {stage}\n\n"
                    sent += 1
                if snapshot["finished"] or (runner and not snapshot["active"]):
                    break
            elapsed = monotonic() - start
            if not runner and elapsed > 5:
                break
            # Check sooner while the first real stage is within the response target.
            await asyncio.sleep(0.1 if not sent and elapsed < 1 else 0.35)
            try:
                snapshot = await asyncio.to_thread(progress_snapshot, key, turn, user)
            except HTTPException:
                break

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@learner_router.post("/v1/sessions/{key}/messages")
def message(key: UUID, body: MessageIn, response: Response, user: Learner):
    return run_message(key, body, response, user)


@learner_router.post("/v1/sessions/{key}/messages/{turn}/retry")
def retry_message(key: UUID, turn: UUID, body: RetryTurnIn, response: Response, user: Learner):
    with transaction() as db:
        session(db, key, user)
        original = found(db.execute("""
            SELECT m.question,t.input FROM messages m JOIN turn_claims t USING(session,request)
            WHERE m.session=%s AND m.request=%s AND t.input IS NOT NULL
        """, (key, turn)).fetchone())
    request = MessageIn(request=turn, text=original["question"], **original["input"])
    return run_message(key, request, response, user, retry_from=str(body.token))


def run_message(key, body, response, user, *, retry_from=None):
    practice = None
    fingerprint = digest(body.model_dump_json(exclude={"request"}).encode())
    runner = uuid4()
    with transaction() as db:
        version = session(db, key, user, lock=True)
        claim = db.execute("""
            SELECT fingerprint,runner,expires_at>now() AS active,input IS NOT NULL AS can_recheck,
                   CASE WHEN verification_until>now() THEN verification END AS verification
            FROM turn_claims WHERE session=%s AND request=%s
        """, (key, body.request)).fetchone()
        previous = db.execute("SELECT question,result,created_at FROM messages WHERE session=%s AND request=%s", (key, body.request)).fetchone()
        if (claim and claim["fingerprint"] != fingerprint) or (previous and previous["question"] != body.text):
            raise HTTPException(409, "This request ID already belongs to another question.")
        cached = previous["result"] if previous else None
        if pending_turn(claim, cached):
            response.status_code = 202
            return result("pending", "")
        eligible = claim["runner"] if claim and claim["can_recheck"] else None
        if cached:
            offered = cached.get("retry_token") or recheck_token(cached, eligible, body.text)
            if (not retry_from or retry_from != offered
                    or cached.get("retry_at") and datetime.fromisoformat(cached["retry_at"]) > datetime.now(timezone.utc)):
                return present_answer(cached, available_ids(db, version["id"], [cached]), eligible, body.text)
            if not cached.get("retry_token"):
                # Persist the retry token so other requests can observe the running recheck.
                db.execute("UPDATE messages SET result=result || %s WHERE session=%s AND request=%s",
                           (Jsonb({"retry_token": retry_from, "recheck_available": True}), key, body.request))
        if retry_from and not cached:
            raise HTTPException(404, "This question is no longer available to retry.")
        checkpoint = claim["verification"] if retry_from and claim else None
        db.execute("""
            INSERT INTO turn_claims(session,request,fingerprint,runner,expires_at,stages,input)
            VALUES (%s,%s,%s,%s,now()+interval '3 minutes',%s,%s)
            ON CONFLICT (session,request) DO UPDATE SET runner=EXCLUDED.runner,expires_at=EXCLUDED.expires_at,
                stages=EXCLUDED.stages,input=EXCLUDED.input
        """, (key, body.request, fingerprint, runner, [] if checkpoint else ["retrieve"],
              Jsonb(body.model_dump(mode="json", exclude={"request", "text"}))))
        if body.mode == "practice":
            if not body.item:
                raise HTTPException(422, "Choose an active practice item.")
            item = found(db.execute("SELECT prompt,hint FROM items WHERE version=%s AND id=%s", (version["id"], body.item)).fetchone())
            practice = item["prompt"]
        if body.mode == "review" and body.item is not None:
            item = found(db.execute("""
                SELECT i.prompt FROM items i WHERE i.version=%s AND i.id=%s
                AND EXISTS (
                    SELECT 1 FROM attempts a JOIN sessions ss ON ss.id=a.session
                    WHERE a.item=i.id AND ss.learner=%s
                )
            """, (version["id"], body.item, user)).fetchone())
            practice = item["prompt"]
        before = previous["created_at"] if previous else None
        recent = db.execute("""
            SELECT question,result FROM messages
            WHERE session=%s AND result->>'status' NOT IN ('model_unavailable','daily_limit','invalid_response')
                AND (%s::timestamptz IS NULL OR (created_at,request)<(%s::timestamptz,%s::uuid))
            ORDER BY created_at DESC,request DESC LIMIT 3
        """, (key, before, before, body.request)).fetchall()
        previous_support = (recent[0]["result"].get("safety_kind") if recent
                            and recent[0]["result"]["status"] == "safety_support" else None)
        allowed = available_ids(db, version["id"], [turn["result"] for turn in recent])
        history = [
            {"question": turn["question"], "response": turn["result"]["text"], "paragraphs": turn["result"]["paragraphs"],
             **{name: turn["result"][name] for name in ("study_question", "evidence_as_of") if name in turn["result"]}}
            for turn in recent if turn["result"]["status"] != "safety_support"
            and cited_ids(turn["result"]) <= allowed and not learner_safety.support_kind(turn["question"])
        ]
        alternatives = db.execute(f"""
            SELECT p.id,p.title,ARRAY(
                SELECT node->>'title' FROM jsonb_array_elements(v.outline) AS node LIMIT 12
            ) AS topics
            FROM packs p JOIN versions v ON v.id=p.active
            WHERE p.id<>%s AND {pack_access("p")}
            ORDER BY p.title,p.id LIMIT 8
        """, (version["pack"], user, user)).fetchall()
    topic = next((row["title"] for row in version["outline"] if row["id"] == body.topic), None)
    def publish_stage(stage):
        if stage == "retrieve" and not checkpoint:
            return
        with transaction() as db:
            db.execute("""
                UPDATE turn_claims SET stages=array_append(stages,%s)
                WHERE session=%s AND request=%s AND runner=%s AND expires_at>now()
            """, (stage, key, body.request, runner))

    prepared = None

    def remember_checkpoint(value):
        nonlocal prepared
        prepared = value

    output = answer(version, body.text.strip(), list(reversed(history)), body.mode, practice, topic, alternatives,
                    on_stage=publish_stage, checkpoint=checkpoint, on_checkpoint=remember_checkpoint,
                    previous_support=previous_support)
    if body.mode == "practice" and output["status"] in {
        "model_unavailable", "missing_evidence", "stale", "conflicting_evidence", "invalid_response", "unverified", "daily_limit",
        "clarify",
    }:
        trace = output.get("trace", {})
        trace["original_status"] = output["status"]
        output = {**result("reviewed_hint", item["hint"]), "trace": trace}
    if output.pop("retryable", False):
        output["retry_token"] = str(runner)
        now = datetime.now(timezone.utc)
        if retry_at := output.get("retry_at"):
            earliest = datetime.fromisoformat(retry_at)
        else:
            earliest = now + timedelta(seconds=5)
        output["automatic_retry_at"] = automatic_retry_time(earliest, body.request, now if retry_from else None).isoformat()
    with transaction() as db:
        if body.mode == "practice":
            db.execute("SELECT id FROM learners WHERE id=%s FOR UPDATE", (user,))
        session(db, key, user, lock=True)
        current = db.execute("SELECT runner FROM turn_claims WHERE session=%s AND request=%s", (key, body.request)).fetchone()
        if not current or current["runner"] != runner:
            response.status_code = 202
            return result("pending", "")
        output = accessible_answer(output, available_ids(db, version["id"], [output]))
        stored = db.execute("""
            INSERT INTO messages(session,request,question,result) VALUES (%s,%s,%s,%s)
            ON CONFLICT (session,request) DO UPDATE SET result=EXCLUDED.result
                WHERE messages.result->>'retry_token'=%s::text
            RETURNING result
        """, (key, body.request, body.text, Jsonb(output), retry_from)).fetchone()
        if stored and body.mode == "practice" and output["status"] in {"answered", "partial", "reviewed_hint"}:
            record_assistance(db, key, body.item)
        keep = Jsonb(prepared) if stored and prepared and output.get("retry_token") else None
        db.execute("""
            UPDATE turn_claims SET expires_at=now(),verification=%s,
              verification_until=CASE WHEN %s THEN now()+interval '15 minutes' END
            WHERE session=%s AND request=%s
        """, (keep, keep is not None, key, body.request))
        if not stored:
            cached = db.execute("SELECT result FROM messages WHERE session=%s AND request=%s", (key, body.request)).fetchone()["result"]
            return present_answer(cached, available_ids(db, version["id"], [cached]), runner, body.text)
    return output


def record_assistance(db, key, item):
    db.execute("INSERT INTO assistance VALUES (%s,%s) ON CONFLICT DO NOTHING", (key, item))


@learner_router.post("/v1/sessions/{key}/items/{item}/hint")
def practice_hint(key: UUID, item: UUID, user: Learner):
    with transaction() as db:
        db.execute("SELECT id FROM learners WHERE id=%s FOR UPDATE", (user,))
        version = session(db, key, user, lock=True)
        hint = found(db.execute("SELECT hint FROM items WHERE version=%s AND id=%s", (version["id"], item)).fetchone())
        record_assistance(db, key, item)
        return hint


@learner_router.put("/v1/sessions/{key}/messages/{turn}/feedback")
def feedback(key: UUID, turn: UUID, body: FeedbackIn, user: Learner):
    with transaction() as db:
        session(db, key, user)
        found(db.execute("SELECT request FROM messages WHERE session=%s AND request=%s", (key, turn)).fetchone())
        db.execute("""
            INSERT INTO answer_feedback(session,request,reason,detail) VALUES (%s,%s,%s,%s)
            ON CONFLICT (session,request) DO UPDATE
            SET reason=EXCLUDED.reason,detail=EXCLUDED.detail,submitted_at=now()
        """, (key, turn, body.reason, body.detail.strip()))
    return {"reported": body.reason}


@operator_router.get("/v1/packs/{pack}/feedback")
def pack_feedback(pack: UUID, user: Editor):
    with transaction() as db:
        found(db.execute("SELECT id FROM packs WHERE id=%s AND owner=%s", (pack, user)).fetchone())
        return db.execute("""
            SELECT v.edition, f.reason, f.detail, f.submitted_at, m.result->>'status' AS status,
                   m.result->'trace' AS trace, m.result->'citations' AS citations
            FROM answer_feedback f JOIN messages m USING (session,request)
            JOIN sessions ss ON ss.id=m.session JOIN versions v ON v.id=ss.version
            WHERE v.pack=%s ORDER BY f.submitted_at DESC LIMIT 100
        """, (pack,)).fetchall()


@learner_router.post("/v1/sessions/{key}/attempts")
def attempt(key: UUID, body: AttemptIn, user: Learner):
    with transaction() as db:
        db.execute("SELECT id FROM learners WHERE id=%s FOR UPDATE", (user,))
        version = session(db, key, user, lock=True)
        previous = db.execute("SELECT item,choice,numeric_response,result FROM attempts WHERE session=%s AND request=%s", (key, body.request)).fetchone()
        if previous:
            if (previous["item"], previous["choice"], previous["numeric_response"]) != (body.item, body.choice, body.value):
                raise HTTPException(409, "This request ID already belongs to another submission.")
            return previous["result"]
        item = found(db.execute("SELECT * FROM items WHERE version=%s AND id=%s", (version["id"], body.item)).fetchone())
        numeric = item["numeric_key"]
        if numeric and body.value is not None:
            try:
                correct = abs(numeric_value(body.value) - numeric_value(numeric["value"])) <= numeric_value(numeric["absolute_tolerance"])
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        elif not numeric and body.choice is not None and body.choice < len(item["choices"]):
            correct = body.choice == item["answer"]
        else:
            raise HTTPException(422, "Submit an answer in the format shown for this item.")
        prior = db.execute("""
            SELECT (EXISTS(SELECT 1 FROM attempts a JOIN sessions s ON s.id=a.session WHERE s.learner=%s AND a.item=%s)
                 OR EXISTS(SELECT 1 FROM assistance a JOIN sessions s ON s.id=a.session WHERE s.learner=%s AND a.item=%s)) AS seen
        """, (user, body.item, user, body.item)).fetchone()["seen"]
        if not prior:
            skill = f"{version['id']}:{item['skill']}"
            state = db.execute("""
                SELECT probability FROM skill_state WHERE learner=%s AND pack=%s AND skill=%s
            """, (user, version["pack"], skill)).fetchone()
            probability = mastery_step(state["probability"] if state else BKT_INITIAL, correct)
            db.execute("""
                INSERT INTO skill_state VALUES (%s,%s,%s,1,%s)
                ON CONFLICT (learner,pack,skill) DO UPDATE SET
                opportunities=skill_state.opportunities+1,probability=EXCLUDED.probability
            """, (user, version["pack"], skill, probability))
        output = {"correct": correct, "explanation": item["explanation"], "counted": not prior,
                  "scorer": "numeric-rational-v1" if numeric else "choice-index-v1"}
        if not prior:
            output["mastery_model"] = BKT_VERSION
        db.execute("""
            INSERT INTO attempts(session,request,item,choice,result,numeric_response,submitted_at)
            VALUES (%s,%s,%s,%s,%s,%s,clock_timestamp())
        """, (key, body.request, body.item, body.choice, Jsonb(output), body.value))
        return output


@learner_router.post("/v1/sessions/{key}/essay-attempts")
def essay_attempt(key: UUID, body: EssayIn, user: Learner):
    if not body.text.strip():
        raise HTTPException(422, "Write an answer before submitting.")
    with transaction() as db:
        version = session(db, key, user, lock=True)
        previous = db.execute("SELECT item,essay_response,result FROM attempts WHERE session=%s AND request=%s",
                              (key, body.request)).fetchone()
        if previous:
            if (previous["item"], previous["essay_response"]) != (body.item, body.text):
                raise HTTPException(409, "This request ID already belongs to another submission.")
            if cited_ids(previous["result"]) - available_ids(db, version["id"], [previous["result"]]):
                raise HTTPException(409, "A reading linked to this rubric is unavailable.")
            return previous["result"]
        if kind := learner_safety.support_kind(body.text):
            return {"status": "safety_support", "safety_kind": kind,
                    "text": learner_safety.support_message(kind, body.text)}
        item = found(db.execute("""
            SELECT * FROM items WHERE version=%s AND id=%s AND essay_rubric IS NOT NULL
        """, (version["id"], body.item)).fetchone())
        try:
            review, excerpts = rubric_review(db, version["id"], item)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        db.execute("""
            INSERT INTO attempts(session,request,item,result,essay_response)
            VALUES (%s,%s,%s,%s,%s)
        """, (key, body.request, body.item, Jsonb(review), body.text))
    feedback = give_feedback(item["prompt"], body.text, review, excerpts)
    with transaction() as db:
        session(db, key, user, lock=True)
        if cited_ids(feedback) - available_ids(db, version["id"], [feedback]):
            raise HTTPException(409, "A reading linked to this rubric is unavailable.")
        if feedback is not review:
            db.execute("UPDATE attempts SET result=%s WHERE session=%s AND request=%s",
                       (Jsonb(feedback), key, body.request))
    return feedback


@learner_router.get("/v1/me/progress")
def progress(user: Learner):
    with transaction() as db:
        rows = db.execute(f"""
            SELECT s.pack,p.title,s.skill,s.opportunities,s.probability,v.outline,v.edition,
                ARRAY(SELECT (a.result->>'correct')::boolean
                      FROM attempts a JOIN sessions ss ON ss.id=a.session JOIN items i ON i.id=a.item
                      WHERE ss.learner=s.learner AND i.version=v.id AND i.skill=split_part(s.skill,':',2)
                        AND a.result->>'counted'='true'
                      ORDER BY a.submitted_at DESC NULLS LAST,a.request DESC LIMIT 3) AS recent,
                (SELECT count(*) FROM items i
                 WHERE i.version=v.id AND i.skill=split_part(s.skill,':',2) AND i.essay_rubric IS NULL
                   AND NOT EXISTS (
                       SELECT 1 FROM sessions ss WHERE ss.learner=s.learner AND ss.version=v.id AND (
                           EXISTS (SELECT 1 FROM attempts a WHERE a.session=ss.id AND a.item=i.id)
                           OR EXISTS (SELECT 1 FROM assistance h WHERE h.session=ss.id AND h.item=i.id)
                       )
                   )) AS remaining_opportunities
            FROM skill_state s JOIN packs p ON p.id=s.pack
            JOIN versions v ON v.pack=p.id AND split_part(s.skill,':',1)=v.id::text
            WHERE s.learner=%s AND {pack_access("p")} ORDER BY p.title, s.skill
        """, (user, user, user)).fetchall()
    return [
        {**{key: value for key, value in row.items() if key not in ("outline", "remaining_opportunities")},
         "topic": next((topic["title"] for topic in row["outline"] if topic["id"] == row["skill"].split(":", 1)[1]), "Archived topic"),
         "probability": row["probability"] if row["opportunities"] >= MIN_MASTERY_OPPORTUNITIES else None,
         "estimate_possible": row["opportunities"] + row["remaining_opportunities"] >= MIN_MASTERY_OPPORTUNITIES}
        for row in rows
    ]


@learner_router.delete("/v1/me/study-history", status_code=204)
def erase_study_history(user: Learner):
    with transaction() as db:
        db.execute("SELECT id FROM learners WHERE id=%s FOR UPDATE", (user,))
        db.execute("SELECT id FROM sessions WHERE learner=%s FOR UPDATE", (user,))
        for table in ("attempts", "assistance", "messages"):
            db.execute(f"DELETE FROM {table} WHERE session IN (SELECT id FROM sessions WHERE learner=%s)", (user,))
        db.execute("DELETE FROM sessions WHERE learner=%s", (user,))
        db.execute("DELETE FROM skill_state WHERE learner=%s", (user,))
        db.execute("DELETE FROM practice_diagnostics WHERE learner=%s", (user,))


def passage(db, citation: UUID, user: Learner):
    return found(db.execute(f"""
        SELECT p.body,p.locator,s.title,s.sha,s.filename,s.effective,s.expires,s.url
        FROM passages p JOIN available_sources s ON s.id=p.source JOIN versions v ON v.id=s.version
        JOIN packs k ON k.id=v.pack WHERE p.id=%s AND (
            k.owner=%s OR ({pack_access("k")} AND EXISTS(
                SELECT 1 FROM sessions ss WHERE ss.version=v.id AND ss.learner=%s
            ))
        )
    """, (citation, user, user, user, user)).fetchone())


@learner_router.get("/v1/citations/{citation}", response_model=SourcePreview)
def get_citation(citation: UUID, user: Learner):
    with transaction() as db:
        row = passage(db, citation, user)
    return {key: value for key, value in row.items() if key != "sha"}


@learner_router.get("/v1/citations/{citation}/original")
def original(citation: UUID, user: Learner):
    with transaction() as db:
        row = passage(db, citation, user)
    return original_file(row)


def original_file(row):
    path = ROOT / row["sha"]
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
    cleanup = None
    if not path.is_file():
        body = original_bytes(row["sha"])
        with NamedTemporaryFile(delete=False) as temporary:
            temporary.write(body)
        path = Path(temporary.name)
        cleanup = BackgroundTask(path.unlink, missing_ok=True)
    return FileResponse(path, filename=row["filename"], media_type="application/octet-stream",
                        headers=headers, background=cleanup)


@lru_cache(maxsize=4)
def original_bytes(sha):
    path = ROOT / sha
    if path.is_file():
        return path.read_bytes()
    with transaction() as db:
        saved = db.execute("SELECT body FROM original_blobs WHERE sha=%s", (sha,), binary=True).fetchone()
    if saved is None:
        raise HTTPException(404, "The original source is unavailable.")
    return bytes(saved["body"])


@learner_router.get("/v1/citations/{citation}/page")
def pdf_page(citation: UUID, user: Learner):
    with transaction() as db:
        row = passage(db, citation, user)
    location = re.fullmatch(r"Page ([1-9]\d{0,4})", row["locator"])
    if not location or Path(row["filename"]).suffix.casefold() != ".pdf":
        raise HTTPException(404, "This source has no PDF page preview.")
    preview = render_pdf_page(row["sha"], int(location[1]))
    return Response(preview, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@lru_cache(maxsize=16)
def render_pdf_page(sha, number):
    import pymupdf

    with pymupdf.open(stream=original_bytes(sha), filetype="pdf") as pdf:
        if number > len(pdf):
            raise HTTPException(404, "The original PDF page is unavailable.")
        page = pdf[number - 1]
        scale = min(2.0, 1400 / max(page.rect.width, page.rect.height))
        return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("png")


def create_app():
    application = FastAPI(title="Universal Tutor", lifespan=lifespan)
    application.state.editor_enabled = os.getenv("TUTOR_ENABLE_EDITOR") == "1"
    application.include_router(learner_router)
    if application.state.editor_enabled:
        application.include_router(operator_router)

    web_build = Path(__file__).resolve().parents[1] / "dist"
    index = web_build / "index.html"
    if index.is_file():
        @application.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
        def study_desk():
            # Revalidate the HTML so a browser picks up the current build's hashed assets after deployment.
            return FileResponse(index, headers={"Cache-Control": "private, no-cache"})

        application.mount("/assets", StaticFiles(directory=web_build / "assets"), name="study-desk-assets")
    return application


app = create_app()
