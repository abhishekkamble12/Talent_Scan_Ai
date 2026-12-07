CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

CREATE TABLE IF NOT EXISTS users (
    id               uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    supabase_auth_id text UNIQUE NOT NULL,
    email            text NOT NULL,
    full_name        text,
    role_mode        text DEFAULT 'recruiter' CHECK (role_mode IN ('recruiter','candidate')),
    plan_tier        text DEFAULT 'free',
    created_at       timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS organizations (
    id         uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    name       text NOT NULL,
    owner_id   uuid REFERENCES users(id),
    plan_tier  text DEFAULT 'free',
    created_at timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS org_members (
    org_id  uuid REFERENCES organizations(id) ON DELETE CASCADE,
    user_id uuid REFERENCES users(id) ON DELETE CASCADE,
    role    text DEFAULT 'member',
    PRIMARY KEY (org_id, user_id)
);

CREATE TABLE IF NOT EXISTS jobs (
    id             uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    owner_id       uuid REFERENCES users(id),
    org_id         uuid REFERENCES organizations(id) ON DELETE CASCADE,
    workspace_type text DEFAULT 'recruiter' CHECK (workspace_type IN ('recruiter','candidate')),
    title          text NOT NULL,
    description    text NOT NULL,
    embedding      vector(768),
    created_at     timestamptz DEFAULT now(),
    updated_at     timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS job_criteria (
    id         uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    job_id     uuid REFERENCES jobs(id) ON DELETE CASCADE,
    text       text NOT NULL,
    category   text NOT NULL CHECK (category IN ('must_have','nice_to_have')),
    weight     float DEFAULT 0.75,
    sort_order int   DEFAULT 0
);

CREATE TABLE IF NOT EXISTS resumes (
    id                  uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    owner_id            uuid REFERENCES users(id),
    org_id              uuid REFERENCES organizations(id) ON DELETE CASCADE,
    job_id              uuid REFERENCES jobs(id) ON DELETE CASCADE,
    filename            text NOT NULL,
    file_url            text,
    parsed_text         text,
    github_url          text,
    github_data         jsonb,
    is_master_profile   bool DEFAULT false,
    name                text DEFAULT '',
    email               text DEFAULT '',
    phone               text DEFAULT '',
    skills              text DEFAULT '',
    education           text DEFAULT '',
    years_exp           float DEFAULT 0,
    status              text DEFAULT 'new' CHECK (status IN ('new','shortlisted','maybe','rejected')),
    notes               text DEFAULT '',
    fit_score           int DEFAULT 0,
    summary             text DEFAULT '',
    gaps                text DEFAULT '',
    must_haves_met      int DEFAULT 0,
    must_haves_total    int DEFAULT 0,
    nice_to_haves_met   int DEFAULT 0,
    nice_to_haves_total int DEFAULT 0,
    interview_questions jsonb DEFAULT '[]',
    risk_flags          jsonb DEFAULT '[]',
    source              text DEFAULT 'direct_upload',
    share_token         text UNIQUE,
    share_enabled       bool DEFAULT false,
    created_at          timestamptz DEFAULT now(),
    updated_at          timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS resume_chunks (
    id          uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    resume_id   uuid REFERENCES resumes(id) ON DELETE CASCADE,
    page_number int NOT NULL,
    chunk_text  text NOT NULL,
    embedding   vector(768)
);

CREATE TABLE IF NOT EXISTS evaluations (
    id                     uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    resume_id              uuid REFERENCES resumes(id) ON DELETE CASCADE,
    job_id                 uuid REFERENCES jobs(id) ON DELETE CASCADE,
    org_id                 uuid REFERENCES organizations(id) ON DELETE CASCADE,
    fit_score              int DEFAULT 0,
    summary                text DEFAULT '',
    gaps                   text DEFAULT '',
    evidence_json          jsonb DEFAULT '[]',
    risk_flags_json        jsonb DEFAULT '[]',
    interview_questions    jsonb DEFAULT '[]',
    rewritten_bullets_json jsonb DEFAULT '[]',
    recruiter_notes        text DEFAULT '',
    share_token            text UNIQUE,
    share_enabled          bool DEFAULT false,
    status                 text DEFAULT 'new',
    created_at             timestamptz DEFAULT now(),
    updated_at             timestamptz DEFAULT now(),
    CONSTRAINT uq_evaluations_resume_job UNIQUE (resume_id, job_id)
);

CREATE TABLE IF NOT EXISTS stage_history (
    id         uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    resume_id  uuid REFERENCES resumes(id) ON DELETE CASCADE,
    job_id     uuid REFERENCES jobs(id) ON DELETE CASCADE,
    org_id     uuid REFERENCES organizations(id) ON DELETE CASCADE,
    from_stage text,
    to_stage   text NOT NULL,
    changed_at timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS hiring_packets (
    id            uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    job_id        uuid REFERENCES jobs(id) ON DELETE CASCADE,
    org_id        uuid REFERENCES organizations(id) ON DELETE CASCADE,
    candidate_ids jsonb NOT NULL,
    packet_json   jsonb,
    share_token   text UNIQUE,
    created_at    timestamptz DEFAULT now(),
    expires_at    timestamptz
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_resumes_job          ON resumes(job_id);
CREATE INDEX IF NOT EXISTS idx_resumes_org          ON resumes(org_id);
CREATE INDEX IF NOT EXISTS idx_resumes_score        ON resumes(job_id, fit_score DESC);
CREATE INDEX IF NOT EXISTS idx_resumes_share        ON resumes(share_token);
CREATE INDEX IF NOT EXISTS idx_job_criteria_job     ON job_criteria(job_id);
CREATE INDEX IF NOT EXISTS idx_evaluations_resume   ON evaluations(resume_id);
CREATE INDEX IF NOT EXISTS idx_evaluations_job      ON evaluations(job_id);
CREATE INDEX IF NOT EXISTS idx_evaluations_share    ON evaluations(share_token);
CREATE INDEX IF NOT EXISTS idx_stage_history_job    ON stage_history(job_id);
CREATE INDEX IF NOT EXISTS idx_resume_chunks_resume ON resume_chunks(resume_id);

-- pgvector HNSW index (safe to create on empty tables)
CREATE INDEX IF NOT EXISTS idx_resume_chunks_emb    ON resume_chunks
    USING hnsw (embedding vector_cosine_ops);
