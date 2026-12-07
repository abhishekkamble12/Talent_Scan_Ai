I'll read the existing audit plan carefully and then compile the best possible implementation plan — grounded in the actual codebase — into `impl_plan.md`.Now I have a complete picture of every file. Let me compose the full implementation plan document.Let me read both files in parallel.Now let me read those exact sections of `app.py`:Now let me also grab the `PredictRequest` model and rate-limit middleware for full context:I have everything needed. Here is the complete answer:

<result>
  <answer>
## 1. `/api/predict` Route Handlers in `backend/app.py`

There are exactly **two** `/api/predict` routes, both using `POST`. There are no GET variants.

---

### Route 1 — `POST /api/predict` (non-streaming)

**Lines 995–1027**

```python
@app.post("/api/predict")
def predict(payload: PredictRequest):
```

- **Accepts:** `PredictRequest` body (JSON)
- **Returns:** `{"answer": <string>}` or a `JSONResponse` with an error
- **Logic flow:**
  1. Strips `payload.question`; returns 400 if empty.
  2. Resolves `job_description` in priority order: `payload.job_description` → lookup by `payload.job_id` via `db.get_job()` → fall back to reading `jd_path / "job_description.txt"` from disk.
  3. Calls `query_rag(job_description, question, database_path=str(DATABASE_PATH), candidate_filter=payload.candidate_filter)` and returns its result as `{"answer": response}`.
- **Service called:** `query_rag()`

---

### Route 2 — `POST /api/predict/stream` (SSE streaming)

**Lines 1029–1066**

```python
@app.post("/api/predict/stream")
def predict_stream(payload: PredictRequest):
```

- **Accepts:** `PredictRequest` body (JSON)
- **Returns:** `StreamingResponse` with `media_type="text/event-stream"` and headers `Cache-Control: no-cache`, `Connection: keep-alive`, `X-Accel-Buffering: no`; or a `JSONResponse` on error.
- **Logic flow:** Identical `job_description` resolution as the non-streaming route, then calls `stream_rag(job_description, question, database_path=str(DATABASE_PATH), candidate_filter=payload.candidate_filter)` as the generator for the `StreamingResponse`.
- **Service called:** `stream_rag()`

---

### `PredictRequest` model (lines 152–156)

```python
class PredictRequest(BaseModel):
    question: str = ""
    job_description: Optional[str] = ""
    candidate_filter: Optional[str] = None
    job_id: Optional[str] = None
```

All four fields. `question` and `job_description` default to empty strings; `candidate_filter` and `job_id` default to `None`.

---

### Rate limiting (lines 80–93)

Both `/api/predict` routes (matched by `request.url.path.startswith("/api/predict")`) are covered by `RateLimitMiddleware`. It tracks requests per client IP in a 60-second sliding window and returns HTTP 429 if the count hits `RATE_LIMIT_PER_MINUTE`.

---

## 2. `frontend/src/api/` — files and `client.js` exports

The `frontend/src/api/` directory contains exactly **one file**: `client.js`.

**Full contents of `client.js`:**

```js
import axios from "axios";

export const BACKEND_URL = import.meta.env.VITE_API_URL || "http://127.0.0.1:5000";

const apiClient = axios.create({
  baseURL: BACKEND_URL,
  timeout: 15000,
});

export default apiClient;
```

- **`BACKEND_URL`** — a named export. Its value is `import.meta.env.VITE_API_URL` if that env variable is set at build time, otherwise it falls back to the hardcoded string `"http://127.0.0.1:5000"`.
- **`apiClient`** — the default export. An Axios instance configured with `baseURL: BACKEND_URL` and a 15-second timeout. This is the shared HTTP client used throughout the frontend.
  </answer>

  <search_summary>
    <found>Both /api/predict POST routes (non-streaming and streaming) in backend/app.py at lines 995–1027 and 1029–1066; PredictRequest model at lines 152–156; RateLimitMiddleware covering /api/predict at lines 80–93; full contents of frontend/src/api/client.js</found>
    <not_found>No GET /api/predict routes exist. No other files in frontend/src/api/ beyond client.js.</not_found>
  </search_summary>

  <relevant_files>
    <file>backend/app.py</file>
    <file>frontend/src/api/client.js</file>
  </relevant_files>

  <relevant_ranges>
    <file path="backend/app.py">
      <range start="80" end="93"/>
      <range start="152" end="156"/>
      <range start="995" end="1067"/>
    </file>
    <file path="frontend/src/api/client.js">
      <range start="1" end="11"/>
    </file>
  </relevant_ranges>

  <relevant_file_ranking>
    <ranked_file rank="1">
      <path>backend/app.py</path>
      <reason>Contains both /api/predict route handlers, the PredictRequest model, and the rate-limit middleware that governs both routes</reason>
    </ranked_file>
    <ranked_file rank="2">
      <path>frontend/src/api/client.js</path>
      <reason>The only file in frontend/src/api/; exports BACKEND_URL and the default axios apiClient instance</reason>
    </ranked_file>
  </relevant_file_ranking>
</result>I now have everything I need. Let me write the complete implementation plan.

Here is the full implementation plan for `impl_plan.md`. Because it is a planning document (not a file modification), I'll present it in full detail for your review first.

---

**Implementation Plan — `impl_plan.md`**

```markdown
# TalentScan AI — Dual-Mode SaaS Implementation Plan

> **Scope**: Phases 1–4 + Phase 5 Deployment only (Freemium billing excluded per spec).  
> **Ground truth**: Every file path, function name, and schema field below is derived
> from an actual audit of this repository. Nothing is generic boilerplate.

---

## Repository Snapshot (What Exists Today)

| Layer | Current State |
|---|---|
| **Backend entrypoint** | `backend/app.py` — single-file FastAPI, 20+ routes, synchronous workers |
| **Database** | `backend/database.py` → `TalentScanDB` class → SQLite WAL at `talentscan.db` |
| **Vector store** | `backend/rag_pipeline.py` → ChromaDB in `chroma/` directory via `langchain-chroma` |
| **Scoring** | `backend/scoring_service.py` → `score_candidate_against_job()` — synchronous, blocks HTTP worker |
| **Embeddings** | `GoogleGenerativeAIEmbeddings(model="models/gemini-embedding-001")` → 768-dim |
| **Auth** | `verify_token_optional()` — static shared secret `APP_ACCESS_TOKEN`, entirely optional |
| **PDF storage** | Local disk at `uploads/pdfs/`, served via `StaticFiles` mount — no access control |
| **Frontend** | `frontend/src/App.jsx` — tab-based SPA, no router library, no TypeScript |
| **API client** | `frontend/src/api/client.js` — `BACKEND_URL = VITE_API_URL \|\| "http://127.0.0.1:5000"` |
| **Tests** | `tests/test_backend.py`, `tests/test_redesign_api.py` — FastAPI TestClient |
| **Docker** | `docker-compose.yml` — only `backend` + `frontend`, no Redis, no worker |

---

## Critical Production Blockers (Must Fix in Phase 1)

1. **No multi-tenancy**: zero `user_id`/`org_id` on `jobs`, `candidates`, `scores` tables. Any user reads any other user's data.
2. **No real auth**: `verify_token_optional()` returns `True` with no token when `APP_ACCESS_TOKEN` env var is absent.
3. **Local-only storage**: `chroma/`, `uploads/pdfs/`, `talentscan.db` are local directories. Redeployment wipes all data.
4. **Synchronous screening**: `POST /api/jobs/{id}/screen` runs `screen_all_candidates_generator()` on the HTTP request thread — 25 resumes × ~5s each = 125s of blocked worker.
5. **Wrong Gemini model names**: `scoring_service.py` and `job_service.py` list `"gemini-3.8-flash"` / `"gemini-3.5-flash-lite"` — invalid API identifiers. All LLM calls silently fall through to heuristic scoring.
6. **CORS wildcard**: `ALLOWED_ORIGINS = ["*"]` when env var is unset — open in production.
7. **PDF injection gap**: uploaded PDFs go straight to LLM prompts; no stripping of hidden Unicode / white-text injections.

---

## Target Architecture

```
┌──────────────────────────────────────────────────────────────────┐
│          React 18 + Vite (TypeScript) — Vercel / S3+CF           │
│  Recruiter Mode │ Candidate/Student Mode │ Interview Room (Phase 4)│
└──────────────────────────┬───────────────────────────────────────┘
                           │ HTTPS  JWT Bearer
                           ▼
┌──────────────────────────────────────────────────────────────────┐
│          FastAPI (Python 3.12) — ECS Fargate / Railway           │
│  Auth MW (Supabase JWT)  │  Quota MW  │  Org-scoped DB queries   │
└───────────┬──────────────┼────────────┴──────────────────────────┘
            │              │
     ┌──────▼──────┐  ┌────▼────────────────────┐
     │  Supabase   │  │  Celery Workers          │
     │ PostgreSQL  │  │  (Upstash Redis broker)  │
     │  pgvector   │  │  • screening_tasks       │
     │  Auth       │  │  • ingest_tasks          │
     │  Storage    │  │  • matching_tasks        │
     └─────────────┘  │  • livekit_agent         │
                      └──────────────────────────┘
```

---

## Database Migration Reference

### New tables (not in current codebase)

```sql
-- Enable pgvector
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Identity
CREATE TABLE users (
    id              uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    supabase_auth_id text UNIQUE NOT NULL,
    email           text NOT NULL,
    full_name       text,
    role_mode       text DEFAULT 'recruiter' CHECK (role_mode IN ('recruiter','candidate')),
    plan_tier       text DEFAULT 'free',
    created_at      timestamptz DEFAULT now()
);

CREATE TABLE organizations (
    id        uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    name      text NOT NULL,
    owner_id  uuid REFERENCES users(id),
    plan_tier text DEFAULT 'free',
    created_at timestamptz DEFAULT now()
);

CREATE TABLE org_members (
    org_id  uuid REFERENCES organizations(id) ON DELETE CASCADE,
    user_id uuid REFERENCES users(id) ON DELETE CASCADE,
    role    text DEFAULT 'member',
    PRIMARY KEY (org_id, user_id)
);
```

### Current → Target table renames + additions

| Current (SQLite) | Target (PostgreSQL) | Key column additions |
|---|---|---|
| `jobs` | `jobs` | `+ owner_id uuid, + org_id uuid, + workspace_type text, + embedding vector(768)` |
| `requirements` | `job_criteria` | `+ weight float` (0.75 must-have / 0.25 nice-to-have) |
| `candidates` | `resumes` | `+ owner_id uuid, + org_id uuid, + file_url text, + github_url text, + is_master_profile bool, + parsed_text text` |
| *(ChromaDB only)* | `resume_chunks` | **New**: `id uuid, resume_id uuid, page_number int, chunk_text text, embedding vector(768)` |
| `scores` | `evaluations` | `+ rewritten_bullets_json jsonb, + share_token text` |
| `stage_history` | `stage_history` | `+ org_id uuid` |
| *(none)* | `job_feed` | `external_id, content_hash, source, jd_text, embedding vector(768)` |
| *(none)* | `job_alerts` | `user_id, resume_id, keywords, locations, min_score_threshold, is_active` |
| *(none)* | `hiring_packets` | `job_id, org_id, candidate_ids jsonb, packet_json jsonb, share_token` |
| *(none)* | `interview_sessions` | `user_id, job_id, resume_id, room_name, transcript_json, final_scorecard_json, status` |
| *(none)* | `coding_submissions` | `session_id, problem_id, language, source_code, tests_passed, tests_total, runtime_ms` |
| *(none)* | `coding_problems` | `title, difficulty, starter_code, sample_tests, hidden_tests, tags` |

### Citation preservation guarantee

`scoring_service.score_candidate_against_job()` reads PDFs directly with `PyPDFLoader`, passes `[Page X]`-labelled text to Gemini, and Gemini returns `page_number` + `evidence_quote` per requirement. These are written to `scores.page_number` + `scores.evidence_quote` in SQLite today.

After migration these write to `evaluations.evidence_json` (jsonb array: `[{requirement_id, verdict, evidence_quote, page_number, confidence, reasoning}]`). The `GET /api/candidates/{id}` response shape stays identical — `CandidateDrawer.jsx` and `SharedScorecardView.jsx` read `requirements[n].evidence_quote` and `requirements[n].page_number` unchanged.

---

## API Route Change Summary

### Routes to refactor (same path, different internals)

| Route | File today | Change |
|---|---|---|
| `POST /api/jobs` | `app.py` | Inject `org_id`/`owner_id` from JWT; write to Postgres |
| `GET /api/jobs` | `app.py` | Filter by `org_id` |
| `POST /api/jobs/{id}/candidates` | `app.py` | Upload to Supabase Storage; dispatch Celery task; return `task_id` |
| `POST /api/jobs/{id}/screen` | `app.py` | Dispatch `screen_all_candidates_task.delay(job_id)`; return `{"task_id": ...}` |
| `GET /api/candidates/{id}` | `app.py` | Read from `resumes` + `evaluations` in Postgres |
| `POST /api/predict` | `app.py` → `api/rag.py` | Replace `query_rag(database_path=chroma)` with pgvector `similarity_search()` |
| `POST /api/predict/stream` | `app.py` → `api/rag.py` | Same swap; keep SSE shape unchanged |
| All write routes | `app.py` | Replace `Depends(verify_token_optional)` with `Depends(get_current_user)` |

### New routes by phase

```
# Phase 1
GET  /api/auth/me                                   # current user + org

# Phase 2 Async
GET  /api/jobs/{id}/screen/status/{task_id}         # Celery task poll

# Phase 2 Recruiter
GET  /api/candidates/{id}/github-verify             # GitHub public API
POST /api/packets                                   # Create Hiring Manager Packet
GET  /api/packets/{share_token}                     # Public read-only (no auth)

# Phase 2 Candidate/Student
POST /api/evaluations/{id}/rewrite-bullets          # Grounded bullet rewriter
POST /api/evaluations/{id}/outreach-draft           # Cold outreach generator

# Phase 3 Job Feed
GET  /api/feed/jobs                                 # Paginated live job feed
POST /api/feed/alerts                               # Create/update alert
GET  /api/feed/alerts                               # List user alerts
GET  /api/feed/matches/{alert_id}                   # Matched jobs for alert
POST /api/feed/ingest                               # Admin manual trigger

# Phase 4 Interviews
POST /api/interviews                                # Create session + LiveKit room
GET  /api/interviews/{id}                           # Session detail
POST /api/interviews/{id}/end                       # End + trigger scorecard
POST /api/code/run                                  # Sample test execution (Piston)
POST /api/code/submit                               # Submit + save result
GET  /api/problems                                  # Problem bank list
GET  /api/problems/{id}                             # Problem detail + starter code

# Phase 5 Deployment
GET  /api/health                                    # Already exists; enrich response
```

---

## AWS Infrastructure Notes

AWS is available as a deployment target. Use it in these specific cases:

| Service | Use case | Alternative |
|---|---|---|
| **ECS Fargate** | FastAPI backend + Celery workers as separate task definitions | Railway/Render |
| **ECR** | Docker image registry for backend + worker images | Docker Hub |
| **ElastiCache (Redis)** | Celery broker + SSE pub/sub in production | Upstash Redis |
| **S3 + CloudFront** | Frontend static hosting if Vercel quota is a concern; also backup PDF mirror | Vercel |
| **SES** | Transactional email (job alert notifications, scorecard share emails) | Resend/Sendgrid |
| **Secrets Manager** | Store `SUPABASE_SERVICE_ROLE_KEY`, `GEMINI_API_KEY`, `LIVEKIT_API_SECRET` | Railway env vars |
| **CloudWatch** | Centralized log aggregation for all Fargate tasks | Render logs |

Supabase (PostgreSQL + pgvector + Auth + Storage) remains the primary database regardless of where compute runs — it is not replaced by RDS. AWS compute is additive, not a replacement.

---

---

# Phase 1 — Cloud Foundation, Multi-Tenancy & Storage Migration

**Duration**: Days 1–5  
**Goal**: Eliminate all local file dependencies. Zero data lives on disk after this phase.

---

## Task 1.1 — Centralise Configuration (`backend/core/config.py`)

### What & Why

Every `os.getenv()` call is scattered across `app.py`, `database.py`, `rag_pipeline.py`, `utils.py`, `scoring_service.py`, and `job_service.py`. A `Pydantic BaseSettings` class centralises and validates all env vars at startup, so a misconfigured deployment fails immediately with a clear error instead of silently degrading.

### Files to Create

**`backend/core/__init__.py`** — empty

**`backend/core/config.py`**
```python
from pydantic_settings import BaseSettings
from typing import List

class Settings(BaseSettings):
    # Gemini
    google_api_key: str = ""
    gemini_api_key: str = ""
    gemini_embedding_model: str = "models/gemini-embedding-001"
    gemini_chat_model: str = "gemini-1.5-flash"   # corrected from gemini-3.8-flash

    # Supabase
    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_service_role_key: str = ""
    supabase_storage_bucket: str = "resumes-pdf"

    # Database
    database_url: str = ""   # asyncpg DSN

    # Redis / Celery
    redis_url: str = "redis://localhost:6379/0"

    # App
    allowed_origins: str = "http://localhost:5173"
    app_access_token: str = ""
    max_upload_size_bytes: int = 15 * 1024 * 1024
    rate_limit_per_minute: int = 120
    port: int = 5000

    # GitHub (optional, raises rate-limit from 60/h to 5000/h)
    github_pat: str = ""

    # LiveKit (Phase 4)
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""

    # Code runner (Phase 4)
    piston_api_url: str = "https://emkc.org/api/v2/piston"

    # JSearch (Phase 3)
    jsearch_api_key: str = ""

    @property
    def effective_api_key(self) -> str:
        return (self.google_api_key or self.gemini_api_key).strip()

    @property
    def cors_origins(self) -> List[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    class Config:
        env_file = ".env"
        case_sensitive = False

settings = Settings()
```

### Files to Modify

**`backend/app.py`** — Replace all `os.getenv(...)` for the above variables with `from backend.core.config import settings` and `settings.<field>`. Specifically:
- Line ~54: `raw_origins = os.getenv("ALLOWED_ORIGINS", "").strip()` → `allowed_origins = settings.cors_origins`
- Line ~63: `RATE_LIMIT_PER_MINUTE = int(os.getenv(...))` → `settings.rate_limit_per_minute`
- Line ~92: `expected_token = os.getenv("APP_ACCESS_TOKEN", "").strip()` → `settings.app_access_token`
- Line ~102: `MAX_FILE_SIZE_BYTES = int(os.getenv(...))` → `settings.max_upload_size_bytes`

**`backend/utils.py`** — Replace `get_api_key()` body with `return settings.effective_api_key`

**`backend/scoring_service.py`** — Fix model names: replace `"gemini-3.8-flash"` → `"gemini-1.5-flash"`, `"gemini-3.5-flash-lite"` → `"gemini-1.5-flash-8b"` in `candidate_models` list

**`backend/job_service.py`** — Same model name fix

**`.env.example`** — Add all new vars with comments

### Dependencies

```
pydantic-settings>=2.2.0
```

### Tests

```bash
# tests/test_config.py
def test_settings_loads():
    s = Settings()
    assert isinstance(s.max_upload_size_bytes, int)

def test_model_names_are_valid():
    # Verify gemini-3.8-flash is NOT present anywhere
    import backend.scoring_service as ss
    assert "gemini-3.8-flash" not in str(ss.candidate_models)
```

### Demo

```bash
python -c "from backend.core.config import settings; print(settings.gemini_chat_model)"
# Output: gemini-1.5-flash
```

---

## Task 1.2 — PostgreSQL Schema + Supabase Bootstrap

### What & Why

Write all DDL and run it against Supabase. This is the foundation every subsequent task depends on.

### Files to Create

**`backend/migrations/001_initial_schema.sql`**

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

CREATE TABLE users (
    id               uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    supabase_auth_id text UNIQUE NOT NULL,
    email            text NOT NULL,
    full_name        text,
    role_mode        text DEFAULT 'recruiter' CHECK (role_mode IN ('recruiter','candidate')),
    plan_tier        text DEFAULT 'free',
    created_at       timestamptz DEFAULT now()
);

CREATE TABLE organizations (
    id         uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    name       text NOT NULL,
    owner_id   uuid REFERENCES users(id),
    plan_tier  text DEFAULT 'free',
    created_at timestamptz DEFAULT now()
);

CREATE TABLE org_members (
    org_id  uuid REFERENCES organizations(id) ON DELETE CASCADE,
    user_id uuid REFERENCES users(id) ON DELETE CASCADE,
    role    text DEFAULT 'member',
    PRIMARY KEY (org_id, user_id)
);

CREATE TABLE jobs (
    id             uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    owner_id       uuid REFERENCES users(id),
    org_id         uuid REFERENCES organizations(id),
    workspace_type text DEFAULT 'recruiter' CHECK (workspace_type IN ('recruiter','candidate')),
    title          text NOT NULL,
    description    text NOT NULL,
    embedding      vector(768),
    created_at     timestamptz DEFAULT now(),
    updated_at     timestamptz DEFAULT now()
);

CREATE TABLE job_criteria (
    id         uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    job_id     uuid REFERENCES jobs(id) ON DELETE CASCADE,
    text       text NOT NULL,
    category   text NOT NULL CHECK (category IN ('must_have','nice_to_have')),
    weight     float DEFAULT 0.75,
    sort_order int   DEFAULT 0
);

CREATE TABLE resumes (
    id               uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    owner_id         uuid REFERENCES users(id),
    org_id           uuid REFERENCES organizations(id),
    job_id           uuid REFERENCES jobs(id) ON DELETE CASCADE,
    filename         text NOT NULL,
    file_url         text,            -- Supabase Storage path
    parsed_text      text,
    github_url       text,
    github_data      jsonb,
    is_master_profile bool DEFAULT false,
    name             text DEFAULT '',
    email            text DEFAULT '',
    phone            text DEFAULT '',
    skills           text DEFAULT '',
    education        text DEFAULT '',
    years_exp        float DEFAULT 0,
    status           text DEFAULT 'new' CHECK (status IN ('new','shortlisted','maybe','rejected')),
    notes            text DEFAULT '',
    fit_score        int DEFAULT 0,
    summary          text DEFAULT '',
    gaps             text DEFAULT '',
    must_haves_met   int DEFAULT 0,
    must_haves_total int DEFAULT 0,
    nice_to_haves_met   int DEFAULT 0,
    nice_to_haves_total int DEFAULT 0,
    interview_questions jsonb DEFAULT '[]',
    risk_flags          jsonb DEFAULT '[]',
    source           text DEFAULT 'direct_upload',
    share_token      text UNIQUE,
    share_enabled    bool DEFAULT false,
    created_at       timestamptz DEFAULT now(),
    updated_at       timestamptz DEFAULT now()
);

CREATE TABLE resume_chunks (
    id          uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    resume_id   uuid REFERENCES resumes(id) ON DELETE CASCADE,
    page_number int NOT NULL,
    chunk_text  text NOT NULL,
    embedding   vector(768)
);

CREATE TABLE evaluations (
    id                      uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    resume_id               uuid REFERENCES resumes(id) ON DELETE CASCADE,
    job_id                  uuid REFERENCES jobs(id) ON DELETE CASCADE,
    org_id                  uuid REFERENCES organizations(id),
    fit_score               int DEFAULT 0,
    summary                 text DEFAULT '',
    gaps                    text DEFAULT '',
    evidence_json           jsonb DEFAULT '[]',
    risk_flags_json         jsonb DEFAULT '[]',
    interview_questions     jsonb DEFAULT '[]',
    rewritten_bullets_json  jsonb DEFAULT '[]',
    recruiter_notes         text DEFAULT '',
    share_token             text UNIQUE,
    share_enabled           bool DEFAULT false,
    status                  text DEFAULT 'new',
    created_at              timestamptz DEFAULT now(),
    updated_at              timestamptz DEFAULT now()
);

CREATE TABLE stage_history (
    id           uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    resume_id    uuid REFERENCES resumes(id) ON DELETE CASCADE,
    job_id       uuid REFERENCES jobs(id) ON DELETE CASCADE,
    org_id       uuid,
    from_stage   text,
    to_stage     text NOT NULL,
    changed_at   timestamptz DEFAULT now()
);

CREATE TABLE hiring_packets (
    id            uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    job_id        uuid REFERENCES jobs(id),
    org_id        uuid,
    candidate_ids jsonb NOT NULL,
    packet_json   jsonb,
    share_token   text UNIQUE,
    created_at    timestamptz DEFAULT now(),
    expires_at    timestamptz
);

-- Indexes
CREATE INDEX idx_resumes_job         ON resumes(job_id);
CREATE INDEX idx_resumes_org         ON resumes(org_id);
CREATE INDEX idx_resumes_score       ON resumes(job_id, fit_score DESC);
CREATE INDEX idx_resumes_share       ON resumes(share_token);
CREATE INDEX idx_job_criteria_job    ON job_criteria(job_id);
CREATE INDEX idx_evaluations_resume  ON evaluations(resume_id);
CREATE INDEX idx_evaluations_job     ON evaluations(job_id);
CREATE INDEX idx_stage_history_job   ON stage_history(job_id);

-- pgvector ANN index (build after first data load)
CREATE INDEX idx_resume_chunks_emb   ON resume_chunks
    USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);
```

**`backend/migrations/002_rls_policies.sql`**

```sql
-- Enable RLS on all tenant-sensitive tables
ALTER TABLE resumes         ENABLE ROW LEVEL SECURITY;
ALTER TABLE evaluations     ENABLE ROW LEVEL SECURITY;
ALTER TABLE resume_chunks   ENABLE ROW LEVEL SECURITY;
ALTER TABLE jobs            ENABLE ROW LEVEL SECURITY;

-- Users see only their org's resumes
CREATE POLICY resume_org_isolation ON resumes
    USING (org_id = (SELECT org_id FROM users WHERE supabase_auth_id = auth.uid() LIMIT 1));

CREATE POLICY eval_org_isolation ON evaluations
    USING (org_id = (SELECT org_id FROM users WHERE supabase_auth_id = auth.uid() LIMIT 1));

CREATE POLICY job_org_isolation ON jobs
    USING (org_id = (SELECT org_id FROM users WHERE supabase_auth_id = auth.uid() LIMIT 1));

-- Service role bypasses all RLS (used by backend workers)
```

**`backend/migrations/003_job_feed.sql`** *(created now, used in Phase 3)*

```sql
CREATE TABLE job_feed (
    id           uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    source       text NOT NULL,
    external_id  text,
    content_hash text UNIQUE,
    title        text NOT NULL,
    company      text,
    location     text,
    is_remote    bool DEFAULT false,
    apply_url    text,
    jd_text      text,
    embedding    vector(768),
    criteria_json jsonb DEFAULT '[]',
    posted_at    timestamptz,
    ingested_at  timestamptz DEFAULT now()
);

CREATE TABLE job_alerts (
    id                  uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id             uuid REFERENCES users(id) ON DELETE CASCADE,
    resume_id           uuid REFERENCES resumes(id),
    keywords            text[],
    locations           text[],
    min_score_threshold int DEFAULT 68,
    is_active           bool DEFAULT true,
    created_at          timestamptz DEFAULT now()
);

CREATE INDEX idx_job_feed_hash      ON job_feed(content_hash);
CREATE INDEX idx_job_feed_posted    ON job_feed(posted_at DESC);
CREATE INDEX idx_job_feed_embedding ON job_feed
    USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);
```

**`backend/migrations/004_interview_tables.sql`** *(created now, used in Phase 4)*

```sql
CREATE TABLE coding_problems (
    id           uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    title        text NOT NULL,
    difficulty   text CHECK (difficulty IN ('easy','medium','hard')),
    description  text NOT NULL,
    starter_code jsonb NOT NULL,  -- {python: "...", javascript: "..."}
    sample_tests jsonb NOT NULL,
    hidden_tests jsonb NOT NULL,
    tags         text[],
    created_at   timestamptz DEFAULT now()
);

CREATE TABLE interview_sessions (
    id                 uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id            uuid REFERENCES users(id),
    job_id             uuid REFERENCES jobs(id),
    resume_id          uuid REFERENCES resumes(id),
    problem_id         uuid REFERENCES coding_problems(id),
    room_name          text UNIQUE NOT NULL,
    transcript_json    jsonb DEFAULT '[]',
    final_code         text,
    final_scorecard_json jsonb,
    status             text DEFAULT 'pending' CHECK (status IN ('pending','active','ended')),
    created_at         timestamptz DEFAULT now(),
    ended_at           timestamptz
);

CREATE TABLE coding_submissions (
    id           uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    session_id   uuid REFERENCES interview_sessions(id) ON DELETE CASCADE,
    problem_id   uuid REFERENCES coding_problems(id),
    language     text NOT NULL,
    source_code  text NOT NULL,
    tests_passed int DEFAULT 0,
    tests_total  int DEFAULT 0,
    runtime_ms   int,
    ai_feedback  text,
    submitted_at timestamptz DEFAULT now()
);
```

### New Environment Variables

```bash
SUPABASE_URL=https://xxxx.supabase.co
SUPABASE_ANON_KEY=eyJ...
SUPABASE_SERVICE_ROLE_KEY=eyJ...
SUPABASE_STORAGE_BUCKET=resumes-pdf
DATABASE_URL=postgresql+asyncpg://postgres:password@db.xxxx.supabase.co:5432/postgres
```

### Tests

```bash
# tests/test_migrations.py
def test_all_tables_exist(pg_conn):
    tables = pg_conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname='public'"
    ).fetchall()
    names = {r[0] for r in tables}
    assert {"users","organizations","resumes","resume_chunks","evaluations","jobs"}.issubset(names)

def test_vector_extension(pg_conn):
    result = pg_conn.execute(
        "SELECT extname FROM pg_extension WHERE extname='vector'"
    ).fetchone()
    assert result is not None
```

### Demo

Connect to Supabase Table Editor — 12 tables visible including `resume_chunks` with `embedding vector(768)` column type.

---

## Task 1.3 — Supabase Client + AsyncPG DB Layer

### What & Why

Replace `backend/database.py`'s `sqlite3.connect()` with an async Postgres layer. Keep the same public method signatures (`get_job`, `add_candidate`, `save_candidate_scores`, etc.) so all call sites in `app.py` and `scoring_service.py` need minimal changes.

### Files to Create

**`backend/core/supabase_client.py`**
```python
from supabase import create_client, Client
from backend.core.config import settings
import asyncpg, asyncio
from typing import Optional

_supabase: Optional[Client] = None
_pool: Optional[asyncpg.Pool] = None

def get_supabase() -> Client:
    global _supabase
    if _supabase is None:
        _supabase = create_client(settings.supabase_url, settings.supabase_service_role_key)
    return _supabase

async def get_pool() -> asyncpg.Pool:
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(
            dsn=settings.database_url,
            min_size=2, max_size=10,
            command_timeout=30,
        )
    return _pool
```

**`backend/services/db_service.py`** — Rewrite of `backend/database.py` with async methods backed by asyncpg. Keep the same method names as `TalentScanDB` so imports change minimally. Key differences:
- All methods become `async def`
- Use `await pool.fetch(...)` / `await pool.fetchrow(...)` / `await pool.execute(...)`
- All queries add `WHERE org_id = $n` tenant filter parameter
- JSON fields (`interview_questions`, `risk_flags`) stored as jsonb natively — no `json.dumps`/`json.loads`
- `save_candidate_scores()` writes to `evaluations` table with `evidence_json` (jsonb array) instead of separate `scores` rows

**`backend/core/db_async.py`**
```python
from fastapi import Depends
from backend.core.supabase_client import get_pool
import asyncpg

async def get_db():
    pool = await get_pool()
    async with pool.acquire() as conn:
        yield conn
```

### Files to Modify

**`backend/app.py`**:
- Replace `from database import db` with `from backend.services.db_service import db`
- Add `async` to route handlers that now call async db methods
- Remove `from utils import ... invalidate_chroma_cache` (Chroma gone after Task 1.5)

**`backend/scoring_service.py`**:
- Replace `from database import db` with `from backend.services.db_service import db`
- Calls to `db.save_candidate_scores()` now pass `evidence_json` list instead of flat fields — update argument names

### Dependencies

```
supabase>=2.4.0
asyncpg>=0.29.0
```

### Tests

```bash
pytest tests/test_db_service.py::test_create_and_get_job -v
pytest tests/test_db_service.py::test_add_candidate_has_org_id -v
pytest tests/test_db_service.py::test_list_candidates_scoped_to_org -v
# Cross-tenant: insert job under org_A, query with org_B connection → empty result
pytest tests/test_db_service.py::test_cross_tenant_isolation -v
```

---

## Task 1.4 — JWT Authentication Middleware

### What & Why

Replace the static-secret `verify_token_optional()` guard with real per-user Supabase JWT verification. After this task, every write route identifies a real user and their org.

### Files to Create

**`backend/core/security.py`**
```python
from fastapi import Header, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from jose import jwt, JWTError
from pydantic import BaseModel
from typing import Optional
import httpx, time

bearer_scheme = HTTPBearer(auto_error=False)

class UserClaims(BaseModel):
    user_id: str
    org_id: Optional[str] = None
    email: str = ""
    role: str = "member"
    plan_tier: str = "free"

_JWKS_CACHE: dict = {}
_JWKS_EXPIRY: float = 0.0

async def _get_jwks() -> dict:
    global _JWKS_CACHE, _JWKS_EXPIRY
    if time.time() < _JWKS_EXPIRY:
        return _JWKS_CACHE
    async with httpx.AsyncClient() as c:
        r = await c.get(f"{settings.supabase_url}/auth/v1/.well-known/jwks.json")
        r.raise_for_status()
        _JWKS_CACHE = r.json()
        _JWKS_EXPIRY = time.time() + 3600
    return _JWKS_CACHE

async def get_current_user(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> UserClaims:
    if not creds:
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    token = creds.credentials
    try:
        jwks = await _get_jwks()
        payload = jwt.decode(token, jwks, algorithms=["RS256"],
                             audience="authenticated")
        meta = payload.get("app_metadata", {})
        return UserClaims(
            user_id=payload["sub"],
            org_id=meta.get("org_id"),
            email=payload.get("email", ""),
            role=meta.get("role", "member"),
            plan_tier=meta.get("plan_tier", "free"),
        )
    except JWTError as e:
        raise HTTPException(status_code=401, detail=f"Invalid token: {e}")
```

**`backend/core/dependencies.py`**
```python
from fastapi import Depends, HTTPException
from backend.core.security import get_current_user, UserClaims

async def require_recruiter(
    user: UserClaims = Depends(get_current_user)
) -> UserClaims:
    if user.role not in ("recruiter", "owner", "admin"):
        raise HTTPException(403, "Recruiter role required")
    return user
```

### Files to Modify

**`backend/app.py`**:
- Delete the `verify_token_optional` function (lines ~86–98)
- Add `from backend.core.security import get_current_user` import
- Replace `_auth: bool = Depends(verify_token_optional)` with `current_user: UserClaims = Depends(get_current_user)` on these routes: `POST /api/jobs`, `PATCH /api/jobs/{id}`, `DELETE /api/jobs/{id}`, `POST /api/jobs/{id}/candidates`, `PATCH /api/candidates/{id}`, `POST /api/candidate-self-check`
- Pass `org_id=current_user.org_id` to all `db.*` calls

**Frontend — `frontend/src/lib/supabase.ts`** (new file):
```ts
import { createClient } from "@supabase/supabase-js";
export const supabase = createClient(
  import.meta.env.VITE_SUPABASE_URL,
  import.meta.env.VITE_SUPABASE_ANON_KEY
);
```

**Frontend — `frontend/src/hooks/useAuth.ts`** (new file):
```ts
import { useEffect, useState } from "react";
import { supabase } from "../lib/supabase";
import type { Session } from "@supabase/supabase-js";

export function useAuth() {
  const [session, setSession] = useState<Session | null>(null);
  useEffect(() => {
    supabase.auth.getSession().then(({ data }) => setSession(data.session));
    const { data: sub } = supabase.auth.onAuthStateChange((_, s) => setSession(s));
    return () => sub.subscription.unsubscribe();
  }, []);
  return { session, user: session?.user ?? null, signOut: () => supabase.auth.signOut() };
}
```

**Frontend — `frontend/src/api/client.js`**:
- Add a request interceptor that attaches the Supabase JWT as `Authorization: Bearer {token}` on every request

**Frontend — `frontend/package.json`**:
```
"@supabase/supabase-js": "^2.43.0"
```

**New frontend env vars**:
```
VITE_SUPABASE_URL=https://xxxx.supabase.co
VITE_SUPABASE_ANON_KEY=eyJ...
```

### Dependencies

```
python-jose[cryptography]>=3.3.0
httpx>=0.27.0
```

### Tests

```bash
pytest tests/test_auth.py::test_no_token_returns_401 -v
pytest tests/test_auth.py::test_expired_jwt_returns_401 -v
pytest tests/test_auth.py::test_valid_jwt_extracts_user_claims -v
pytest tests/test_auth.py::test_cross_org_job_access_blocked -v
```

### Demo

```bash
curl -X POST http://localhost:5000/api/jobs \
  -H "Content-Type: application/json" \
  -d '{"description":"test"}'
# Returns: 401 Unauthorized

curl -X POST http://localhost:5000/api/jobs \
  -H "Authorization: Bearer <valid-supabase-jwt>" \
  -H "Content-Type: application/json" \
  -d '{"description":"test"}'
# Returns: 200 with job object
```

---

## Task 1.5 — Supabase Storage + PDF Sanitization

### What & Why

Stop writing PDFs to `uploads/pdfs/` on local disk. Every uploaded PDF goes to Supabase Storage and is referenced by a URL — meaning the `StaticFiles` mount and the `uploads/` Docker volume both become unnecessary.

### Files to Create

**`backend/services/storage_service.py`**
```python
from backend.core.supabase_client import get_supabase
from backend.core.config import settings
import uuid

async def upload_pdf(file_bytes: bytes, org_id: str, original_filename: str) -> str:
    """Returns the Supabase Storage path: {org_id}/{uuid}/{filename}"""
    sb = get_supabase()
    path = f"{org_id}/{uuid.uuid4()}/{original_filename}"
    sb.storage.from_(settings.supabase_storage_bucket).upload(
        path, file_bytes, {"content-type": "application/pdf", "upsert": "false"}
    )
    return path

async def get_presigned_url(storage_path: str, expires_in: int = 3600) -> str:
    sb = get_supabase()
    result = sb.storage.from_(settings.supabase_storage_bucket)\
        .create_signed_url(storage_path, expires_in)
    return result["signedURL"]

async def delete_pdf(storage_path: str) -> None:
    sb = get_supabase()
    sb.storage.from_(settings.supabase_storage_bucket).remove([storage_path])
```

**`backend/services/pdf_sanitizer.py`**
```python
import re
from typing import List

# Invisible/control characters used in prompt-injection attacks
_CONTROL   = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u2060\ufeff\u00ad]")
_EXCESS_SPACES = re.compile(r" {20,}")  # 20+ consecutive spaces → injection padding

def sanitize_pages(pages: List[str]) -> List[str]:
    clean = []
    for page in pages:
        p = _CONTROL.sub("", page)
        p = _ZERO_WIDTH.sub("", p)
        p = _EXCESS_SPACES.sub(" ", p)
        clean.append(p)
    return clean
```

### Files to Modify

**`backend/app.py`** — `upload_job_candidates` route (the block starting with `for file in resumes:`):
- Replace `with open(target_path, "wb") as buffer: shutil.copyfileobj(file.file, buffer)` with:
  ```python
  storage_path = await storage_service.upload_pdf(content, current_user.org_id, filename)
  ```
- After `PyPDFLoader` page extraction, pipe pages through `pdf_sanitizer.sanitize_pages(pages)`
- Store `file_url=storage_path` on the candidate record
- Remove `shutil` import and `from fastapi.staticfiles import StaticFiles` + `app.mount("/uploads", ...)` once all upload routes are migrated

**`backend/scoring_service.py`** — `load_candidate_pages()`:
- After checking local path, add fallback: if not found locally, fetch presigned URL from Supabase Storage, download bytes, parse with `PyMuPDF` / `pypdf`

### Dependencies

```
pymupdf>=1.24.0   # fitz — faster page extraction than pypdf for large PDFs
```

### Tests

```bash
pytest tests/test_storage.py::test_upload_returns_storage_path -v
pytest tests/test_storage.py::test_presigned_url_has_https -v
pytest tests/test_pdf_sanitizer.py::test_null_bytes_stripped -v
pytest tests/test_pdf_sanitizer.py::test_zero_width_chars_stripped -v
pytest tests/test_pdf_sanitizer.py::test_normal_text_unchanged -v
```

### Demo

Upload a PDF via the UI upload button — no file appears in `uploads/pdfs/`; Supabase Storage bucket shows the file at `{org_id}/{uuid}/{filename}.pdf`.

---

## Task 1.6 — Replace ChromaDB with pgvector

### What & Why

Eliminate the `chroma/` local directory entirely. `resume_chunks` with `embedding vector(768)` replaces it. The RAG free-text path (`query_rag` / `stream_rag` in `utils.py`) and the scoring path (`scoring_service.py`) both benefit from cloud-persisted, tenant-isolated vector search.

### Files to Create

**`backend/services/vector_service.py`**
```python
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from backend.core.config import settings
from backend.core.supabase_client import get_pool
import uuid
from typing import List
from dataclasses import dataclass

@dataclass
class ChunkResult:
    chunk_text: str
    page_number: int
    resume_id: str
    filename: str
    distance: float

_embeddings = None
def _get_embedder():
    global _embeddings
    if _embeddings is None:
        _embeddings = GoogleGenerativeAIEmbeddings(
            model=settings.gemini_embedding_model,
            google_api_key=settings.effective_api_key,
        )
    return _embeddings

async def embed_text(text: str) -> List[float]:
    return _get_embedder().embed_query(text)

async def upsert_resume_chunks(
    resume_id: str, chunks: List[dict]  # [{page_number, chunk_text}]
) -> None:
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM resume_chunks WHERE resume_id = $1", uuid.UUID(resume_id)
        )
        rows = []
        for c in chunks:
            emb = await embed_text(c["chunk_text"])
            rows.append((
                uuid.uuid4(), uuid.UUID(resume_id),
                c["page_number"], c["chunk_text"], str(emb)
            ))
        await conn.executemany(
            """INSERT INTO resume_chunks (id, resume_id, page_number, chunk_text, embedding)
               VALUES ($1, $2, $3, $4, $5::vector)""",
            rows
        )

async def similarity_search(
    query_text: str, org_id: str, limit: int = 24
) -> List[ChunkResult]:
    q_emb = await embed_text(query_text)
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """SELECT rc.chunk_text, rc.page_number, rc.resume_id::text,
                      r.filename,
                      rc.embedding <=> $1::vector AS distance
               FROM resume_chunks rc
               JOIN resumes r ON rc.resume_id = r.id
               WHERE r.org_id = $2
               ORDER BY distance ASC
               LIMIT $3""",
            str(q_emb), uuid.UUID(org_id), limit
        )
    return [ChunkResult(**dict(r)) for r in rows]
```

### Files to Modify

**`backend/rag_pipeline.py`**:
- Remove all `Chroma`, `langchain_chroma`, `langchain_text_splitters` imports
- Keep `load_documents()` (PyPDFLoader per file) and `chunk_documents()` (RecursiveCharacterTextSplitter, chunk_size=800)
- Replace `populate_chroma(chunks)` with:
  ```python
  for resume_id, page_chunks in chunks_by_resume.items():
      await vector_service.upsert_resume_chunks(resume_id, page_chunks)
  ```
- Delete `clear_database()` (the `shutil.rmtree` method)
- `run_pipeline()` becomes `async def run_pipeline()`

**`backend/utils.py`**:
- Delete `get_chroma_store()`, `_CACHED_CHROMA`, `_CACHED_EMBEDDINGS`, `_CHROMA_LOCK`, `_CACHED_DB_PATH`, `_CACHED_API_KEY`
- Delete `invalidate_chroma_cache()`
- In `prepare_rag_context()`: replace `db.similarity_search_with_score(search_query, k=fetch_k)` with `await vector_service.similarity_search(search_query, org_id, limit=24)`
- Keep all context-assembly logic (per-source capping dict, `filename_to_cand` name enrichment, `context_blocks` join) — only the data source changes
- `prepare_rag_context()`, `query_rag()`, `stream_rag()` all become `async def`

**`requirements.txt`**:
- Remove: `chromadb>=0.4.0`, `langchain-chroma>=0.1.0`
- Add: `pgvector>=0.3.2`

### Tests

```bash
pytest tests/test_vector_service.py::test_upsert_stores_correct_page_numbers -v
pytest tests/test_vector_service.py::test_similarity_search_returns_chunk_results -v
pytest tests/test_vector_service.py::test_search_scoped_to_org -v
# Verify org_B cannot retrieve org_A's chunks
pytest tests/test_vector_service.py::test_cross_org_search_isolation -v
```

### Demo

```bash
# Upload a resume PDF via the UI
# Then:
psql $DATABASE_URL -c "SELECT page_number, left(chunk_text, 60) FROM resume_chunks LIMIT 5;"
# Shows rows with correct page_number values

# Run AskAI query — verify correct candidate name in response (name enrichment still works)
```

---

# Phase 2 — Async Screening & Dual-Mode Core

**Duration**: Days 6–12  
**Goal**: Unblock the synchronous HTTP bottleneck. Ship recruiter upgrades and the Student/Candidate X-Ray mode.

---

## Task 2.1 — Celery + Redis Worker

### What & Why

`POST /api/jobs/{id}/screen` currently blocks a Uvicorn worker thread for the entire batch. With Celery + Redis, the HTTP handler returns immediately with a `task_id`. The frontend's existing SSE consumer in `BulkUploadModal.jsx` (which already polls for `done` and `progress_percent` events) stays compatible — only the backend event source changes from an in-process generator to Redis Pub/Sub.

### Files to Create

**`backend/workers/__init__.py`** — empty

**`backend/workers/celery_app.py`**
```python
from celery import Celery
from backend.core.config import settings

celery_app = Celery(
    "talentscan",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["backend.workers.screening_tasks", "backend.workers.ingest_tasks"]
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
)
```

**`backend/workers/screening_tasks.py`**
```python
import json, redis as _redis
from backend.workers.celery_app import celery_app
from backend.core.config import settings
from backend.scoring_service import score_candidate_against_job

r = _redis.from_url(settings.redis_url)

@celery_app.task(bind=True, max_retries=2, default_retry_delay=5)
def screen_candidate_task(self, candidate_id: str, job_id: str, total: int, index: int):
    try:
        scored = score_candidate_against_job(candidate_id, job_id)
        event = {
            "candidate_id": candidate_id,
            "candidate_name": scored.get("name") or scored.get("filename"),
            "fit_score": scored.get("fit_score", 0),
            "must_haves_met": scored.get("must_haves_met", 0),
            "must_haves_total": scored.get("must_haves_total", 0),
            "gaps": scored.get("gaps", ""),
            "current": index + 1,
            "total": total,
            "progress_percent": int(((index + 1) / total) * 100),
            "done": False,
        }
        r.publish(f"screening:{job_id}", json.dumps(event))
        return event
    except Exception as exc:
        r.publish(f"screening:{job_id}", json.dumps({
            "candidate_id": candidate_id, "error": str(exc),
            "current": index + 1, "total": total, "done": False
        }))
        raise self.retry(exc=exc)

@celery_app.task
def screen_all_candidates_task(job_id: str):
    # Import here to avoid circular imports at module level
    from backend.services.db_service import db
    import asyncio
    candidates = asyncio.run(db.list_candidates_for_job(job_id))
    total = len(candidates)
    if total == 0:
        r.publish(f"screening:{job_id}", json.dumps({"done": True, "total": 0}))
        return
    for idx, cand in enumerate(candidates):
        screen_candidate_task.delay(cand["id"], job_id, total, idx)
```

**`backend/api/screening_sse.py`** — New SSE endpoint replacing the old `StreamingResponse(screen_all_candidates_generator(...))`

```python
import json, asyncio
import redis.asyncio as aioredis
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from backend.core.config import settings
from backend.core.security import get_current_user
from backend.workers.screening_tasks import screen_all_candidates_task

router = APIRouter()

@router.post("/api/jobs/{job_id}/screen")
async def trigger_screen(job_id: str, current_user=Depends(get_current_user)):
    task = screen_all_candidates_task.delay(job_id)
    return {"task_id": task.id, "job_id": job_id}

@router.get("/api/jobs/{job_id}/screen/stream")
async def stream_screen_progress(job_id: str, current_user=Depends(get_current_user)):
    async def event_generator():
        r = aioredis.from_url(settings.redis_url)
        async with r.pubsub() as ps:
            await ps.subscribe(f"screening:{job_id}")
            async for message in ps.listen():
                if message["type"] == "message":
                    data = message["data"].decode()
                    yield f"data: {data}\n\n"
                    parsed = json.loads(data)
                    if parsed.get("done"):
                        break
    return StreamingResponse(
        event_generator(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )
```

### Files to Modify

**`backend/app.py`**:
- Replace the `@app.post("/api/jobs/{job_id}/screen")` handler body with `task = screen_all_candidates_task.delay(job_id); return {"task_id": task.id}`
- Add `GET /api/jobs/{job_id}/screen/stream` route importing from `api/screening_sse.py`

**`docker-compose.yml`** — Add services:
```yaml
redis:
  image: redis:7-alpine
  ports: ["6379:6379"]

worker:
  build: { context: ., dockerfile: backend/Dockerfile }
  command: celery -A backend.workers.celery_app worker --loglevel=info --concurrency=4
  env_file: .env
  depends_on: [redis, backend]
```

**Frontend — `frontend/src/components/BulkUploadModal.jsx`**:
- After `POST /api/jobs/{id}/screen` returns `{task_id}`, switch SSE subscription from `POST /api/jobs/{id}/screen` (old streaming body) to `GET /api/jobs/{id}/screen/stream`. The SSE event shape (`progress_percent`, `candidate_name`, `fit_score`, `done`) is identical, so the existing progress render logic is unchanged.

### New Environment Variables

```bash
REDIS_URL=redis://localhost:6379/0
# Production (Upstash):
# REDIS_URL=rediss://default:token@endpoint.upstash.io:6380
# AWS (ElastiCache):
# REDIS_URL=redis://your-elasticache-endpoint:6379
```

### Dependencies

```
celery>=5.4.0
redis>=5.0.0
```

### Tests

```bash
pytest tests/test_celery.py::test_screening_task_dispatched -v
pytest tests/test_celery.py::test_sse_receives_progress_events -v
# Integration: upload 5 PDFs, trigger screen, collect all SSE events, verify count
pytest tests/test_celery.py::test_all_candidates_receive_sse_event -v
```

---

## Task 2.2 — GitHub Portfolio Verification

### What & Why

When a resume contains a GitHub URL, attach real repo metadata (repo count, top languages, last commit date) to the Evidence Drawer. Uses GitHub's public API — no token needed for public profiles, PAT raises rate-limit to 5000/h.

### Files to Create

**`backend/services/github_verify.py`**
```python
import httpx, re, logging
from typing import Optional
from dataclasses import dataclass
from backend.core.config import settings

@dataclass
class GitHubProfile:
    username: str
    repo_count: int
    top_languages: list
    last_commit_date: str
    stars_total: int
    profile_url: str

async def extract_github_username(url: str) -> Optional[str]:
    m = re.search(r"github\.com/([A-Za-z0-9_-]+)", url or "")
    return m.group(1) if m else None

async def verify_github_profile(github_url: str) -> Optional[GitHubProfile]:
    username = await extract_github_username(github_url)
    if not username:
        return None
    headers = {"Accept": "application/vnd.github+json"}
    if settings.github_pat:
        headers["Authorization"] = f"token {settings.github_pat}"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            r = await client.get(
                f"https://api.github.com/users/{username}/repos",
                params={"sort": "updated", "per_page": 20, "type": "owner"},
                headers=headers
            )
            if r.status_code == 404:
                return None
            r.raise_for_status()
            repos = r.json()
        lang_counts: dict = {}
        last_commit = ""
        stars = 0
        for repo in repos:
            lang = repo.get("language")
            if lang:
                lang_counts[lang] = lang_counts.get(lang, 0) + 1
            stars += repo.get("stargazers_count", 0)
            pushed = repo.get("pushed_at", "")
            if pushed > last_commit:
                last_commit = pushed
        top_langs = sorted(lang_counts, key=lang_counts.get, reverse=True)[:4]
        return GitHubProfile(
            username=username, repo_count=len(repos),
            top_languages=top_langs,
            last_commit_date=last_commit[:10],
            stars_total=stars,
            profile_url=f"https://github.com/{username}"
        )
    except Exception as e:
        logging.warning(f"[GitHub] Verify failed for {username}: {e}")
        return None
```

### Files to Modify

**`backend/app.py`** — Add new route:
```python
@app.get("/api/candidates/{candidate_id}/github-verify")
async def github_verify_candidate(candidate_id: str, current_user=Depends(get_current_user)):
    cand = await db.get_candidate(candidate_id)
    if not cand:
        return JSONResponse(status_code=404, content={"error": "Candidate not found"})
    result = await github_verify.verify_github_profile(cand.get("github_url", ""))
    if result:
        await db.update_candidate_github_data(candidate_id, result.__dict__)
    return result.__dict__ if result else {"verified": False}
```

**`backend/services/db_service.py`** — Add `update_candidate_github_data(candidate_id, data)` updating `resumes.github_data` jsonb column.

**`frontend/src/components/CandidateDrawer.jsx`** — After the existing upskilling section, add a "GitHub Verified" panel that calls `GET /api/candidates/{id}/github-verify` on a "Verify GitHub" button click and renders `repo_count`, `top_languages` as chips, `last_commit_date`, and a link to the profile.

### Tests

```bash
pytest tests/test_github_verify.py::test_valid_url_extracts_username -v
pytest tests/test_github_verify.py::test_invalid_url_returns_none -v
pytest tests/test_github_verify.py::test_404_github_user_returns_none -v
# Integration test against real GitHub API (mark slow):
pytest tests/test_github_verify.py::test_public_profile_returns_repos -v -m slow
```

---

## Task 2.3 — Hiring Manager Packet

### What & Why

A recruiter can generate a shareable link that presents the top 3 shortlisted candidates in a clean read-only view — no login, no internal notes — suitable for sharing with a hiring manager.

### Files to Create

**`backend/services/packet_service.py`**
```python
import secrets, json
from typing import List
from backend.services.db_service import db

async def create_hiring_packet(job_id: str, candidate_ids: List[str], org_id: str) -> dict:
    candidates = []
    for cid in candidate_ids[:3]:
        c = await db.get_candidate(cid)
        if not c:
            continue
        # Strip internal notes — keep only public-safe fields
        candidates.append({
            "id": c["id"], "name": c["name"], "fit_score": c["fit_score"],
            "summary": c["summary"], "gaps": c["gaps"],
            "must_haves_met": c["must_haves_met"], "must_haves_total": c["must_haves_total"],
            "requirements": c.get("requirements", []),
            "interview_questions": c.get("interview_questions", []),
            "risk_flags": c.get("risk_flags", []),
            "skills": c["skills"], "years_exp": c["years_exp"], "education": c["education"],
        })
    token = secrets.token_urlsafe(22)
    job = await db.get_job(job_id)
    packet_json = {
        "job_id": job_id, "job_title": job["title"] if job else "",
        "candidates": candidates
    }
    await db.create_hiring_packet(job_id, org_id, candidate_ids, packet_json, token)
    return {"share_token": token, "packet_url": f"/packets/{token}", "candidate_count": len(candidates)}
```

**`backend/api/packets.py`** — Mounted on the main app:
```python
router = APIRouter()

@router.post("/api/packets")
async def create_packet(payload: PacketCreate, current_user=Depends(get_current_user)):
    return await packet_service.create_hiring_packet(
        payload.job_id, payload.candidate_ids, current_user.org_id
    )

@router.get("/api/packets/{share_token}")
async def get_packet(share_token: str):  # no auth — public
    packet = await db.get_hiring_packet_by_token(share_token)
    if not packet:
        raise HTTPException(404, "Packet not found or expired")
    return packet
```

**Frontend — `frontend/src/pages/recruiter/PacketView.tsx`** (new page): Public read-only layout rendering up to 3 candidate cards with score rings, evidence citations, and interview questions. Accessible at `/?packet={token}` via URL param detection in `App.jsx` (same pattern as the existing `?share={token}` flow already in `App.jsx` lines 115–125).

### Files to Modify

**`backend/services/db_service.py`** — Add `create_hiring_packet()`, `get_hiring_packet_by_token()`.

**`backend/app.py`** — Import and register `packets.router`.

**`frontend/src/App.jsx`** — Add `packetToken` state detection from `URLSearchParams` alongside existing `shareToken` (line ~115); render `<PacketView token={packetToken} />` when present.

### Tests

```bash
pytest tests/test_packets.py::test_packet_strips_recruiter_notes -v
pytest tests/test_packets.py::test_packet_max_3_candidates -v
pytest tests/test_packets.py::test_expired_token_returns_404 -v
pytest tests/test_packets.py::test_public_access_no_auth -v
```

---

## Task 2.4 — Resume X-Ray: Grounded Bullet Rewriter + Outreach Generator

### What & Why

The Student/Candidate mode flips the evaluation display: missing requirements are shown first. Two new endpoints let candidates improve their resume and generate outreach — both strictly grounded in their actual resume text, no hallucinated metrics.

### Files to Create

**`backend/services/bullet_rewriter.py`**
```python
import re, json, logging
from langchain_google_genai import ChatGoogleGenerativeAI
from backend.core.config import settings

REWRITE_PROMPT = """You are a professional resume writer.
Rewrite exactly 2 resume bullets to address the missing criterion below.
You MUST use ONLY facts, tools, and experiences explicitly present in the
candidate's parsed resume text provided. Do NOT invent new metrics, job
titles, tools, or projects that are not mentioned.

Missing Criterion: {criterion}

Candidate's Parsed Resume Text (source of truth):
{parsed_text}

Respond with valid JSON only:
{{
  "rewrites": [
    {{"original": "<existing bullet if found, else empty>",
      "rewritten": "<improved bullet>",
      "criterion_addressed": "{criterion}"}},
    {{"original": "...", "rewritten": "...", "criterion_addressed": "{criterion}"}}
  ]
}}"""

async def rewrite_bullets(evaluation_id: str, criterion_text: str, parsed_text: str) -> dict:
    llm = ChatGoogleGenerativeAI(
        model=settings.gemini_chat_model,
        google_api_key=settings.effective_api_key,
        max_output_tokens=800, temperature=0.2, timeout=20,
    )
    prompt = REWRITE_PROMPT.format(
        criterion=criterion_text,
        parsed_text=parsed_text[:4000]
    )
    res = llm.invoke(prompt)
    raw = res.content if hasattr(res, "content") else str(res)
    raw = re.sub(r"^```(?:json)?\s*", "", raw.strip(), flags=re.MULTILINE)
    raw = re.sub(r"\s*```$", "", raw.strip(), flags=re.MULTILINE)
    data = json.loads(raw)
    return {"evaluation_id": evaluation_id, "rewrites": data.get("rewrites", [])}
```

**`backend/services/outreach_generator.py`**
```python
import logging
from langchain_google_genai import ChatGoogleGenerativeAI
from backend.core.config import settings

OUTREACH_PROMPT = """Write a 90–110 word LinkedIn connection request or cold email
for a job seeker applying to the role below.
Reference ONLY the highest-scoring matching project or skill from the evidence
citations provided. Do not fabricate achievements not present in the evidence.

Target Role: {job_title}
Candidate Name: {candidate_name}
Top Evidence Citation: {top_evidence}

Output only the message text, no subject line, no preamble."""

async def generate_outreach_draft(evaluation: dict, job_title: str) -> str:
    evidence = evaluation.get("requirements", [])
    met = [e for e in evidence if e.get("verdict") == "met" and e.get("evidence_quote")]
    top = met[0]["evidence_quote"] if met else "my relevant technical background"
    llm = ChatGoogleGenerativeAI(
        model=settings.gemini_chat_model,
        google_api_key=settings.effective_api_key,
        max_output_tokens=300, temperature=0.4, timeout=15,
    )
    prompt = OUTREACH_PROMPT.format(
        job_title=job_title,
        candidate_name=evaluation.get("name", "Candidate"),
        top_evidence=top[:300]
    )
    res = llm.invoke(prompt)
    return res.content if hasattr(res, "content") else str(res)
```

### Files to Modify

**`backend/app.py`** — Add two new routes:
```python
@app.post("/api/evaluations/{evaluation_id}/rewrite-bullets")
async def rewrite_evaluation_bullets(
    evaluation_id: str,
    payload: BulletRewriteRequest,
    current_user=Depends(get_current_user)
):
    cand = await db.get_candidate(evaluation_id)
    return await bullet_rewriter.rewrite_bullets(
        evaluation_id, payload.criterion_text, cand.get("parsed_text", "")
    )

@app.post("/api/evaluations/{evaluation_id}/outreach-draft")
async def generate_outreach(evaluation_id: str, current_user=Depends(get_current_user)):
    cand = await db.get_candidate(evaluation_id)
    job = await db.get_job(cand["job_id"])
    draft = await outreach_generator.generate_outreach_draft(cand, job["title"] if job else "")
    return {"draft": draft}
```

**`backend/schemas.py`** — Add:
```python
class BulletRewriteRequest(BaseModel):
    criterion_text: str

class BulletRewriteResponse(BaseModel):
    evaluation_id: str
    rewrites: List[dict]
```

**Frontend — `frontend/src/views/CandidateSelfCheckView.jsx`**:
- Flip the requirements section to show "Missing / Partial" group first (sorted by `verdict` desc: `missing` before `partial` before `met`)
- Add "✏️ Rewrite Bullet" action button on each missing/partial requirement card, calling `POST /api/evaluations/{id}/rewrite-bullets`
- Add "📨 Generate Outreach" button in the action bar, calling `POST /api/evaluations/{id}/outreach-draft`

**Frontend — `frontend/src/components/BulletRewritePanel.jsx`** (new): Side panel with before/after bullet pairs, copy-to-clipboard button per rewrite.

### Tests

```bash
pytest tests/test_bullet_rewriter.py::test_output_contains_no_hallucinated_tools -v
# Confirm: candidate with no AWS experience → rewritten bullet never mentions AWS
pytest tests/test_bullet_rewriter.py::test_uses_only_parsed_resume_text -v
pytest tests/test_outreach.py::test_draft_references_top_evidence -v
pytest tests/test_outreach.py::test_draft_word_count_90_to_110 -v
```

---

# Phase 3 — Real-Time Job Ingestion & Two-Stage Auto-Matching

**Duration**: Days 13–18  
**Goal**: Continuously ingest fresh job listings, deduplicate them, and run a cost-controlled two-stage match for each active alert.

---

## Task 3.1 — Multi-Source Job Collector

### What & Why

Pull job listings from JSearch (reliable structured API) and supplement with python-jobspy for high-volume tech scraping. Content-hash every listing before insert to skip duplicates. Parse `job_criteria` with Gemini once per unique job — if 100 students match the same listing, the LLM JD parse runs only once.

### Files to Create

**`backend/services/job_ingestor.py`**
```python
import hashlib, logging
from typing import List
from dataclasses import dataclass
import httpx
from backend.core.config import settings

@dataclass
class RawJob:
    source: str
    external_id: str
    title: str
    company: str
    location: str
    is_remote: bool
    apply_url: str
    jd_text: str
    posted_at: str

async def fetch_jsearch_jobs(keywords: str, location: str, num_pages: int = 2) -> List[RawJob]:
    jobs = []
    async with httpx.AsyncClient(timeout=15) as client:
        for page in range(1, num_pages + 1):
            r = await client.get(
                "https://jsearch.p.rapidapi.com/search",
                params={"query": f"{keywords} in {location}", "page": page, "num_pages": 1},
                headers={"X-RapidAPI-Key": settings.jsearch_api_key,
                         "X-RapidAPI-Host": "jsearch.p.rapidapi.com"}
            )
            if r.status_code != 200:
                break
            for item in r.json().get("data", []):
                jobs.append(RawJob(
                    source="jsearch",
                    external_id=item.get("job_id", ""),
                    title=item.get("job_title", ""),
                    company=item.get("employer_name", ""),
                    location=item.get("job_city", "") or item.get("job_country", ""),
                    is_remote=item.get("job_is_remote", False),
                    apply_url=item.get("job_apply_link", ""),
                    jd_text=item.get("job_description", ""),
                    posted_at=item.get("job_posted_at_datetime_utc", "")
                ))
    return jobs

def compute_content_hash(company: str, title: str, location: str) -> str:
    raw = f"{company.lower().strip()}|{title.lower().strip()}|{location.lower().strip()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]
```

**`backend/workers/ingest_tasks.py`**
```python
import asyncio, logging
from backend.workers.celery_app import celery_app
from backend.services.job_ingestor import fetch_jsearch_jobs, compute_content_hash
from backend.services.vector_service import embed_text
from backend.services.db_service import db
from backend.job_service import extract_requirements_from_jd

INGEST_QUERIES = [
    ("software engineer", "India"), ("data engineer", "India"),
    ("backend developer", "remote"), ("full stack developer", "India"),
]

@celery_app.task
def ingest_jobs_task():
    asyncio.run(_ingest_async())

async def _ingest_async():
    for keywords, location in INGEST_QUERIES:
        try:
            raw_jobs = await fetch_jsearch_jobs(keywords, location)
            for job in raw_jobs:
                content_hash = compute_content_hash(job.company, job.title, job.location)
                if await db.job_feed_exists(content_hash):
                    continue
                # Parse criteria once — cached in job_feed.criteria_json
                _, criteria = extract_requirements_from_jd(job.jd_text[:4000])
                embedding = await embed_text(job.jd_text[:2000])
                await db.insert_job_feed(job, content_hash, criteria, embedding)
        except Exception as e:
            logging.error(f"[Ingest] Failed for {keywords}/{location}: {e}")
```

### Files to Modify

**`backend/workers/celery_app.py`** — Add beat schedule:
```python
from celery.schedules import crontab
celery_app.conf.beat_schedule = {
    "ingest-jobs-every-30min": {
        "task": "backend.workers.ingest_tasks.ingest_jobs_task",
        "schedule": crontab(minute="*/30"),
    },
}
```

**`backend/services/db_service.py`** — Add `job_feed_exists(content_hash)`, `insert_job_feed(job, hash, criteria, embedding)`.

**`backend/app.py`** — Add routes:
```python
GET  /api/feed/jobs          # paginated, filter by keywords/location/remote
POST /api/feed/alerts        # create/update user alert
GET  /api/feed/alerts        # list user's alerts
POST /api/feed/ingest        # manual admin trigger
```

### New Environment Variables

```bash
JSEARCH_API_KEY=your_rapidapi_key_here
```

### Dependencies

```
python-jobspy>=0.1.0   # supplemental scraping
```

### Tests

```bash
pytest tests/test_job_ingestor.py::test_content_hash_deterministic -v
pytest tests/test_job_ingestor.py::test_duplicate_hash_skipped -v
pytest tests/test_job_ingestor.py::test_jd_criteria_stored_in_feed -v
```

---

## Task 3.2 — Two-Stage Auto-Matching Engine

### What & Why

Stage 1 uses a cheap pgvector cosine query to filter to plausible matches (cosine similarity ≥ 0.68). Stage 2 runs the full Gemini scoring only on the top 10 per user per 30-minute cycle — keeping LLM costs bounded regardless of how many jobs exist in the feed.

### Files to Create

**`backend/services/job_matcher.py`**
```python
import uuid, asyncio, logging
from typing import List
from backend.services.db_service import db
from backend.services.vector_service import embed_text, get_pool
from backend.scoring_service import score_candidate_against_job

COSINE_THRESHOLD = 0.32  # = 1 - 0.68 similarity; pgvector <=> returns distance

async def stage1_vector_prefilter(resume_embedding: List[float], limit: int = 50) -> List[str]:
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """SELECT id::text FROM job_feed
               WHERE (embedding <=> $1::vector) < $2
                 AND ingested_at > now() - interval '31 minutes'
               ORDER BY (embedding <=> $1::vector) ASC
               LIMIT $3""",
            str(resume_embedding), COSINE_THRESHOLD, limit
        )
    return [r["id"] for r in rows]

async def run_matching_for_alert(alert: dict):
    resume = await db.get_candidate(alert["resume_id"])
    if not resume or not resume.get("parsed_text"):
        return
    r_emb = await embed_text(resume["parsed_text"][:2000])
    candidate_job_ids = await stage1_vector_prefilter(r_emb, limit=50)
    # Stage 2: deep score top 10 only
    for jf_id in candidate_job_ids[:10]:
        try:
            await score_feed_job_against_resume(resume["id"], jf_id, alert)
        except Exception as e:
            logging.warning(f"[Matcher] Stage-2 failed for resume {resume['id']}, job_feed {jf_id}: {e}")

async def score_feed_job_against_resume(resume_id: str, job_feed_id: str, alert: dict):
    jf = await db.get_job_feed(job_feed_id)
    if not jf:
        return
    # Create a temporary job record to reuse existing score_candidate_against_job()
    temp_job = await db.create_temp_job_from_feed(jf, alert["user_id"])
    scored = score_candidate_against_job(resume_id, temp_job["id"])
    if scored.get("fit_score", 0) >= alert.get("min_score_threshold", 68):
        await db.save_job_match(alert["id"], resume_id, job_feed_id, scored)
```

**`backend/workers/matching_tasks.py`**
```python
import asyncio
from backend.workers.celery_app import celery_app
from backend.services.db_service import db
from backend.services.job_matcher import run_matching_for_alert

@celery_app.task
def match_jobs_for_all_alerts():
    asyncio.run(_match_async())

async def _match_async():
    alerts = await db.list_active_alerts()
    for alert in alerts:
        await run_matching_for_alert(alert)
```

### Files to Modify

**`backend/workers/celery_app.py`** — Add to beat schedule:
```python
"match-jobs-every-30min": {
    "task": "backend.workers.matching_tasks.match_jobs_for_all_alerts",
    "schedule": crontab(minute="15,45"),   # offset 15min from ingestor
},
```

**`backend/services/db_service.py`** — Add:
- `get_job_feed(job_feed_id)`, `list_active_alerts()`, `save_job_match()`, `create_temp_job_from_feed()`

**`backend/app.py`** — Add `GET /api/feed/matches/{alert_id}` route.

**Frontend — `frontend/src/pages/candidate/LiveJobFeed.tsx`** (new):
- Paginated job cards from `GET /api/feed/jobs`; show match score badge if already scored
- "Set Alert" button → `POST /api/feed/alerts` with current resume_id and keywords

### Tests

```bash
pytest tests/test_job_matcher.py::test_stage1_distance_threshold -v
pytest tests/test_job_matcher.py::test_stage2_runs_max_10 -v
pytest tests/test_job_matcher.py::test_low_score_match_not_saved -v
pytest tests/test_job_matcher.py::test_matched_status_set_on_evaluation -v
```

---

# Phase 4 — LeetCode-Style Code Sandbox + Mock Interview Room

**Duration**: Days 19–26  
**Goal**: Ship the 3-pane interview room: Problem/Rubric + Monaco Editor with sandboxed code execution + LiveKit WebRTC room with Gemini Live voice AI.

---

## Task 4.1 — Sandboxed Code Execution API

### What & Why

Piston runs on modern Linux cgroup v2 Docker hosts and requires no authentication for the public API. Judge0 Cloud is the fallback. Both enforce their own CPU/memory limits; we add an application-level 3-second timeout on top.

### Files to Create

**`backend/services/code_runner.py`**
```python
import httpx, asyncio, logging
from typing import Optional
from dataclasses import dataclass
from backend.core.config import settings

LANGUAGE_MAP = {
    "python": {"language": "python", "version": "3.10.0"},
    "javascript": {"language": "javascript", "version": "18.15.0"},
    "java": {"language": "java", "version": "15.0.2"},
    "cpp": {"language": "c++", "version": "10.2.0"},
}

@dataclass
class ExecutionResult:
    stdout: str
    stderr: str
    exit_code: int
    runtime_ms: int
    timed_out: bool
    compile_error: Optional[str] = None

async def execute_code(
    language: str, source_code: str, stdin: str = "", timeout_ms: int = 3000
) -> ExecutionResult:
    lang_spec = LANGUAGE_MAP.get(language.lower())
    if not lang_spec:
        return ExecutionResult(stdout="", stderr=f"Unsupported language: {language}",
                               exit_code=1, runtime_ms=0, timed_out=False)
    payload = {
        "language": lang_spec["language"],
        "version": lang_spec["version"],
        "files": [{"name": "main", "content": source_code}],
        "stdin": stdin,
        "args": [],
        "compile_timeout": 10000,
        "run_timeout": timeout_ms,
        "run_memory_limit": 128000,
    }
    try:
        async with httpx.AsyncClient(timeout=timeout_ms / 1000 + 2) as client:
            r = await client.post(
                f"{settings.piston_api_url}/execute", json=payload
            )
            r.raise_for_status()
            data = r.json()
        run = data.get("run", {})
        return ExecutionResult(
            stdout=run.get("stdout", "")[:8000],
            stderr=run.get("stderr", "")[:2000],
            exit_code=run.get("code", 0),
            runtime_ms=int(run.get("time", 0) * 1000),
            timed_out=run.get("code") == 124,
        )
    except httpx.TimeoutException:
        return ExecutionResult(stdout="", stderr="", exit_code=124,
                               runtime_ms=timeout_ms, timed_out=True)
```

**`backend/api/coding.py`**
```python
from fastapi import APIRouter, Depends
from backend.core.security import get_current_user
from backend.services.code_runner import execute_code
from backend.services.db_service import db
from pydantic import BaseModel

router = APIRouter()

class RunRequest(BaseModel):
    language: str
    source_code: str
    stdin: str = ""
    test_cases: list = []

class SubmitRequest(BaseModel):
    session_id: str
    problem_id: str
    language: str
    source_code: str

@router.post("/api/code/run")
async def run_code(payload: RunRequest, current_user=Depends(get_current_user)):
    result = await execute_code(payload.language, payload.source_code, payload.stdin)
    return result.__dict__

@router.post("/api/code/submit")
async def submit_code(payload: SubmitRequest, current_user=Depends(get_current_user)):
    problem = await db.get_problem(payload.problem_id)
    hidden_tests = problem.get("hidden_tests", [])
    passed = 0
    for tc in hidden_tests:
        r = await execute_code(payload.language, payload.source_code, tc["input"])
        if r.stdout.strip() == tc["expected"].strip():
            passed += 1
    submission = await db.save_submission({
        "session_id": payload.session_id, "problem_id": payload.problem_id,
        "language": payload.language, "source_code": payload.source_code,
        "tests_passed": passed, "tests_total": len(hidden_tests),
    })
    return submission

@router.get("/api/problems")
async def list_problems(current_user=Depends(get_current_user)):
    return await db.list_problems()

@router.get("/api/problems/{problem_id}")
async def get_problem(problem_id: str, current_user=Depends(get_current_user)):
    p = await db.get_problem(problem_id)
    if not p:
        raise HTTPException(404, "Problem not found")
    return p
```

**`backend/data/problems_seed.json`** — 10 starter problems:
```json
[
  {
    "title": "Two Sum",
    "difficulty": "easy",
    "description": "Given an array of integers nums and an integer target, return indices of the two numbers such that they add up to target.",
    "starter_code": {"python": "def two_sum(nums, target):\n    pass", "javascript": "function twoSum(nums, target) {\n  // your code\n}"},
    "sample_tests": [{"input": "[2,7,11,15]\n9", "expected": "[0, 1]"}],
    "hidden_tests": [{"input": "[3,2,4]\n6", "expected": "[1, 2]"}, {"input": "[3,3]\n6", "expected": "[0, 1]"}],
    "tags": ["array", "hash-table"]
  }
]
```

### Files to Modify

**`backend/app.py`** — Import and register `coding.router`.

### New Environment Variables

```bash
PISTON_API_URL=https://emkc.org/api/v2/piston
# Optional Judge0 fallback:
# JUDGE0_API_KEY=your_judge0_key
```

### Tests

```bash
pytest tests/test_code_runner.py::test_python_hello_world -v
pytest tests/test_code_runner.py::test_infinite_loop_times_out_at_3s -v
pytest tests/test_code_runner.py::test_javascript_execution -v
pytest tests/test_code_runner.py::test_wrong_answer_exit_code -v
```

---

## Task 4.2 — LiveKit Room Management

### What & Why

LiveKit provides WebRTC room infrastructure. Each interview session gets a dedicated room. Two access tokens are generated — one for the user (browser client) and one for the AI agent (Python LiveKit Agents worker). Token expiry matches session duration.

### Files to Create

**`backend/services/livekit_service.py`**
```python
from livekit.api import LiveKitAPI, AccessToken, VideoGrants
from backend.core.config import settings
import uuid

async def create_room(session_id: str) -> str:
    room_name = f"interview-{session_id}"
    async with LiveKitAPI(settings.livekit_url, settings.livekit_api_key, settings.livekit_api_secret) as lk:
        await lk.room.create_room(name=room_name, empty_timeout=300, max_participants=3)
    return room_name

def generate_token(room_name: str, participant_identity: str, is_agent: bool = False) -> str:
    grants = VideoGrants(
        room_join=True, room=room_name,
        can_publish=True, can_subscribe=True,
        can_publish_data=True,
    )
    token = (
        AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
        .with_identity(participant_identity)
        .with_grants(grants)
        .to_jwt()
    )
    return token
```

**`backend/api/interviews.py`**
```python
from fastapi import APIRouter, Depends
from backend.core.security import get_current_user
from backend.services import livekit_service
from backend.services.db_service import db
from pydantic import BaseModel

router = APIRouter()

class CreateInterviewRequest(BaseModel):
    job_id: str
    resume_id: str
    problem_id: str

@router.post("/api/interviews")
async def create_interview(payload: CreateInterviewRequest, current_user=Depends(get_current_user)):
    session_id = str(uuid.uuid4())
    room_name = await livekit_service.create_room(session_id)
    user_token = livekit_service.generate_token(room_name, f"user-{current_user.user_id}")
    agent_token = livekit_service.generate_token(room_name, "ai-interviewer", is_agent=True)
    session = await db.create_interview_session({
        "id": session_id, "user_id": current_user.user_id,
        "job_id": payload.job_id, "resume_id": payload.resume_id,
        "problem_id": payload.problem_id, "room_name": room_name,
    })
    # Dispatch agent to join the room
    from backend.workers.celery_app import celery_app
    celery_app.send_task("backend.workers.livekit_agent.join_room",
                         args=[session_id, room_name, agent_token,
                               payload.resume_id, payload.job_id, payload.problem_id])
    return {"session": session, "user_token": user_token, "room_name": room_name,
            "livekit_url": settings.livekit_url}

@router.post("/api/interviews/{session_id}/end")
async def end_interview(session_id: str, current_user=Depends(get_current_user)):
    from backend.workers.scorecard_tasks import generate_scorecard_task
    await db.end_interview_session(session_id)
    generate_scorecard_task.delay(session_id)
    return {"status": "ended", "session_id": session_id}

@router.get("/api/interviews/{session_id}")
async def get_interview(session_id: str, current_user=Depends(get_current_user)):
    session = await db.get_interview_session(session_id)
    if not session:
        raise HTTPException(404, "Session not found")
    return session
```

**`backend/workers/livekit_agent.py`**
```python
"""
LiveKit Agents worker: AI interviewer that joins the interview room,
conducts voice conversation via Gemini Live, observes code via data channel,
and appends to the session transcript.
"""
import asyncio, json, logging
from livekit.agents import AutoSubscribe, JobContext, WorkerOptions, cli, llm
from livekit.agents.voice_assistant import VoiceAssistant
from livekit.plugins.google import LLM as GeminiLLM, STT as GeminiSTT, TTS as GeminiTTS
from backend.core.config import settings
from backend.services.db_service import db

SYSTEM_PROMPT_TEMPLATE = """You are a senior technical interviewer conducting a live coding interview.

Candidate Resume Summary:
{resume_summary}

Target Job: {job_title}
Known Gaps from Screening: {gaps}

Current Coding Problem: {problem_title}
Problem Description: {problem_description}

Interview Guidelines:
- Ask follow-up questions based on the candidate's spoken answers.
- When code is shared via the data channel, comment specifically on logic, edge cases,
  or time complexity — do not give the answer directly.
- Keep responses under 40 words to maintain conversational pace.
- When tests pass, congratulate briefly and probe deeper with a follow-up.
"""

async def entrypoint(ctx: JobContext):
    session_id = ctx.job.metadata  # passed when dispatching the agent task
    session = await db.get_interview_session(session_id)
    resume = await db.get_candidate(session["resume_id"])
    job = await db.get_job(session["job_id"])
    problem = await db.get_problem(session["problem_id"])

    system_prompt = SYSTEM_PROMPT_TEMPLATE.format(
        resume_summary=resume.get("summary", ""),
        job_title=job["title"] if job else "",
        gaps=resume.get("gaps", ""),
        problem_title=problem["title"] if problem else "",
        problem_description=problem.get("description", "")[:500] if problem else "",
    )

    assistant = VoiceAssistant(
        vad=silero.VAD.load(),
        stt=GeminiSTT(),
        llm=GeminiLLM(model="gemini-1.5-flash-live", api_key=settings.effective_api_key),
        tts=GeminiTTS(api_key=settings.effective_api_key),
        chat_ctx=llm.ChatContext().append(role="system", text=system_prompt),
    )

    @ctx.room.on("data_received")
    def on_data(data_packet):
        try:
            payload = json.loads(data_packet.data.decode())
            if payload.get("type") == "code_update":
                code = payload.get("code", "")[:2000]
                tests_passed = payload.get("tests_passed", 0)
                tests_total = payload.get("tests_total", 0)
                # Inject code state into next LLM turn
                assistant.chat_ctx.append(
                    role="user",
                    text=f"[Code Update] Tests: {tests_passed}/{tests_total}\n```\n{code}\n```"
                )
        except Exception as e:
            logging.warning(f"[Agent] Data channel parse error: {e}")

    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    assistant.start(ctx.room)
    await asyncio.sleep(2)
    await assistant.say("Hello! I've reviewed your resume and I'm ready to begin. Let's start with the problem on screen. Take a moment to read it, then walk me through your approach.")

if __name__ == "__main__":
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint))
```

### New Environment Variables

```bash
LIVEKIT_URL=wss://your-project.livekit.cloud
LIVEKIT_API_KEY=APIxxxxxxxx
LIVEKIT_API_SECRET=your_livekit_secret
```

### Dependencies

```
livekit>=0.11.0
livekit-agents>=0.8.0
livekit-plugins-google>=0.3.0
silero-vad>=5.0  # voice activity detection
```

### Tests

```bash
pytest tests/test_livekit_service.py::test_token_contains_correct_room -v
pytest tests/test_livekit_service.py::test_agent_token_has_publish_grant -v
pytest tests/test_interviews.py::test_create_session_returns_user_token -v
pytest tests/test_interviews.py::test_end_session_dispatches_scorecard_task -v
```

---

## Task 4.3 — 3-Pane Interview Room (Frontend)

### What & Why

The interview room is a full-screen three-panel layout. Code state is synced to the AI agent every 15 seconds and on every "Run" action via the LiveKit data channel.

### Files to Create

**`frontend/src/pages/interview/InterviewRoom.tsx`**

Three-column layout (flex, non-scrollable viewport):

*Left panel* — Problem statement from `GET /api/problems/{id}`:
- Problem title, difficulty badge, description in prose
- Sample I/O section
- Progressive hints (collapsed by default, expand on click)

*Centre panel* — Monaco Editor:
- Language switcher (`python` / `javascript` / `java` / `cpp`)
- `@monaco-editor/react` with `theme="vs-dark"`, `options={{ fontSize: 13, minimap: { enabled: false } }}`
- "▶ Run Sample Tests" button → `POST /api/code/run` → show test results inline
- "✓ Submit" button → `POST /api/code/submit` → show pass/fail count
- Code sync effect: `useEffect` with 15s interval and on every Run → `room.localParticipant.publishData(JSON.stringify({ type: "code_update", code, tests_passed, tests_total }))`
- "💬 Ask Interviewer" button → publishes `{ type: "ask_review", code }` to data channel

*Right panel* — LiveKit room:
- `@livekit/components-react` `<LiveKitRoom url={livekit_url} token={user_token} connect={true}>`
- `<AudioVisualizer />` waveform for AI agent audio
- Transcript scroll: subscribe to `RoomEvent.DataReceived` for `{ type: "transcript_chunk", text }` events from the agent
- Session timer (stopwatch)
- "End Interview" button → `POST /api/interviews/{id}/end` + navigate to Scorecard

**`frontend/src/pages/interview/Scorecard.tsx`**

Post-session scorecard page:
- Fetches `GET /api/interviews/{session_id}` → `final_scorecard_json`
- Radar chart across 5 dimensions: `problem_solving`, `code_quality`, `edge_case_handling`, `communication`, `overall`
- "Weak Topics to Study" card: list of `weak_topics` strings from scorecard
- "Full Transcript" accordion
- "View Full Evaluation" link back to candidate screening view

### Files to Modify

**`frontend/package.json`** — Add:
```json
"@monaco-editor/react": "^4.6.0",
"@livekit/components-react": "^2.2.0",
"@livekit/client": "^2.3.0",
"react-router-dom": "^6.23.0"
```

**`frontend/vite.config.js`** — Add:
```js
optimizeDeps: { include: ["@monaco-editor/react"] }
```

**`frontend/src/App.jsx`** — Add `interviewSessionId` URL param detection; render `<InterviewRoom />` or `<Scorecard />` when present. Add `react-router-dom` `<BrowserRouter>` wrapper as incremental step (or keep URL-param approach consistent with existing `shareToken` pattern to minimise App.jsx changes).

---

## Task 4.4 — Post-Session Scorecard Generation

### What & Why

When the session ends, Gemini Flash receives the full voice transcript, final submitted code, test results, and resume evaluation evidence to produce a structured 5-dimension scorecard.

### Files to Create

**`backend/services/scorecard_service.py`**
```python
import json, re, logging
from langchain_google_genai import ChatGoogleGenerativeAI
from backend.core.config import settings

SCORECARD_PROMPT = """You are a senior technical hiring manager.
Evaluate this mock interview session and produce a structured scorecard.

Candidate Resume Gaps: {gaps}
Job Title: {job_title}
Problem Solved: {problem_title}
Test Results: {tests_passed}/{tests_total} hidden tests passed
Final Code Submitted:
```
{final_code}
```
Voice Transcript:
{transcript}

Scoring rubric (1–10 each):
- problem_solving: Approach quality, algorithm choice, complexity awareness
- code_quality: Readability, naming, edge cases, bugs
- edge_case_handling: Did they handle empty inputs, overflows, etc.?
- communication: Explanation clarity, thinking aloud, response to hints
- overall: Holistic hiring recommendation

Also list 3–5 specific "weak_topics" the candidate should study before their next interview.

Respond with valid JSON only:
{{
  "problem_solving": 7, "code_quality": 6, "edge_case_handling": 5,
  "communication": 8, "overall": 7,
  "weak_topics": ["Dynamic programming", "Time complexity analysis"],
  "summary": "Strong communicator but struggled with optimal DP approach..."
}}"""

async def generate_interview_scorecard(session_id: str) -> dict:
    from backend.services.db_service import db
    session = await db.get_interview_session(session_id)
    if not session:
        return {}
    resume = await db.get_candidate(session.get("resume_id", ""))
    job = await db.get_job(session.get("job_id", ""))
    problem = await db.get_problem(session.get("problem_id", ""))
    submission = await db.get_latest_submission(session_id)

    transcript_text = "\n".join(
        f"[{t.get('role', 'unknown')}]: {t.get('text', '')}"
        for t in (session.get("transcript_json") or [])
    )[:6000]

    prompt = SCORECARD_PROMPT.format(
        gaps=resume.get("gaps", "") if resume else "",
        job_title=job["title"] if job else "Software Engineer",
        problem_title=problem["title"] if problem else "Coding Problem",
        tests_passed=submission.get("tests_passed", 0) if submission else 0,
        tests_total=submission.get("tests_total", 0) if submission else 0,
        final_code=(submission.get("source_code", "") if submission else "")[:3000],
        transcript=transcript_text,
    )
    llm = ChatGoogleGenerativeAI(
        model=settings.gemini_chat_model,
        google_api_key=settings.effective_api_key,
        max_output_tokens=600, temperature=0.1, timeout=25,
    )
    res = llm.invoke(prompt)
    raw = res.content if hasattr(res, "content") else str(res)
    raw = re.sub(r"^```(?:json)?\s*", "", raw.strip(), flags=re.MULTILINE)
    raw = re.sub(r"\s*```$", "", raw.strip(), flags=re.MULTILINE)
    scorecard = json.loads(raw)
    await db.save_scorecard(session_id, scorecard)
    return scorecard
```

**`backend/workers/scorecard_tasks.py`**
```python
import asyncio
from backend.workers.celery_app import celery_app
from backend.services.scorecard_service import generate_interview_scorecard

@celery_app.task
def generate_scorecard_task(session_id: str):
    asyncio.run(generate_interview_scorecard(session_id))
```

### Tests

```bash
pytest tests/test_scorecard.py::test_scorecard_has_all_five_dimensions -v
pytest tests/test_scorecard.py::test_scorecard_weak_topics_is_list -v
pytest tests/test_scorecard.py::test_scorecard_saved_to_session -v
```

---

# Phase 5 — Deployment

**Duration**: Days 27–30  
**Freemium billing task excluded per spec.**  
**Goal**: Ship the complete system to production with CI, Dockerized multi-service topology, and a verified end-to-end test run.

---

## Task 5.1 — Dockerized Multi-Service Topology

### docker-compose.yml (full rewrite)

```yaml
version: "3.9"

services:
  redis:
    image: redis:7-alpine
    ports: ["6379:6379"]
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 10s
      timeout: 5s
      retries: 5

  backend:
    build:
      context: .
      dockerfile: backend/Dockerfile
    ports: ["5000:5000"]
    env_file: .env
    depends_on:
      redis: { condition: service_healthy }
    healthcheck:
      test: ["CMD", "python", "-c",
             "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/api/health')"]
      interval: 15s
      timeout: 5s
      retries: 3

  worker-screening:
    build: { context: ., dockerfile: backend/Dockerfile }
    command: celery -A backend.workers.celery_app worker
             --queues=screening --loglevel=info --concurrency=4
    env_file: .env
    depends_on: [redis, backend]

  worker-ingestor:
    build: { context: ., dockerfile: backend/Dockerfile }
    command: celery -A backend.workers.celery_app worker
             --queues=ingest,matching --loglevel=info --concurrency=2
    env_file: .env
    depends_on: [redis, backend]

  beat:
    build: { context: ., dockerfile: backend/Dockerfile }
    command: celery -A backend.workers.celery_app beat --loglevel=info
    env_file: .env
    depends_on: [redis]

  worker-livekit-agent:
    build: { context: ., dockerfile: backend/Dockerfile }
    command: python backend/workers/livekit_agent.py start
    env_file: .env
    depends_on: [redis, backend]

  frontend:
    build:
      context: ./frontend
      dockerfile: Dockerfile
      args:
        VITE_API_URL: ${VITE_API_URL:-http://localhost:5000}
        VITE_SUPABASE_URL: ${VITE_SUPABASE_URL}
        VITE_SUPABASE_ANON_KEY: ${VITE_SUPABASE_ANON_KEY}
        VITE_LIVEKIT_URL: ${VITE_LIVEKIT_URL}
    ports: ["5173:80"]
    depends_on:
      backend: { condition: service_healthy }
```

### Files to Modify

**`backend/Dockerfile`** — Multi-stage + non-root user:
```dockerfile
FROM python:3.12-slim AS builder
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

FROM python:3.12-slim AS runner
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd -m -u 1001 appuser
WORKDIR /app
COPY --from=builder /install /usr/local
COPY backend/ ./backend/
COPY bot/ ./bot/
RUN mkdir -p /app/data && chown -R appuser:appuser /app
USER appuser
EXPOSE 5000
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/api/health')" || exit 1
CMD ["uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "5000", "--workers", "2"]
```

**`frontend/Dockerfile`** — Add build args:
```dockerfile
ARG VITE_API_URL VITE_SUPABASE_URL VITE_SUPABASE_ANON_KEY VITE_LIVEKIT_URL
ENV VITE_API_URL=$VITE_API_URL \
    VITE_SUPABASE_URL=$VITE_SUPABASE_URL \
    VITE_SUPABASE_ANON_KEY=$VITE_SUPABASE_ANON_KEY \
    VITE_LIVEKIT_URL=$VITE_LIVEKIT_URL
```

---

## Task 5.2 — AWS Deployment (ECS Fargate + ECR + ElastiCache)

Use AWS when you need enterprise-grade SLA, VPC isolation, or the Upstash Redis free tier is insufficient.

### Infrastructure Components

**ECR** — One repository per image: `talentscan/backend`, `talentscan/frontend`

**ECS Fargate Task Definitions** — One definition per service:

| Service | CPU | Memory | Image |
|---|---|---|---|
| `backend` | 512 | 1024 MB | `talentscan/backend:latest` |
| `worker-screening` | 1024 | 2048 MB | `talentscan/backend:latest` |
| `worker-ingestor` | 512 | 1024 MB | `talentscan/backend:latest` |
| `beat` | 256 | 512 MB | `talentscan/backend:latest` |
| `worker-livekit-agent` | 512 | 1024 MB | `talentscan/backend:latest` |

Each task definition overrides `CMD` with the appropriate Celery/uvicorn command.

**ElastiCache (Redis)** — `cache.t3.micro` in the same VPC as ECS. Endpoint replaces `REDIS_URL`.

**Application Load Balancer** — Routes `/api/*` to the backend ECS service on port 5000.

**S3 + CloudFront** — Host the Vite `dist/` build; `VITE_API_URL` points to the ALB DNS.

**AWS Secrets Manager** — Store: `SUPABASE_SERVICE_ROLE_KEY`, `GEMINI_API_KEY`, `LIVEKIT_API_SECRET`, `JSEARCH_API_KEY`. Reference from ECS task definitions as `valueFrom`.

**SES** — Send job alert notification emails from `backend/workers/matching_tasks.py` when new matches are found.

### Infrastructure-as-Code (Minimal)

**`infrastructure/ecs_task_backend.json`** — ECS task definition JSON for the backend service, referencing ECR image and Secrets Manager ARNs.

**`infrastructure/deploy.sh`**:
```bash
#!/bin/bash
set -e
AWS_REGION=ap-south-1
ECR_REGISTRY=<account>.dkr.ecr.$AWS_REGION.amazonaws.com

# Build and push
aws ecr get-login-password --region $AWS_REGION | \
  docker login --username AWS --password-stdin $ECR_REGISTRY

docker build -t $ECR_REGISTRY/talentscan/backend:latest .
docker push $ECR_REGISTRY/talentscan/backend:latest

# Update ECS services (force new deployment)
for svc in backend worker-screening worker-ingestor beat worker-livekit-agent; do
  aws ecs update-service --cluster talentscan --service $svc --force-new-deployment
done

# Build and sync frontend to S3
cd frontend && npm run build
aws s3 sync dist/ s3://talentscan-frontend/ --delete
aws cloudfront create-invalidation --distribution-id $CF_DIST_ID --paths "/*"
```

---

## Task 5.3 — CI/CD Pipeline

### Files to Create

**`.github/workflows/ci.yml`**
```yaml
name: CI

on:
  push:
    branches: [main]
  pull_request:
    branches: [main]

jobs:
  backend-test:
    runs-on: ubuntu-latest
    services:
      postgres:
        image: pgvector/pgvector:pg16
        env:
          POSTGRES_PASSWORD: test
          POSTGRES_DB: talentscan_test
        ports: ["5432:5432"]
      redis:
        image: redis:7-alpine
        ports: ["6379:6379"]
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.12" }
      - run: pip install -r requirements.txt
      - run: pytest tests/ -v --tb=short
        env:
          DATABASE_URL: postgresql+asyncpg://postgres:test@localhost:5432/talentscan_test
          REDIS_URL: redis://localhost:6379/0
          GOOGLE_API_KEY: ${{ secrets.GOOGLE_API_KEY }}
          SUPABASE_URL: ${{ secrets.SUPABASE_URL }}
          SUPABASE_SERVICE_ROLE_KEY: ${{ secrets.SUPABASE_SERVICE_ROLE_KEY }}

  frontend-build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with: { node-version: "20" }
      - run: cd frontend && npm ci
      - run: cd frontend && npm run lint
      - run: cd frontend && npm run build

  docker-build:
    runs-on: ubuntu-latest
    needs: [backend-test, frontend-build]
    if: github.ref == 'refs/heads/main'
    steps:
      - uses: actions/checkout@v4
      - uses: aws-actions/configure-aws-credentials@v4
        with:
          aws-access-key-id: ${{ secrets.AWS_ACCESS_KEY_ID }}
          aws-secret-access-key: ${{ secrets.AWS_SECRET_ACCESS_KEY }}
          aws-region: ap-south-1
      - run: bash infrastructure/deploy.sh
```

---

## Task 5.4 — End-to-End Verification Checklist

Run these in order after deployment.

```bash
# 1. Health check
curl https://api.yourdomain.com/api/health
# Expected: {"status": "healthy", "version": "3.0.0"}

# 2. Cross-tenant isolation
pytest tests/test_auth.py::test_cross_org_job_access_blocked -v

# 3. Bulk upload + async screening SSE
# - Upload 25 PDFs via UI
# - Trigger screen
# - Verify all 25 SSE progress events arrive in BulkUploadModal
pytest tests/test_celery.py::test_all_candidates_receive_sse_event -v

# 4. Infinite loop timeout
pytest tests/test_code_runner.py::test_infinite_loop_times_out_at_3s -v

# 5. PDF injection strip
pytest tests/test_pdf_sanitizer.py::test_null_bytes_stripped -v

# 6. pgvector page citation preservation
pytest tests/test_vector_service.py::test_upsert_stores_correct_page_numbers -v

# 7. Full end-to-end journey (manual):
# a. Register with Google OAuth
# b. Create job workspace, paste JD
# c. Upload 3 resumes → verify async screening completes with SSE progress
# d. Open CandidateDrawer → verify evidence quotes with page numbers
# e. Switch to Candidate/Student mode → upload own resume vs job
# f. Click "Rewrite Bullet" on a missing requirement → verify no hallucinated tools
# g. Click "Generate Outreach" → verify references actual resume evidence
# h. Set job alert → wait for or trigger ingest → verify match appears in feed
# i. Create interview session → join LiveKit room → speak to AI → run code → submit
# j. Click "End Interview" → navigate to Scorecard → verify 5 dimensions present
```

---

## Full Dependency List

### Backend `requirements.txt` (final state)

```
# Core
fastapi>=0.115.0
uvicorn[standard]>=0.30.0
python-multipart>=0.0.9
python-dotenv>=1.0.0
pydantic-settings>=2.2.0

# LLM & Embeddings
langchain>=0.2.0
langchain-google-genai>=1.0.0
langchain-community>=0.2.0

# Database (Supabase + pgvector)
supabase>=2.4.0
asyncpg>=0.29.0
pgvector>=0.3.2

# Auth
python-jose[cryptography]>=3.3.0
httpx>=0.27.0

# PDF
pymupdf>=1.24.0

# Async workers
celery>=5.4.0
redis>=5.0.0

# Job ingestion
python-jobspy>=0.1.0

# LiveKit
livekit>=0.11.0
livekit-agents>=0.8.0
livekit-plugins-google>=0.3.0

# Removed: chromadb, langchain-chroma, langchain-text-splitters
```

### Frontend `package.json` additions (final state)

```json
"dependencies": {
  "@supabase/supabase-js": "^2.43.0",
  "@monaco-editor/react": "^4.6.0",
  "@livekit/components-react": "^2.2.0",
  "@livekit/client": "^2.3.0",
  "react-router-dom": "^6.23.0",
  "axios": "^1.12.0",
  "lucide-react": "^1.73.0",
  "react": "^18.3.1",
  "react-dom": "^18.3.1",
  "react-markdown": "^10.1.0"
}
```

---

## Environment Variables Reference (Complete)

```bash
# ── Gemini ────────────────────────────────────────────────────
GOOGLE_API_KEY=your_key_here
GEMINI_CHAT_MODEL=gemini-1.5-flash
GEMINI_EMBEDDING_MODEL=models/gemini-embedding-001

# ── Supabase ──────────────────────────────────────────────────
SUPABASE_URL=https://xxxx.supabase.co
SUPABASE_ANON_KEY=eyJ...
SUPABASE_SERVICE_ROLE_KEY=eyJ...
SUPABASE_STORAGE_BUCKET=resumes-pdf
DATABASE_URL=postgresql+asyncpg://postgres:pw@db.xxxx.supabase.co:5432/postgres

# ── Redis / Celery ────────────────────────────────────────────
REDIS_URL=redis://localhost:6379/0
# AWS: redis://your-elasticache-endpoint:6379
# Upstash: rediss://default:token@endpoint.upstash.io:6380

# ── App ───────────────────────────────────────────────────────
ALLOWED_ORIGINS=http://localhost:5173,https://yourdomain.com
MAX_UPLOAD_SIZE_BYTES=15728640
RATE_LIMIT_PER_MINUTE=120
PORT=5000

# ── GitHub ───────────────────────────────────────────────────
GITHUB_PAT=ghp_...

# ── LiveKit ──────────────────────────────────────────────────
LIVEKIT_URL=wss://your-project.livekit.cloud
LIVEKIT_API_KEY=APIxxxxxxxx
LIVEKIT_API_SECRET=your_secret

# ── Code Runner ───────────────────────────────────────────────
PISTON_API_URL=https://emkc.org/api/v2/piston

# ── Job Ingestion ─────────────────────────────────────────────
JSEARCH_API_KEY=your_rapidapi_key

# ── AWS (if using ECS) ────────────────────────────────────────
AWS_ACCESS_KEY_ID=...
AWS_SECRET_ACCESS_KEY=...
AWS_REGION=ap-south-1
ECR_REGISTRY=<account>.dkr.ecr.ap-south-1.amazonaws.com

# ── Frontend (Vite build args) ────────────────────────────────
VITE_API_URL=https://api.yourdomain.com
VITE_SUPABASE_URL=https://xxxx.supabase.co
VITE_SUPABASE_ANON_KEY=eyJ...
VITE_LIVEKIT_URL=wss://your-project.livekit.cloud
```

---

## Implementation Order Summary

| Task | Phase | Days | Blocks |
|---|---|---|---|
| 1.1 Config centralisation + model fix | P1 | 1 | Nothing — do first |
| 1.2 Postgres schema + Supabase bootstrap | P1 | 1 | 1.3, 1.5, all phases |
| 1.3 Supabase client + async DB layer | P1 | 2 | 1.4, 1.5, all phases |
| 1.4 JWT auth middleware | P1 | 2 | All write routes |
| 1.5 Supabase Storage + PDF sanitizer | P1 | 3 | Upload route |
| 1.6 pgvector replaces ChromaDB | P1 | 4–5 | RAG query path |
| 2.1 Celery + Redis worker | P2 | 6–7 | 2.2, 3.x workers |
| 2.2 GitHub verification | P2 | 8 | None |
| 2.3 Hiring Manager Packet | P2 | 8–9 | None |
| 2.4 Bullet Rewriter + Outreach | P2 | 10–11 | None |
| 3.1 Job collector + ingestor | P3 | 13–14 | 3.2 |
| 3.2 Two-stage matcher | P3 | 15–17 | 3.1 |
| 4.1 Code runner API + problem bank | P4 | 19–20 | 4.2, 4.3 |
| 4.2 LiveKit room management | P4 | 21–22 | 4.3 |
| 4.3 3-pane interview room (frontend) | P4 | 22–24 | 4.4 |
| 4.4 Scorecard generation | P4 | 25–26 | 4.3 |
| 5.1 Docker topology | P5 | 27 | 5.2, 5.3 |
| 5.2 AWS ECS deploy | P5 | 27–28 | 5.3 |
| 5.3 CI/CD pipeline | P5 | 29 | None |
| 5.4 E2E verification | P5 | 30 | All above |
```

---

That is the complete content for `impl_plan.md`. It is grounded in every actual file in this repository. Ready to approve?

> Once you confirm, I'll call `switch_to_execution` and the execution agent will write this plan to `impl_plan.md` and begin working through the tasks.