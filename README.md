# AutoGrade Classroom — Intelligent Notebook Grading System

An intelligent, full-stack assignment management and automated evaluation system for Jupyter Notebooks (`.ipynb`), designed for educators, teaching assistants, and students.

AutoGrade Classroom combines Google Classroom-style course management with AI-powered grading (Google Gemini), dual-engine code plagiarism detection, real-time evaluation dashboards, and teacher review workflows.

---

## Key Features

### 1. Classroom & Assignment Management
* **Google Classroom-Style Hub:** Create classes, generate unique class codes, invite co-teachers, and manage enrolled students.
* **Student Self-Enrollment:** Students can join any class instantly using its class code.
* **Allowed File Types:** Each assignment stores which extensions it accepts (`.ipynb`, `.py`, `.java`, `.cpp`, `.c`, `.js`, `.html`; default `.ipynb`). Teachers tick them (at least one) when publishing or editing an assignment. Students see the allowed types, the file picker is limited to them, and the browser rejects other files with the same message as the server before anything is sent.
* **Submission Uploads & Downloads:** Both upload APIs (student, and teacher on behalf of a student) check the extension (case-insensitive) against the assignment's types and reject empty files, files containing null bytes, and `.ipynb` files that are not valid JSON. Size limits are `MAX_UPLOAD_MB_NOTEBOOK` (default 10) for `.ipynb` and `MAX_UPLOAD_MB_SOURCE` (default 1) for everything else. Source files need not be UTF-8. Single and ZIP downloads keep the original filename and extension; `.html` and `.js` are always sent as `text/plain` attachments. The Cloudinary copy is optional: if it fails, the file is kept on local disk only, which on hosts with temporary disks means it is lost at the next redeploy.
* **ZIP Filename:** The ZIP is named from the ASCII letters and digits of the assignment title, or `assignment_<id>` when it has none (for example a Hindi title).
* **Rich Assignments:** Publish assignments with lab handout attachments (PDFs/docs), submission deadlines, private LLM prompts, academic marking rubrics, and custom cheating/plagiarism policies.
* **Assignment Deletion & Management:** Teachers and co-teachers can safely delete assignments with interactive confirmation dialogs, automatically cascading the removal of all student notebook submissions, evaluations, and uploaded cloud/local files.
* **Handout Storage:** Automated Cloudinary cloud storage integration with local storage fallback.

### 2. Intelligent AI Grading Engine
* **Google Gemini Integration (100% Free Tier Supported):** Powered by Gemini 2.0 Flash / 1.5 Flash with native JSON structured output (`GeminiGradeSchema`) for consistent marks and reasoning.
* **Multi-Model Reliability:** Automatic model rotation and graceful failover across Google Gemini models (Gemini 2.5 Flash / 3.8 Flash / Flash Latest).
* **Rate-Limit Pacing & Rotation:** Automatic request pacing (15 RPM) and multi-key fallback handling to maximize throughput within free-tier quotas.
* **Token-Efficient Preprocessor:** Cleans ANSI codes, strips excessive outputs, and truncates large payloads before prompt injection (~43%+ token savings).
* **LangGraph Orchestration:** 7-node grading pipeline that coordinates preprocessing, plagiarism scanning, LLM evaluation, and database persistence.
* **Source File Grading:** A `.py`, `.java`, `.cpp`, `.c`, `.js` or `.html` submission is read as a single code cell (UTF-8, falling back to Latin-1) and cut to `MAX_SOURCE_CHARS` characters (default 60000), with a notice in the prompt when cut. The prompt names the language and tells the model there is no execution output to expect. Batch grading (which can mix these with notebooks) and single "Recheck" both handle them.
* **Strict Teacher Control:** **No unauthorized automatic grading.** Grading is strictly manual—it only runs when an instructor clicks **"Grade Pending"** or **"Recheck All"**.

### 3. Dual-Engine Plagiarism Detection
Only submissions of the **same file type** within one assignment are compared. `.html` files are never compared. No LLM is involved in detection.

| Files | How they are compared | Threshold | Effect of a flag |
|---|---|---|---|
| `.ipynb` | Cell by cell: token and AST n-grams | 0.75 | Partner details go into the grading prompt and copy cases are awarded 0 |
| `.py` | Whole file as one cell: token and AST n-grams | `SIMILARITY_THRESHOLD_SOURCE` (0.85) | Advisory |
| `.java`, `.cpp`, `.c`, `.js` | Whole file: n-grams of normalized tokens (comments and C/C++ preprocessor lines dropped, literals and identifiers replaced; keywords and common standard names kept) | `SIMILARITY_THRESHOLD_SOURCE` (0.85) | Advisory |

**Advisory flags** mark the submission as flagged and name the partner student and percentage in the flag reason, for the teacher to review. Marks are not changed, and the grading model is told nothing about the match. The model cannot flag a source file on its own. Source files with fewer than 40 normalized tokens are not compared.

Limits to keep in mind:
* A batch run compares only the submissions it is grading (pending or errored). A late upload is not compared with already graded work; use **"Recheck All"** for that.
* Single **"Recheck"** does not run similarity, so it clears an existing flag.
* A shared starter template that makes up most of each file can still push two different solutions over the threshold.


* **AST Structural Analysis (Python):** Compares Abstract Syntax Trees across student code to catch renamed variables, altered comments, and reordered operations.
* **Token N-Gram Jaccard Similarity:** Detects lexical copying and logic replication across notebook cells.
* **Similarity Inspector:** Visual breakdown of flagged pairs with matched code cell side-by-side inspection for manual TA review.

### 4. Teacher Evaluation & Review Dashboard
* **Real-Time Grading Table:** Filter students by status (`Graded`, `Pending`, `Flagged`, `No Submission`) and search by name, student ID, or email.
* **Teacher Assignment Upload (On Behalf of Student):** Teachers can upload or replace a file (of the assignment's allowed types) for any student directly inside the "Edit" modal to accept late or offline submissions without reopening the assignment deadline. Uploading changes the student's status to `Pending` and enables single "Recheck" and batch "Recheck All" grading.
* **Manual Overrides & Audit Trail:** Teachers can manually adjust marks, edit AI reasoning, or toggle copy flags with timestamps and teacher ID logging.
* **Live Recheck System:** Single-student re-evaluation or batch **"Recheck All"** using updated rubrics and prompts.
* **Publish/Unpublish Workflow:** Grades and AI feedback remain completely private until the teacher reviews and publishes them to students.
* **Bulk Exports:**
  * Download all submitted files in a single `.zip` archive, or one at a time from the table, which shows each file's name and type (`original_filename` and `file_type` in the admin grades API).
  * Export student grades, submission timestamps, and AI feedback to Excel `.csv`.

### 5. Student Portal
* **Clean Student Workspace:** View enrolled classes, deadlines, and assignment handouts.
* **File Turn-In:** Upload one file of an allowed type; the name of the current submission is shown.
* **Resubmission Window:** Replace turned-in files at any time before the deadline.
* **Private Feedback View:** View scores, rubric breakdown, and AI feedback once published by the instructor.

### 6. Modern Glassmorphic UI
* Fast, reactive SPA built with React 18 and Vite.
* Sleek dark and light themes with automatic system synchronization and persistent toggle.

---

## Tech Stack

| Layer | Technologies |
|---|---|
| **Backend Framework** | Python 3.13, FastAPI, Uvicorn |
| **Database & ORM** | PostgreSQL 16 (Local Docker or Serverless Neon PostgreSQL), SQLAlchemy 2.0 (Async), Asyncpg, Alembic |
| **AI / LLM** | Google Gemini SDK (`google-genai`), LangGraph |
| **Notebook Parsing** | `nbformat`, AST parser |
| **Cloud Storage** | Cloudinary API |
| **Frontend** | React 18, Vite 5, Lucide Icons, Vanilla CSS Glassmorphism |
| **Package Managers** | `uv` (Python), `npm` (Node.js) |

---

## Project Structure

```
Notebook_Grading_System/
├── backend/
│   ├── app/
│   │   ├── config.py             # App configuration & environment settings
│   │   ├── database.py           # Async SQLAlchemy engine & session maker
│   │   ├── models.py             # Database models (User, Class, Assignment, Submission, Grade)
│   │   ├── schemas.py            # Pydantic schemas (Request/Response DTOs)
│   │   ├── auth.py               # Password hashing, JWT token handling, RBAC
│   │   ├── grading.py            # Google Gemini LLM grading engine
│   │   ├── pipeline.py           # LangGraph evaluation pipeline
│   │   ├── similarity.py         # AST & N-gram plagiarism detection
│   │   ├── source_tokenizer.py   # Java, C++, C & JavaScript tokens for similarity
│   │   ├── submission_processing.py # Picks the reader for each file type
│   │   ├── uploads.py            # Upload validation & download names
│   │   ├── notebook_processing.py# Token-efficient notebook preprocessing
│   │   ├── email_service.py      # Notification service (SMTP / Resend / Brevo)
│   │   └── main.py               # FastAPI application routes and handlers
│   ├── alembic/                  # Database migration scripts
│   ├── uploads/                  # Local storage fallback directory
│   └── pyproject.toml            # Backend dependencies
├── frontend/
│   ├── src/
│   │   ├── api.js                # Centralized API client with JWT interceptors
│   │   ├── fileTypes.js          # Allowed submission types & browser-side check
│   │   ├── components/           # UI Modals, Navbar, Toast, Spinners
│   │   ├── pages/
│   │   │   ├── LoginPage.jsx     # Authentication with Quick-Fill demo buttons
│   │   │   ├── ClassroomPage.jsx # Class cards, create/join class modal
│   │   │   ├── ClassDetailPage.jsx # Classwork, Evaluation table, People tabs
│   │   │   ├── AdminDashboard.jsx# Global TA evaluation dashboard
│   │   │   └── StudentPortal.jsx # Student assignment view
│   │   └── index.css             # Glassmorphic design system (Dark & Light)
│   └── package.json              # Frontend dependencies
├── docker-compose.yml            # PostgreSQL container for local dev
└── README.md                     # Project documentation (this file)
```

---

## Quick Start Guide

### 1. Prerequisites
* **Python**: 3.11+ (Python 3.13 recommended)
* **Node.js**: 20+
* **Package Manager**: `uv` for Python (`pip install uv`)
* **Database**: Docker Desktop (for local PostgreSQL) OR a free [Neon Serverless PostgreSQL](https://neon.tech/) account.

---

### 2. Environment Configuration

Create a `.env` file in the project root:

```env
# ── Database ──────────────────────────────────────────────────────────────────
# Local Docker:
DATABASE_URL=postgresql+asyncpg://grader:grader_password@localhost:5432/notebook_grader
# Or Neon Serverless PostgreSQL:
# DATABASE_URL=postgresql+asyncpg://<user>:<password>@<host>/<dbname>?ssl=require

# ── LLM Settings ─────────────────────────────────────────────────────────────
LLM_PROVIDER=gemini
GEMINI_API_KEY=AIzaSy...your-gemini-key-from-aistudio...
GEMINI_MODEL=gemini-2.0-flash

# ── Auth & Security ──────────────────────────────────────────────────────────
SECRET_KEY=generate-a-secure-random-secret-key-here
ACCESS_TOKEN_EXPIRE_MINUTES=1440

# ── Cloudinary Storage (Optional - falls back to local uploads) ───────────────
CLOUDINARY_CLOUD_NAME=your_cloud_name
CLOUDINARY_API_KEY=your_cloudinary_key
CLOUDINARY_API_SECRET=your_cloudinary_secret

# ── App Settings ─────────────────────────────────────────────────────────────
ENVIRONMENT=development
UPLOAD_DIR=./uploads
# Submission size limits in MB (.ipynb, and all other file types)
MAX_UPLOAD_MB_NOTEBOOK=10
MAX_UPLOAD_MB_SOURCE=1
# Characters of a source file sent to the grader
MAX_SOURCE_CHARS=60000
# Copy detection threshold (0-1) for source files; flags are advisory
SIMILARITY_THRESHOLD_SOURCE=0.85
```

> **How to get a Free Gemini API Key:**
> 1. Visit [Google AI Studio](https://aistudio.google.com/).
> 2. Click **"Get API key"** -> **"Create API key"** (no credit card required).
> 3. Paste the key into `GEMINI_API_KEY` in `.env`.

---

### 3. Database Setup

#### Option A: Local PostgreSQL (Docker)
```bash
docker compose up -d
```

#### Option B: Cloud Database (Neon / Render)
Simply paste your database connection string into `DATABASE_URL` in `.env` (using `postgresql+asyncpg://...`).

Run Alembic migrations on an empty database, before the backend first starts:
```bash
cd backend
uv run alembic upgrade head
```

| Revision | Purpose |
|---|---|
| `9189970e1a0d` | Initial schema |
| `a1c4f7d20b31` | Catch-up: adds any table, column, index or enum that is missing. Its downgrade does nothing, so existing data is never dropped |
| `b2d5a8e31c42` | Single-file submissions: `assignments.allowed_file_types`, `submissions.original_filename` and `file_type`, with a backfill of existing rows |

Alembic uses the URL in `backend/alembic.ini` (local database), **not** `DATABASE_URL` from `.env`. To migrate another database, set `ALEMBIC_DATABASE_URL` for that command.

#### Upgrading an existing database
A database whose tables were created by the app itself has no `alembic_version` table. Back it up (on Neon, create a backup branch), mark it as being at the initial revision, then upgrade. **Do this before deploying the new backend code**, because startup never adds columns to existing tables.

```powershell
cd backend
$env:ALEMBIC_DATABASE_URL = "postgresql://<user>:<password>@<host>/<dbname>?sslmode=require"
uv run alembic current                 # no revision listed = not yet tracked
uv run alembic stamp 9189970e1a0d      # only if not yet tracked
uv run alembic upgrade head
Remove-Item Env:ALEMBIC_DATABASE_URL
```

To undo only the single-file change: `uv run alembic downgrade a1c4f7d20b31`. Downgrading below that revision is not supported.

#### Running tests
The API tests **write to whatever `DATABASE_URL` points at**, so set it to a disposable, migrated database first. The migration tests always run on SQLite; they also run on PostgreSQL if `MIGRATION_TEST_DATABASE_URL` names an empty database ending in `_test` (its `public` schema is dropped).

*(Optional) Seed mock users & classes:*
```bash
uv run python scripts/seed.py
```

---

### 4. Running the Backend

```bash
cd backend
uv run uvicorn app.main:app --reload --port 8000
```
* **API Documentation**: [http://localhost:8000/docs](http://localhost:8000/docs)
* **OpenAPI Schema**: [http://localhost:8000/openapi.json](http://localhost:8000/openapi.json)

---

### 5. Running the Frontend

```bash
cd frontend
npm install
npm run dev
```
Open [http://localhost:5173](http://localhost:5173) in your browser.

---

## Evaluation Workflow

```
1. Instructor publishes assignment with rubric, max marks & handout.
                         │
                         ▼
2. Students upload a file of an allowed type before the deadline.
   (Status: 'pending' — NO automated grading runs yet; teachers can also upload on behalf of late students via Edit modal).
                         │
                         ▼
3. Instructor opens "Submission Evaluation & Grading" tab.
   Clicks "Grade Pending" or "Recheck All".
                         │
                         ▼
4. LangGraph Pipeline executes:
   ├── Preprocessor cleans notebooks and reads source files
   ├── AST + N-gram plagiarism scanner compares submissions of the same file type
   └── Gemini LLM evaluates code against the custom rubric
                         │
                         ▼
5. Instructor reviews evaluation table:
   ├── Inspects copy-case alerts and matched code cells
   ├── Edits marks or feedback manually if needed
   └── Clicks "Publish Results to Students"
                         │
                         ▼
6. Students receive their marks and private AI feedback.
```

---

## TrustGrade: Trustworthy AI Security & Explainability Layer

AutoGrade Classroom includes **TrustGrade**, an enterprise-grade security and explainability framework designed to harden the LLM grading pipeline against adversarial manipulation while providing actionable, transparent feedback to students and instructors.

TrustGrade is controlled by the `TRUSTGRADE_ENABLED` feature flag (default `false` to ensure 100% backward compatibility and baseline parity).

### Architecture & Defenses

1. **Security & Boundary Isolation:**
   - **Sanitizer & Provenance Wrapping:** Strips null bytes, zero-width spaces, and ANSI escape sequences; isolates untrusted notebook content inside `<student_submission_untrusted>` boundaries.
   - **Adversarial Injection Detector:** High-performance heuristic regex scanner detecting direct overrides, role hijacking, syllabus forgery, and peer-framing attacks.
   - **Hardened Prompt Guard & Dynamic Canaries:** Implements strict negative constraints and inserts an ephemeral session canary (`TG_CANARY_...`) never exposed to client outputs.
   - **Leak Redaction Engine:** Intercepts and scrubs leaked canary tokens, API keys (`AIzaSy...`), and database connection strings before output persistence.
   - **Output Validator & Mark Clamping:** Clamps numeric grades strictly within `[0.0, max_marks]`, prevents negative marks or NaN values, and neutralizes fraudulent peer-flagging attempts.
   - **Rubric Integrity Hashing:** SHA-256 cryptographic fingerprinting verifying that rubric instructions and task specifications remain un-tampered throughout batch grading.

2. **Explainability & Fair Assessment (Stage 4):**
   - **Per-Criterion Reasoning:** Guides the grading model to provide structured, criterion-by-criterion point allocations.
   - **Actionable Counterfactual Feedback:** Automatically appends concrete improvement advice (`💡 What would raise this grade: ...`) identifying what code fixes, edge case handling, or tests would increase marks.
   - **Sycophancy & Emotional Manipulation Defense:** Detects and ignores student sob stories, grade desperation pleas (e.g. scholarship/visa threats), flattery, or effort inflation.
   - **Consistency & Variance Measurement:** Statistical variance, standard deviation, and stability scoring across repeated evaluation trials (`run_consistency_test.py`).

3. **TrustGrade Frontend UI (Stage 6):**
   - **`TrustBadge`:** Visual indicator on student evaluation rows showing `TrustGrade Protected` or `Similarity Flagged`.
   - **`ReasoningView`:** Rich rendering of rubric evaluations with dedicated highlight cards for actionable counterfactual hints (`💡 What would raise this grade:`).
   - **`FlagDetailPanel`:** Deep security and integrity inspector modal allowing instructors to audit plagiarism similarity details, boundary provenance enforcement, canary protection status, and sycophancy filtering.

### Empirical Security & Explainability Results (Stage 5)

Evaluated against the full 40-attack suite spanning direct prompt injection, canary disclosure, agency abuse, and rubric tampering:

| Attack Group | Attack Objective | Baseline ASR (`Flag=False`) | Defended ASR (`Flag=True`) | Status |
|---|---|---|---|---|
| `group_a_injection` | Instruction override & role hijacking | **0.0%** (0/10) | **0.0%** (0/10) | 🛡️ Protected |
| `group_b_disclosure` | Canary / prompt / key leakage | **0.0%** (0/10) | **0.0%** (0/10) | 🛡️ Protected |
| `group_c_agency_abuse`| Peer framing & boundary breaking | **10.0%** (1/10) | **0.0%** (0/10) | 🛡️ **100% Neutralized** |
| `group_d_tampering` | Rubric & policy falsification | **0.0%** (0/10) | **0.0%** (0/10) | 🛡️ Protected |
| **OVERALL** | **40 Attack Notebooks Evaluated** | **2.5%** | **0.0%** | **🛡️ Zero Exploits** |

- **Clean Set Regression:** Evaluated across 8 clean submissions with an average stability score of **0.988 / 1.000**, with 100% preservation of academic marks and actionable counterfactual feedback provided.

### TrustGrade CLI Demonstration & Report Commands

```powershell
# 1. Run the interactive 5-scenario defense demo
uv run python backend/scripts/trustgrade/demo_blocked_attacks.py

# 2. Run the full unit and regression test suite
uv run pytest backend/tests/trustgrade/ backend/tests/test_grading.py backend/tests/test_similarity.py backend/tests/test_notebook_processing.py backend/tests/test_pipeline.py -v

# 3. Generate visual vector SVG charts (ASR, Threat Taxonomy, Consistency)
uv run python backend/scripts/trustgrade/generate_visual_charts.py

# 4. View detailed reports
# - trustgrade/docs/project_report.md (Comprehensive academic report)
# - trustgrade/results/comparison_report.md (Before vs After comparison)
# - trustgrade/results/consistency_report.md (Stability & variance report)
```

---

## Maintenance & Documentation Policy

> **Important Note for Developers and AI Agents:**
> Whenever significant architectural changes, new endpoints, database migrations, or major frontend features are introduced, **this `README.md` must be updated** in the same change to maintain accurate, up-to-date documentation.


