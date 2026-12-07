# TalentScan AI — Multi-Tenant AI Recruiting & Live Coding Interview Platform

TalentScan AI is a full-stack, multi-tenant recruiting and candidate-prep platform combining **page-cited pgvector RAG**, **asynchronous Celery/Redis screening with SSE streaming**, **two-stage vector + LLM job matching**, **sandboxed code execution (Piston)**, and a **3-pane LiveKit WebRTC mock interview room** with automated 5-dimension scorecards.

---

## Live Deployment (AWS `ap-south-1`)

- **Frontend (S3 Static Website):** `http://talentscan-frontend-prod-989200478098.s3-website.ap-south-1.amazonaws.com`
- **Backend API (ECS Fargate + ALB):** `http://talent-Backe-FWpsL5JsFPNT-819730263.ap-south-1.elb.amazonaws.com` (`/api/health`)

---

## Architecture

```text
React + Vite (S3 / Amplify)
        │  HTTPS / SSE / WebRTC
        ▼
AWS ALB ──▶ FastAPI Backend (ECS Fargate, multi-tenant JWT + RLS)
                ├──▶ Supabase PostgreSQL + pgvector (HNSW cosine RAG)
                ├──▶ Redis + Celery Workers (screening, ingest, matching, scorecard)
                ├──▶ Piston Code Runner (sandboxed Python/JS/Java/C++ with 3s timeout)
                └──▶ LiveKit WebRTC + Gemini Live Voice AI Interviewer
```

---

## Key Engineering Highlights

- **Multi-Tenancy & Security:** Supabase JWT verification, `org_id` row-level isolation across all queries/vectors, PDF injection sanitization (null bytes, zero-width & bidi overrides), and recruiter-note stripping on public Hiring Manager Packets.
- **Async Screening & Dual-Mode Core:** Celery + Redis workers with real-time Server-Sent Events (SSE) progress, GitHub portfolio verification, grounded resume bullet rewriting, and evidence-backed outreach drafting.
- **Two-Stage Cost-Controlled Job Matching:** `pgvector` cosine pre-filter (`COSINE_THRESHOLD = 0.32`) followed by Gemini deep scoring capped at the top 10 candidates per cycle.
- **3-Pane Mock Interview Room:** Problem statement + progressive hints, code editor with Piston execution, LiveKit voice AI interviewer, and automated 5-dimension post-session scorecard.
- **CI/CD & Infrastructure:** Docker Compose multi-service topology, AWS CloudFormation (`infrastructure/cloudformation.yaml`), ECS Fargate + ECR + S3 deploy script, and GitHub Actions CI.

---

## Offline RAG & Matching Evaluation (`evals/`)

Run the golden-dataset benchmark:

```bash
python evals/run_evals.py
```

| Threshold | Precision | Recall | F1 | Faithfulness | Est. Cost / 1k Resumes |
|---|---:|---:|---:|---:|---:|
| `0.20` | 1.00 | 1.00 | **1.00** | 1.00 | \$0.27 |
| `0.30` | 1.00 | 0.83 | 0.91 | 1.00 | \$0.27 |
| `0.45` | 1.00 | 0.50 | 0.67 | 1.00 | \$0.27 |

---

## Quick Start (Local)

1. **Copy environment config:**
   ```bash
   cp .env.example .env
   ```
2. **Run backend tests (offline test doubles enabled by default):**
   ```bash
   python -m pytest tests/ -v --tb=short
   ```
3. **Run frontend:**
   ```bash
   cd frontend && npm install && npm run dev
   ```
4. **Or start the full stack with Docker Compose:**
   ```bash
   docker compose up --build
   ```
