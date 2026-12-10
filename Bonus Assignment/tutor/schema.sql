CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA IF NOT EXISTS universal;
SET search_path TO universal, public, extensions;

CREATE TABLE IF NOT EXISTS original_blobs (
    sha text PRIMARY KEY,
    body bytea NOT NULL
);

CREATE TABLE IF NOT EXISTS learners (
    id uuid PRIMARY KEY,
    token_hash text UNIQUE NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE learners ADD COLUMN IF NOT EXISTS kt_consent_at timestamptz;
CREATE TABLE IF NOT EXISTS learner_devices (
    id uuid PRIMARY KEY,
    learner uuid NOT NULL REFERENCES learners ON DELETE CASCADE,
    token_hash text UNIQUE NOT NULL,
    label text NOT NULL,
    linked_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS learner_devices_learner ON learner_devices(learner);
CREATE TABLE IF NOT EXISTS learner_device_links (
    learner uuid PRIMARY KEY REFERENCES learners ON DELETE CASCADE,
    code_hash text UNIQUE NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS gemini_daily_usage (
    day date PRIMARY KEY,
    calls integer NOT NULL DEFAULT 0,
    input_tokens bigint NOT NULL DEFAULT 0,
    output_tokens bigint NOT NULL DEFAULT 0,
    thinking_tokens bigint NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS gemini_cooldowns (
    quota_key text PRIMARY KEY,
    retry_at timestamptz NOT NULL
);
ALTER TABLE gemini_cooldowns ADD COLUMN IF NOT EXISTS request_times timestamptz[] NOT NULL DEFAULT '{}';
CREATE TABLE IF NOT EXISTS workspaces (
    owner uuid PRIMARY KEY REFERENCES learners,
    title text NOT NULL
);
CREATE TABLE IF NOT EXISTS workspace_memberships (
    workspace uuid REFERENCES workspaces(owner) ON DELETE CASCADE,
    learner uuid REFERENCES learners,
    label text NOT NULL,
    joined_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace, learner)
);
CREATE INDEX IF NOT EXISTS workspace_memberships_learner ON workspace_memberships(learner);
CREATE TABLE IF NOT EXISTS workspace_invites (
    id uuid PRIMARY KEY,
    workspace uuid NOT NULL REFERENCES workspaces(owner) ON DELETE CASCADE,
    code_hash text NOT NULL UNIQUE,
    expires_at timestamptz NOT NULL,
    used_by uuid REFERENCES learners
);
CREATE TABLE IF NOT EXISTS packs (
    id uuid PRIMARY KEY,
    owner uuid NOT NULL REFERENCES learners,
    title text NOT NULL,
    active uuid,
    public boolean NOT NULL DEFAULT false
);
CREATE TABLE IF NOT EXISTS versions (
    id uuid PRIMARY KEY,
    pack uuid NOT NULL REFERENCES packs,
    edition text NOT NULL,
    language text NOT NULL,
    outline jsonb NOT NULL,
    index_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sources (
    id uuid PRIMARY KEY,
    version uuid NOT NULL REFERENCES versions,
    title text NOT NULL,
    filename text NOT NULL,
    sha text NOT NULL,
    scope text NOT NULL CHECK (scope IN ('outline', 'reading')),
    effective date,
    expires date,
    UNIQUE (version, sha, scope)
);
CREATE TABLE IF NOT EXISTS passages (
    id uuid PRIMARY KEY,
    source uuid NOT NULL REFERENCES sources,
    ordinal integer NOT NULL,
    locator text NOT NULL,
    body text NOT NULL,
    topics text[] NOT NULL,
    terms tsvector GENERATED ALWAYS AS (to_tsvector('simple', body)) STORED,
    embedding vector NOT NULL,
    UNIQUE (source, ordinal)
);
ALTER TABLE sources ADD COLUMN IF NOT EXISTS url text;
ALTER TABLE passages ADD COLUMN IF NOT EXISTS reviewed_topics text[];
ALTER TABLE sources ADD COLUMN IF NOT EXISTS missing_pages integer[] NOT NULL DEFAULT '{}';
ALTER TABLE versions ADD COLUMN IF NOT EXISTS parser_key text NOT NULL DEFAULT 'course-text-v1';
CREATE TABLE IF NOT EXISTS source_withdrawals (
    pack uuid REFERENCES packs,
    sha text,
    withdrawn_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(pack, sha)
);
CREATE OR REPLACE VIEW available_sources AS
SELECT s.* FROM sources s JOIN versions v ON v.id=s.version
WHERE NOT EXISTS (SELECT 1 FROM source_withdrawals w WHERE w.pack=v.pack AND w.sha=s.sha);
CREATE INDEX IF NOT EXISTS passage_terms ON passages USING gin(terms);
CREATE TABLE IF NOT EXISTS passage_embeddings (
    passage uuid NOT NULL REFERENCES passages ON DELETE CASCADE,
    index_key text NOT NULL,
    embedding vector NOT NULL,
    PRIMARY KEY (passage, index_key)
);
CREATE TABLE IF NOT EXISTS edition_indexes (
    edition uuid NOT NULL REFERENCES versions ON DELETE CASCADE,
    index_key text NOT NULL,
    published_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (edition, index_key)
);
CREATE TABLE IF NOT EXISTS imports (
    id uuid PRIMARY KEY,
    version uuid NOT NULL REFERENCES versions,
    files jsonb NOT NULL,
    status text NOT NULL DEFAULT 'queued',
    notes jsonb NOT NULL DEFAULT '[]',
    attempts integer NOT NULL DEFAULT 0,
    lease timestamptz,
    UNIQUE (version)
);
ALTER TABLE imports ADD COLUMN IF NOT EXISTS retry_at timestamptz;
ALTER TABLE imports ADD COLUMN IF NOT EXISTS review_revision integer NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS sessions (
    id uuid PRIMARY KEY,
    learner uuid NOT NULL REFERENCES learners,
    version uuid NOT NULL REFERENCES versions,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS learner_edition_sessions ON sessions(learner,version,created_at DESC,id DESC);
CREATE TABLE IF NOT EXISTS practice_diagnostics (
    learner uuid REFERENCES learners,
    edition uuid REFERENCES versions,
    items uuid[] NOT NULL,
    skipped boolean NOT NULL DEFAULT false,
    PRIMARY KEY (learner, edition)
);
CREATE TABLE IF NOT EXISTS messages (
    session uuid NOT NULL REFERENCES sessions,
    request uuid NOT NULL,
    question text NOT NULL,
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (session, request)
);
CREATE TABLE IF NOT EXISTS turn_claims (
    session uuid REFERENCES sessions ON DELETE CASCADE,
    request uuid,
    fingerprint text NOT NULL,
    runner uuid NOT NULL,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (session, request)
);
ALTER TABLE turn_claims ADD COLUMN IF NOT EXISTS stages text[] NOT NULL DEFAULT '{}';
ALTER TABLE turn_claims ADD COLUMN IF NOT EXISTS input jsonb;
ALTER TABLE turn_claims ADD COLUMN IF NOT EXISTS verification jsonb;
ALTER TABLE turn_claims ADD COLUMN IF NOT EXISTS verification_until timestamptz;
CREATE INDEX IF NOT EXISTS turn_claims_verification_until ON turn_claims(verification_until) WHERE verification_until IS NOT NULL;
CREATE TABLE IF NOT EXISTS items (
    id uuid PRIMARY KEY,
    version uuid NOT NULL REFERENCES versions,
    skill text NOT NULL,
    prompt text NOT NULL,
    choices jsonb NOT NULL,
    answer integer NOT NULL,
    hint text NOT NULL,
    explanation text NOT NULL
);
CREATE INDEX IF NOT EXISTS items_version_skill ON items(version,skill);
CREATE TABLE IF NOT EXISTS answer_feedback (
    session uuid NOT NULL,
    request uuid NOT NULL,
    reason text NOT NULL,
    detail text NOT NULL DEFAULT '',
    submitted_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (session, request),
    FOREIGN KEY (session, request) REFERENCES messages ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS skill_state (
    learner uuid NOT NULL REFERENCES learners,
    pack uuid NOT NULL REFERENCES packs,
    skill text NOT NULL,
    opportunities integer NOT NULL,
    probability real NOT NULL,
    PRIMARY KEY (learner, pack, skill)
);
ALTER TABLE items ADD COLUMN IF NOT EXISTS numeric_key jsonb;
ALTER TABLE items ADD COLUMN IF NOT EXISTS essay_rubric jsonb;
CREATE TABLE IF NOT EXISTS attempts (
    session uuid NOT NULL REFERENCES sessions,
    request uuid NOT NULL,
    item uuid NOT NULL REFERENCES items,
    choice integer NOT NULL,
    result jsonb NOT NULL,
    PRIMARY KEY (session, request)
);
ALTER TABLE attempts ADD COLUMN IF NOT EXISTS numeric_response text;
ALTER TABLE attempts ADD COLUMN IF NOT EXISTS essay_response text;
ALTER TABLE attempts ADD COLUMN IF NOT EXISTS submitted_at timestamptz DEFAULT now();
ALTER TABLE attempts ALTER COLUMN choice DROP NOT NULL;
CREATE INDEX IF NOT EXISTS attempts_item ON attempts(item);
CREATE TABLE IF NOT EXISTS assistance (
    session uuid NOT NULL REFERENCES sessions,
    item uuid NOT NULL REFERENCES items,
    PRIMARY KEY (session, item)
);
