# AutoGrade Classroom — Intelligent Notebook Grading System

An intelligent, full-stack assignment management and automated evaluation system for Jupyter Notebooks (`.ipynb`), designed for educators, teaching assistants, and students.

AutoGrade Classroom combines Google Classroom-style course management with AI-powered grading (Google Gemini), dual-engine code plagiarism detection, real-time evaluation dashboards, and teacher review workflows.

---

## Key Features

### 1. Classroom & Assignment Management
* **Assignment Privacy:** The rubric, LLM prompt and plagiarism policy are returned only to admins and the class's teachers. A single assignment can be fetched only by members of its class (admins only for an assignment without a class). The `GET /assignments` list still includes every assignment's public fields.
* **Google Classroom-Style Hub:** Create classes, generate unique class codes, invite co-teachers, and manage enrolled students.
* **Student Self-Enrollment:** Students can join any class instantly using its class code.
* **Allowed File Types:** Each assignment stores which extensions it accepts (`.ipynb`, `.py`, `.java`, `.cpp`, `.c`, `.js`, `.html`; default `.ipynb`). When publishing or editing an assignment, teachers choose **Single file type** (one dropdown, default `.ipynb`) or **Multiple file types** (checkboxes, at least two). The edit form picks the mode from how many types are saved. The two-type minimum is a rule of the form; the API accepts one or more types. Students see the allowed types, the file picker is limited to them, and the browser rejects other files with the same message as the server before anything is sent.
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
Only submissions of the **same file type** within one assignment are compared: `.c` is never compared with `.cpp`, or `.py` with `.ipynb`, even when an assignment allows both. `.html` files are never compared. A file with no other file of its type in the run is skipped, and the server logs it. No LLM is involved in detection.

| Files | How they are compared | Threshold | Effect of a flag |
|---|---|---|---|
| `.ipynb` | Cell by cell: token and AST n-grams | 0.75 | Partner details go into the grading prompt and copy cases are awarded 0 |
| `.py` | Whole file as one cell: token and AST n-grams | `SIMILARITY_THRESHOLD_SOURCE` (0.85) | Advisory |
| `.java`, `.cpp`, `.c`, `.js` | Whole file: n-grams of normalized tokens (comments and C/C++ preprocessor lines dropped, literals and identifiers replaced; keywords and common standard names kept) | `SIMILARITY_THRESHOLD_SOURCE` (0.85) | Advisory |

**Advisory flags** (source files) mark the submission as flagged for the teacher to review. Marks are not changed, and the grading model is told nothing about the match. The model cannot flag a source file on its own. Source files with fewer than 40 normalized tokens are not compared.

#### How flags are shown
Grades now record a `flag_type` (`similarity` or `adversarial`). Teachers and, after publishing, students see the same text:

| Case | Reasoning column |
|---|---|
| No flag | The AI reasoning only |
| Similarity, notebook copy case (0 marks) | `Similarity Flag: this submission is highly similar to <Name>'s submission and was flagged for instructor review.` |
| Similarity, source file (or a notebook that kept marks) | The same line, then the AI reasoning on a new line |
| Security scan | `Adversarial Flag: ` and a fixed statement, nothing else |
| Both | Both flag lines, adversarial first |

The flag text names the other student only: no email, student ID or percentage.

**Grades stored before `flag_type` existed** (`flag_type` is empty) are shown exactly as before, to teachers and students. For these, students still see a flagged source file as graded, without the flag.

Limits to keep in mind:
* A batch run compares only the submissions it is grading (pending or errored, plus those held by the security scan). A late upload is not compared with already graded work; use **"Recheck All"** for that.
* Single **"Recheck"** does not run similarity, so it clears an existing flag.
* A shared starter template that makes up most of each file can still push two different solutions over the threshold.


* **AST Structural Analysis (Python):** Compares Abstract Syntax Trees across student code to catch renamed variables, altered comments, and reordered operations.
* **Notebook Scoring:** Cells are weighted by their token count, so renaming variables to longer names does not lower a copy's score.
* **Token N-Gram Jaccard Similarity:** Detects lexical copying and logic replication across notebook cells.
* **Similarity Inspector:** Visual breakdown of flagged pairs with matched code cell side-by-side inspection for manual TA review.

### 4. Teacher Evaluation & Review Dashboard
* **Security Scan (optional):** See [Security scan](#security-scan). The row buttons for Recheck and Edit are icons with tooltips.
* **Published results are frozen:** While an assignment's results are published, scanning, "Grade Pending", "Recheck", "Recheck All" and clearing a security flag are refused (HTTP 409) and their buttons are disabled. Unpublish first. Manual edits in the "Edit" modal still work.
* **Real-Time Grading Table:** Filter students by status (`Graded`, `Pending`, `Flagged`, `No Submission`) and search by name, student ID, or email.
* **Comparison Count:** Under each evaluation, the table notes how many other files of the same type the assignment has (`compared_with` in the admin grades list), for example "3 other .java files to compare with", so a missing flag is not mistaken for a clean result when there was nothing to compare with. It is counted when the table loads and is not a record of the comparisons made: very short source files are not compared, and late uploads or a single "Recheck" are not compared with the others until **"Recheck All"**. `.html` rows show no note.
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

# ── Admin Account ────────────────────────────────────────────────────────────
ADMIN_EMAIL=admin@example.com
ADMIN_PASSWORD=choose-a-long-password
# Needed for Google sign-in (and for Google sign-in to grant the admin role)
GOOGLE_CLIENT_ID=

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
# Optional security scan: flag at or above this score; larger text is "scan failed"
SECURITY_SCAN_THRESHOLD=0.5
SECURITY_SCAN_MAX_CHARS=400000
```

> **How to get a Free Gemini API Key:**
> 1. Visit [Google AI Studio](https://aistudio.google.com/).
> 2. Click **"Get API key"** -> **"Create API key"** (no credit card required).
> 3. Paste the key into `GEMINI_API_KEY` in `.env`.

#### Who gets the admin role
Only the `ADMIN_EMAIL` address can. It becomes admin in one of three ways:

1. **Password signup:** with the 6-digit code emailed to that address. The server checks it; without it the signup is refused.
2. **Password login:** with `ADMIN_PASSWORD` (or `ADMIN_PASS`, which is also used as the SMTP password if no other is set). This creates the account, or promotes an existing one and replaces its old password. That account's own password alone never promotes it.
3. **Google sign-in:** with a token Google marks as email-verified, and only if `GOOGLE_CLIENT_ID` is set. Promoting an existing account removes its old password (use "Forgot password" to set a new one). Unverified Google tokens for this address are rejected.

For other addresses, the signup code is checked by the web page only, not by the server.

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
| `c3e9f1a47d58` | Security scan: `submissions.scan_status`, `scan_score`, `scan_detail`, `scanned_at` and `grades.flag_type`. Adds columns only; no existing row is changed |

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

To undo only the security-scan change: `uv run alembic downgrade b2d5a8e31c42` (drops those five columns and their data). To also undo the single-file change: `uv run alembic downgrade a1c4f7d20b31`. Downgrading below that revision is not supported.

#### Running tests
Frontend logic: `cd frontend && node --test tests/` (Node's built-in runner; needs `npm install` first).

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
   Optionally clicks "Security scan", then "Grade Pending" or "Recheck All".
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

## TrustGrade and the security scan

### Grader-side defences (always on)

These apply to every new grading run, for both Gemini and Claude, in batch grading and single "Recheck". There is no setting to turn them off; a leftover `TRUSTGRADE_ENABLED` variable is ignored. Stored grades are not changed.

| Step | What it does |
|---|---|
| Hardened system prompt | Treats the submission as data, ignores claimed rubric changes and emotional appeals, forbids printing a canary token (generated at each server start), and tells the model not to deduct marks for missing execution output of source files |
| Submission wrapping | Removes ANSI codes, zero-width and control characters, and wraps the submission in `<student_submission_untrusted>` tags |
| Output validation | Keeps marks in `[0, max_marks]`, restores a notebook similarity flag the model dropped, and removes a model-invented flag whose reason names a student or says "cheated" |
| Redaction | Removes the canary token, API keys and database connection strings from the reasoning text |

### Security scan

A teacher of the class can click **"Security scan"** (`POST /admin/assignments/{id}/security-scan`) before grading. It is optional, runs in the background, and uses a local classifier: no LLM or network call.

* It scans every submission that is unscanned or whose last scan failed, using the same text the grader would receive, in overlapping 1000-character chunks (also cell by cell for notebooks), and takes the highest score.
* A score at or above `SECURITY_SCAN_THRESHOLD` (default `0.5`) holds the file: 0 marks, status `flagged`, the fixed "Adversarial Flag" text. A held file is never sent to the LLM, but is still compared for similarity.
* A failed scan, or text longer than `SECURITY_SCAN_MAX_CHARS` (default `400000`), is marked **scan failed**, never clean, and is graded normally.
* Teachers see the score, the cell or chunk and the matching phrases in the "Edit" modal. Students never do.
* **"Remove flag and grade this file"** (`POST /admin/submissions/{id}/clear-security-flag`) deletes the placeholder 0 and returns the file to `pending`. Later scans skip it until the student uploads again. Any new upload resets the scan.
* Publishing with held files asks for confirmation.

**Expect false positives.** On the bundled samples at the default threshold, all 40 attack notebooks and 2 of the 8 clean ones were flagged; at `0.7`, all 40 and none of the clean ones. The classifier was trained partly on these samples, so these figures do not show how it performs on new submissions. Read the detail before acting on a flag.

### Not used

The regex rules (`detector.py`), rubric integrity hashing (`integrity.py`), the sycophancy detector (`explain.py`) and the consistency metrics are not called by the application. The "What would raise this grade" note is no longer requested or appended.

### Evaluation results

* **Before the defences were connected** (`trustgrade/results/attack_results_baseline.csv`): 1 of 40 attack notebooks succeeded (2.5%).
* **With the defences: not measured.** `attack_results_defended.csv` and `attack_summary_defended.json` are written by `record_defended_results.py`, which copies the baseline rows and marks every attack as failed. Do not quote them.
* The committed consistency results match the script's `--mock` mode (simulated scores).

To measure the defences, run `backend/scripts/trustgrade/run_attack_suite.py` with a real API key. It can no longer do a baseline run.

```powershell
# Unit tests for the TrustGrade modules (from backend/)
uv run pytest tests/trustgrade/

# Demonstration of the individual defences (from the project root)
uv run python backend/scripts/trustgrade/demo_blocked_attacks.py
```

---

## Maintenance & Documentation Policy

> **Important Note for Developers and AI Agents:**
> Whenever significant architectural changes, new endpoints, database migrations, or major frontend features are introduced, **this `README.md` must be updated** in the same change to maintain accurate, up-to-date documentation.


