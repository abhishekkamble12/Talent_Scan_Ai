# ◈ TalentScan AI — Job-Centric Candidate Intelligence & Auditable Screening

> AI resume screening and recruitment decision platform built with **FastAPI**, **SQLite**, **Retrieval-Augmented Generation (RAG)**, **ChromaDB**, and **Google Gemini Flash**.

---

## Workflow

```
Create Job → Upload Resumes → Auto-Screen → Ranked Shortlist
   → Candidate Detail (Evidence Citations) → Compare Matrix → Decide → Export
                         ↘ Scoped AI Copilot
```

**Job-centric workspaces** with editable Must-Have / Nice-to-Have criteria chips. Automated screening runs on upload and yields auditable structured scoring with page and quote citations. Persisted candidate status (Shortlisted, Maybe, Rejected) and notes in SQLite. Side-by-side comparison matrix with differences-only toggle.

---

## Features

Paste a Job Description to automatically extract editable Must-Have (75% weight) and Nice-to-Have (25% weight) criteria chips. Reorder, change categories, or add custom criteria.

Upload PDF resumes; screening executes automatically via SSE streaming. Yields a Ranked Candidate Table with SVG Score Rings (green ≥75, amber 50-74, red <50), must-haves met ratios, and concise gap summaries (e.g., *"No K8s, AWS"*).

Click any candidate row to open an in-depth review drawer. Verbatim resume quotes with exact page number citations (`"Built FastAPI microservices..." p.1`). Automated detection of risk flags (e.g. timeline gaps > 6 months). Generates 3 customized technical interview questions targeted to probe the candidate's gaps. One-click decisions: `[Shortlist]`, `[Maybe]`, `[Reject]` with auto-saving recruiter notes.

Select 2–4 candidates to compare in a side-by-side grid of requirements vs. candidate evidence. "Differences only" toggle highlights key differentiators.

Toggle between standard Table view and an interactive Kanban board (`New` → `Maybe` → `Shortlisted` → `Rejected`).

Single-click toggle to mask candidate names, files, and degrees for unbiased technical review.

Vector retrieval latencies, token costs, similarity distributions, and automated LLM-as-a-judge quality ratings.

Download complete ranked candidate evaluations and gap summaries as CSV reports.

---

## Architecture

```
User / Recruiter
      │
      ▼
┌──────────────────────────────────────────────────────────┐
│             React + Vite Frontend (Port 5173)            │
│  - Active Job Switcher & Workspace Tabs                  │
│  - Table & Kanban Pipeline Views                         │
│  - Right-Side Auditable Evidence Drawer                  │
│  - Side-by-Side Comparison Matrix                        │
│  - Scoped AI Recruiter Copilot                           │
└────────────────────────────┬─────────────────────────────┘
                             │ REST & SSE Streams
                             ▼
┌──────────────────────────────────────────────────────────┐
│              FastAPI Backend API (Port 5000)             │
│  - /api/jobs               : Create & manage workspaces  │
│  - /api/jobs/{id}/screen   : SSE auto-scoring pipeline   │
│  - /api/jobs/{id}/compare  : Side-by-side matrix         │
│  - /api/candidates/{id}    : Detail, evidence & status   │
│  - /api/jobs/{id}/export   : CSV report download         │
│  - /api/load-sample        : 1-click demo data seeder    │
└──────────────┬────────────────────────────┬──────────────┘
               │                            │
               ▼                            ▼
┌─────────────────────────────┐ ┌──────────────────────────┐
│     SQLite Database         │ │    ChromaDB Vector Store │
│  - jobs                     │ │    - PDF chunks & text   │
│  - requirements             │ │    - Gemini Embeddings   │
│  - candidates & fit scores  │ └──────────────────────────┘
│  - auditable scores table   │
└─────────────────────────────┘
```

---

## Quickstart Guide

### 1. Prerequisites
- **Python 3.10+**
- **Node.js 18+** & npm
- **Google Gemini API Key** (Free tier available at [Google AI Studio](https://aistudio.google.com/))

### 2. Configuration
Create or configure your `.env` file in the root directory:
```env
GOOGLE_API_KEY=your_gemini_api_key_here
PORT=5000
```

### 3. Run the Project
**Option A — Single-Command Demo Script:**
```bat
start_project.bat
```

**Option B — Manual Startup:**
- **Terminal 1 (Backend - FastAPI)**:
  ```bash
  python backend/app.py
  ```
  *(Interactive API docs available at **http://localhost:5000/docs**)*
- **Terminal 2 (Frontend)**:
  ```bash
  cd frontend
  npm run dev
  ```

Open your browser at **http://localhost:5173**.

---

## Demo Walkthrough

Click the "1-Click Demo Seed" button in the left sidebar or top bar. Creates a *Full Stack Software Engineer* job workspace, populates 6 candidate resumes, and auto-screens them.

Inspect the candidate fit scores (green/amber/red score rings), must-haves met (`6/7 ✓✓✓✓✓✓✗`), and identified gaps.

Click on top candidate *A. Sharma* to review the 2-line AI summary, exact quote citations with PDF page numbers, and suggested interview questions. Click `[Shortlist]` and add recruiter notes.

Check 2-3 candidate rows and click `[Compare Matrix]` for a side-by-side verdict grid.

Click `[Blind Mode]` in the filter bar to see names masked for unbiased evaluation.

---

## Testing

Run backend unit and integration tests:
```bash
python -m pytest tests/test_redesign_api.py -v
```

---

## License
This project is licensed under the MIT License.
