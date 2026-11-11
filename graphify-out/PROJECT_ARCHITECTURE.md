# AutoGrade Classroom — Comprehensive Project Architecture & Codebase Map

> **Document Version:** 1.0.0  
> **Target Audience:** AI Engineering Agents, Lead Architects, and Technical Interviewers  
> **Source Verification Status:** 100% verified against live repository implementation files  
> **Security Clearance:** Sanitized — contains zero secrets, live passwords, or exposed keys  

---

## 1. Project Overview & Problem Statement

### 1.1 Context & Academic Challenge
Evaluating student code submitted in Jupyter Notebooks (`.ipynb`) poses severe operational challenges for academic faculty and teaching assistants:
- **Execution & Security Risks:** Directly executing hundreds of unvetted student notebooks exposes grading environments to infinite loops, fork bombs, network exfiltration, and malicious arbitrary code execution.
- **Payload & Output Bloat:** Raw `.ipynb` files are verbose JSON structures filled with base64 PNGs, ANSI escape sequences, multi-megabyte traces, and rich HTML tables that exhaust LLM context windows and inflate token costs.
- **Copying & Plagiarism:** Students frequently disguise plagiarized code by renaming variables, modifying comments, and swapping statement order—bypassing naive lexical string matchers.
- **Grading Inconsistency & Bias:** Human TAs fatigue over hundreds of submissions, creating variance across identical mistakes. Naive zero-shot LLM prompts hallucinate scores or violate strict rubric constraints.
- **Operational Deadlines & Late Submissions:** Instructors need a unified classroom hub to manage student enrollments, issue handouts, enforce deadlines, and manually override scores or accept isolated late turn-ins without disrupting cohort grading.

### 1.2 The AutoGrade Classroom Solution
**AutoGrade Classroom** is an intelligent, full-stack notebook evaluation and classroom management platform that unifies Google Classroom-style cohort operations with a deterministic AST-based similarity engine and a 7-node **LangGraph** AI grading pipeline powered by Google Gemini and Anthropic Claude.

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           AutoGrade Architecture                            │
└─────────────────────────────────────────────────────────────────────────────┘
  [ React 18 SPA (Vite) ]  <── JWT / REST / SSE ──>  [ FastAPI Async Backend ]
            │                                                    │
            ├── Google OAuth / Custom Auth                       ├── PostgreSQL 16
            ├── Real-time Class Stream (Firestore)               ├── Cloudinary Storage
            └── Glassmorphic UI (Dark/Light)                     └── 7-Node LangGraph Pipeline
                                                                        │
                                                                 ├── Token Cleaning
                                                                 ├── AST + N-gram Plagiarism
                                                                 └── Gemini Structured JSON
```

---

## 2. Complete Technology Stack

| Layer | Technology | Version | Purpose in AutoGrade |
|---|---|---|---|
| **Frontend Framework** | React | 18.3.1 | Core UI library for reactive single-page dashboard architecture |
| **Build Tool & Bundler**| Vite | 5.4.2 | Hot Module Replacement (HMR) and optimized client production builds |
| **Icons & Styling** | Lucide React / CSS | 0.441.0 | Visual iconography and responsive glassmorphic design system |
| **Realtime Stream** | Firebase Firestore | 10.13.1 | Sub-second class announcements, discussions, and stream updates |
| **Backend Framework** | FastAPI | 0.141.1 | High-throughput asynchronous REST API engine with OpenAPI documentation |
| **ASGI Web Server** | Uvicorn | 0.52.4 | Production ASGI server handling async worker processes |
| **Language Runtime** | Python | 3.13.2 | Backend language execution runtime |
| **Database & ORM** | PostgreSQL & SQLAlchemy | 16 / 2.0.52 | Relational schema persistence with `AsyncSession` & `asyncpg` driver |
| **Schema Migrations** | Alembic | 1.19.1 | Declarative schema version control and migration rollouts |
| **AI Orchestration** | LangGraph & LangChain | 1.2.11 / 1.6.1 | Deterministic 7-node state-machine graph for batch notebook evaluation |
| **Primary LLM Engine** | Google Gemini GenAI SDK | `google-genai` 2.21 | Structured JSON grading (`GeminiGradeSchema`) on Gemini Flash |
| **Secondary LLM Engine**| Anthropic Claude SDK | `anthropic` 1.2 | Batch evaluation via Message Batches API (`submit_grade` tool call) |
| **Notebook Parsing** | `nbformat` | 5.11.1 | Standard Jupyter notebook JSON tree extraction and cell walking |
| **AST Code Parsing** | Python Standard `ast` | Stdlib (3.13) | Variable canonicalization (`v0, v1...`) for structural plagiarism detection |
| **File / Cloud Storage**| Cloudinary SDK & Disk | 1.46.2 | Cloud-hosted raw files & handouts with local disk fallback storage |
| **Email Delivery** | Smtplib / Brevo / Resend | Stdlib / REST | Multi-provider OTP verification and alerts (HTTPS Port 443 fallback) |

---

## 3. High-Level System Architecture

The application adopts a decoupled client-server architecture with asynchronous background execution for long-running AI pipelines:

```
+---------------------------------------------------------------------------------------------------------+
|                                             CLIENT LAYER                                                |
|                                                                                                         |
|   +--------------------+     +---------------------+     +--------------------+     +---------------+   |
|   |   ClassroomPage    |     |   ClassDetailPage   |     |  AdminPortalPage   |     | StudentPortal |   |
|   | (Course Hub / Join)|     | (Classwork/Eval/TAs)|     | (Global Directory) |     |  (Turn-In/UI) |   |
|   +--------------------+     +---------------------+     +--------------------+     +---------------+   |
+---------------------------------------------------|-----------------------------------------------------+
                                                    | (HTTPS JSON / Multipart Form-Data / Bearer JWT)
                                                    v
+---------------------------------------------------------------------------------------------------------+
|                                           FASTAPI GATEWAY                                               |
|                                                                                                         |
|   +-----------------------+     +------------------------+     +------------------------------------+   |
|   | auth.py (JWT & RBAC)  |     |   email_service.py     |     | storage.py (Cloudinary & Fallback) |   |
|   +-----------------------+     +------------------------+     +------------------------------------+   |
|                                                                                                         |
|   Routers / Endpoints:                                                                                  |
|   * /auth/*                     * /classes/*                   * /assignments/*                         |
|   * /submissions/upload         * /admin/assignments/*        * /notifications/*                       |
+---------------------------------------------------|-----------------------------------------------------+
                                                    |
                         +--------------------------+-------------------------+
                         |                                                    |
                         v                                                    v
+-------------------------------------------------+  +----------------------------------------------------+
|               STORAGE & DATABASE                |  |            AI EVALUATION PIPELINE (LangGraph)      |
|                                                 |  |                                                    |
|  * PostgreSQL 16 (asyncpg driver)               |  |  [Node 1: preprocess_node]                         |
|    - students, classes, class_enrollments       |  |     | (Cleans ANSI, trims outputs, strips base64)  |
|    - assignments, submissions, grades           |  |  [Node 2: similarity_check_node]                   |
|    - teacher_invitations, user_notifications   |  |     | (AST normalization + Token SequenceMatcher)  |
|                                                 |  |  [Node 3: build_grading_requests_node]             |
|  * Cloudinary / Local Disk (uploads/)           |  |     | (Binds prompt, rubric, and copy flags)       |
|    - PDFs, assignment handouts, student .ipynb  |  |  [Node 4: submit_batch_node]                       |
|                                                 |  |     | (Gemini structured JSON / Claude Batches)    |
|  * Google Firebase Firestore                    |  |  [Node 5: poll_batch_node]                         |
|    - Real-time discussion & announcements stream|  |     | (Pacing and batch completion polling)        |
+-------------------------------------------------+  |  [Node 6: parse_results_node]                      |
                                                     |     | (Per-submission schema coercion & fallback)  |
                                                     |  [Node 7: persist_results_node]                    |
                                                     |     v (Writes Grade rows and flips status)         |
                                                     +----------------------------------------------------+
```

---

## 4. Frontend Architecture & Folder Structure

### 4.1 Structure Overview
```text
frontend/src/
├── api.js                      # Central HTTP client (JWT management, interceptors, all 40+ endpoints)
├── App.jsx                     # Top-level view router, theme state, modal orchestrator
├── firebase.js                 # Firebase Client SDK initialization & GoogleAuthProvider
├── index.css                   # Glassmorphic CSS design system, dark/light variables, modals
├── main.jsx                    # React 18 DOM mount point
├── components/
│   ├── CompleteProfileModal.jsx    # Mandatory profile completion for first-time Google signups
│   ├── CreateAssignmentModal.jsx   # Legacy modal for creating global assignments
│   ├── CreateClassAssignmentModal.jsx # Comprehensive modal for class assignments (handouts, rubric, prompt)
│   ├── CreateClassModal.jsx        # Creates new class with auto-generated code and color banner
│   ├── EditAssignmentModal.jsx     # Update assignment deadlines, titles, handouts, and prompts
│   ├── EditGradeModal.jsx          # Manual marks/feedback adjustment + Teacher Student Upload
│   ├── JoinClassModal.jsx          # Student enrollment by 6-character alphanumeric class code
│   ├── LoadingSpinner.jsx          # Reusable glassmorphic loading animation
│   ├── LogoutConfirmModal.jsx      # Safe logout confirmation dialog
│   ├── Navbar.jsx                  # Persistent navigation header, notifications bell, role switcher
│   ├── ProfileModal.jsx            # Profile editor, avatar upload, theme switcher, password change
│   ├── SimilarityFlagModal.jsx     # Side-by-side AST match viewer for plagiarized submissions
│   ├── Toast.jsx                   # Slide-in alert toast notification system
│   └── Notifications/
│       ├── NotificationBell.jsx    # Header notification badge with unread counter
│       └── NotificationDropdown.jsx# Dropdown list with read/unread, deletion, and invitation actions
├── pages/
│   ├── AdminDashboard.jsx          # Global TA evaluation dashboard with grade table and filters
│   ├── AdminPortalPage.jsx         # Super-admin directory (User roles, Class pruning, Submissions)
│   ├── ClassDetailPage.jsx         # Course workspace: Classwork tab, Evaluation tab, People tab
│   ├── ClassroomPage.jsx           # Google Classroom-style grid of enrolled and taught classes
│   ├── LoginPage.jsx               # Auth portal (Password login, Signup, OTP reset, Google OAuth)
│   └── StudentPortal.jsx           # Student submission view, deadline countdowns, and published grades
└── services/
    └── firebaseRealtime.js         # Realtime class stream listeners and announcement dispatchers
```

### 4.2 Frontend State & Lifecycle Flow
- **Session Persistence:** `api.js` stores the JWT token and serialized user JSON in browser `localStorage`.
- **Global Auth Guard:** `App.jsx` evaluates `currentUser`. If unauthenticated, it renders `LoginPage.jsx`. If authenticated, it routes based on `currentUser.role` (`admin` -> `AdminPortalPage` or `ClassroomPage`; `student` -> `ClassroomPage`).
- **Realtime Updates:** When entering a class, `ClassDetailPage.jsx` initializes a Firestore snapshot listener (`subscribeToClassStream`) for announcements while simultaneously querying PostgreSQL via FastAPI REST endpoints for assignments and member rosters.

---

## 5. Backend Architecture & Folder Structure

### 5.1 Structure Overview
```text
backend/
├── pyproject.toml              # Project metadata, dependencies, uv virtual environment lock
├── alembic.ini                 # Database migration configuration
├── alembic/
│   ├── env.py                  # Async migration runner connecting SQLAlchemy metadata to PostgreSQL
│   └── versions/
│       └── 9189970e1a0d_initial_schema.py # Complete database schema migration
├── app/
│   ├── __init__.py             # Package marker
│   ├── config.py               # Pydantic BaseSettings loading .env configuration
│   ├── database.py             # Async SQLAlchemy engine, sessionmaker, and dependency provider
│   ├── models.py               # Declarative ORM models (Student, Class, Assignment, Submission, Grade)
│   ├── schemas.py              # Pydantic request/response validation schemas
│   ├── auth.py                 # Password hashing (bcrypt), JWT handling, and RBAC dependencies
│   ├── main.py                 # FastAPI application, CORS middleware, and REST endpoint routes
│   ├── notebook_processing.py  # Notebook sanitizer: strips outputs, HTML, and ANSI escapes
│   ├── similarity.py           # AST normalization and N-gram SequenceMatcher similarity engine
│   ├── grading.py              # LLM client logic: Google Gemini & Anthropic Claude interfaces
│   ├── pipeline.py             # 7-node LangGraph batch grading orchestration engine
│   ├── storage.py              # Cloudinary API file uploader and local disk caching manager
│   └── email_service.py        # In-memory OTP store, SMTP sender, and Brevo/Resend HTTP fallbacks
├── scripts/                    # Database seeding and standalone test scripts
├── tests/                      # Pytest automated test suite
└── uploads/                    # Local filesystem fallback storage for attachments & notebooks
```

---

## 6. API Endpoint Inventory

| HTTP Method | Route | Tag | Access Control | Description |
|---|---|---|---|---|
| `GET` | `/health` | Health | Public | Verifies backend connectivity, version, and database state |
| `POST` | `/auth/send-otp` | Auth | Public | Generates and emails a 6-digit cryptographic OTP |
| `POST` | `/auth/verify-otp` | Auth | Public | Validates OTP code without consuming |
| `POST` | `/auth/forgot-password/reset`| Auth | Public | Consumes OTP and resets student/admin password |
| `POST` | `/auth/register` / `/signup`| Auth | Public | Creates student/admin account; returns JWT token |
| `POST` | `/auth/login` | Auth | Public | Validates email/password credentials; returns JWT token |
| `POST` | `/auth/google` | Auth | Public | Verifies Google OAuth token; auto-registers or logs in user |
| `GET` | `/auth/me` | Auth | Authenticated | Retrieves profile of currently authenticated user |
| `PUT` | `/auth/profile` | Auth | Authenticated | Updates user names, student ID string, or avatar |
| `POST` | `/auth/profile/avatar` | Auth | Authenticated | Uploads user profile photo to Cloudinary / storage |
| `POST` | `/auth/change-password` | Auth | Authenticated | Updates password verifying previous hash |
| `GET` | `/classes` | Classes | Authenticated | Lists all classes taught by or enrolled by current user |
| `POST` | `/classes` | Classes | Admin / Teacher | Creates a new class with auto-generated 6-char code |
| `POST` | `/classes/join` | Classes | Authenticated | Enrolls a user in a class using the unique class code |
| `GET` | `/classes/{id}` | Classes | Enrolled / Teacher| Fetches class metadata, teacher info, and permissions |
| `DELETE`| `/classes/{class_id}` | Classes | Class Creator | Cascades deletion of class, assignments, and grades |
| `GET` | `/classes/{id}/assignments` | Classes | Enrolled / Teacher| Lists assignments belonging to the specified class |
| `POST` | `/classes/{id}/assignments` | Classes | Class Teacher | Creates assignment with optional handout attachment |
| `PATCH`| `/assignments/{id}` | Assignments| Class Teacher | Updates assignment rubric, prompt, deadline, or title |
| `DELETE`| `/assignments/{id}` | Assignments| Class Teacher | Cascades deletion of assignment, submissions, and files |
| `GET` | `/assignments/{id}/attachment` | Assignments| Authenticated | Streams/downloads assignment handout PDF |
| `GET` | `/classes/{id}/people` | Classes | Enrolled / Teacher| Returns lists of primary teacher, co-teachers, and students|
| `POST` | `/classes/{id}/teachers/invite`| Classes | Class Teacher | Sends email & in-app co-teacher invitation |
| `POST` | `/teachers/invitations/{id}/respond`| Classes| Invitee Only | Accepts or declines co-teacher invitation |
| `DELETE`| `/classes/{c_id}/teachers/{t_id}`| Classes| Class Creator | Removes a co-teacher from a class |
| `DELETE`| `/classes/{c_id}/students/{s_id}`| Classes| Class Teacher | Unenrolls and expels a student from a class |
| `POST` | `/classes/{class_id}/unenroll` | Classes | Student | Self-unenrolls from a class |
| `POST` | `/classes/{class_id}/teachers/leave`| Classes| Co-teacher | Self-removes co-teacher from a class |
| `GET` | `/notifications` | Notifications| Authenticated | Fetches persistent notifications and invitations |
| `PATCH`| `/notifications/{id}/read` | Notifications| Recipient | Marks notification as read |
| `POST` | `/submissions/upload` | Submissions | Student | Submits student `.ipynb` notebook before deadline |
| `POST` | `/admin/assignments/{id}/submissions/upload` | Admin | Class Teacher | **Teacher Upload:** Uploads notebook on student's behalf |
| `GET` | `/students/me/grades` | Students | Student | Returns published grades visible to the student |
| `GET` | `/admin/assignments/{id}/grades`| Admin | Class Teacher | Returns complete grade & submission inspection roster |
| `POST` | `/admin/assignments/{id}/publish-results`| Admin| Class Teacher | Toggles assignment grades visible to enrolled students |
| `POST` | `/admin/assignments/{id}/unpublish-results`| Admin| Class Teacher | Hides assignment grades from students |
| `GET` | `/admin/submissions/{id}/download`| Admin | Class Teacher | Downloads individual student `.ipynb` file |
| `GET` | `/admin/assignments/{id}/download-all`| Admin| Class Teacher | Downloads all student notebooks packaged in a ZIP |
| `PATCH`| `/admin/grades/{id}` | Admin | Class Teacher | Manually edits marks, reasoning, or plagiarism flags |
| `POST` | `/admin/submissions/{id}/recheck` | Admin | Class Teacher | Re-evaluates a single submission with latest rubric |
| `POST` | `/admin/assignments/{id}/trigger-grading` | Admin | Class Teacher | Triggers 7-node LangGraph batch grading pipeline |
| `GET` | `/admin/stats` | Admin Portal | Global Admin | Returns global count metrics across classes and users |
| `GET` | `/admin/users` | Admin Portal | Global Admin | Directory search of all users across the platform |
| `PUT` | `/admin/users/{user_id}` | Admin Portal | Global Admin | Promotes/demotes user roles (`student` <-> `admin`) |
| `DELETE`| `/admin/users/{user_id}` | Admin Portal | Global Admin | Permanently deletes a user record and cascaded data |

---

## 7. Database Entities & Relational Schema

The PostgreSQL schema is managed declaratively via SQLAlchemy 2.0 with strict foreign key constraints and `CASCADE` behaviors:

```
               +---------------------------+
               |          Student          |
               +---------------------------+
               | id (PK)                   |
               | email (Unique, Indexed)   |
               | hashed_password           |
               | role (Enum: student, admin|
               | avatar_url                |
               +-------------+-------------+
                             |
         +-------------------+-------------------+--------------------+
         | 1:N (teacher_id)  | 1:N (student_id)  | 1:N (student_id)   | 1:N
         v                   v                   v                    v
+-----------------+ +-------------------+ +------------------+ +-------------------+
|      Class      | |  ClassEnrollment  | |    Submission    | | UserNotification  |
+-----------------+ +-------------------+ +------------------+ +-------------------+
| id (PK)         | | id (PK)           | | id (PK)          | | id (PK)           |
| name, section   | | class_id (FK)     | | student_id (FK)  | | user_id (FK)      |
| code (Unique)   | | student_id (FK)   | | assignment_id(FK)| | type, message     |
| teacher_id (FK) | +-------------------+ | file_path        | | is_read           |
+--------+--------+                       | status (Enum)    | +-------------------+
         | 1:N (class_id)                 +--------+---------+
         v                                         | 1:1 (submission_id)
+-----------------+                                v
|   Assignment    |                       +------------------+
+-----------------+                       |      Grade       |
| id (PK)         |                       +------------------+
| class_id (FK)   |                       | id (PK)          |
| title, deadline |                       | submission_id(FK)|
| rubric_text     |                       | marks, max_marks |
| llm_prompt      |                       | reasoning_text   |
| max_marks       |                       | flagged (Bool)   |
| results_publish |                       | flag_reason      |
+-----------------+                       | manually_edited  |
                                          +------------------+
```

### 7.1 Entity Details
1. **`Student` (`students` table):** Unified identity model representing both students and instructors/admins. Differentiated by the `role` enum (`UserRole.student`, `UserRole.admin`).
2. **`Class` (`classes` table):** A course section. Belongs to a creator (`teacher_id`). Generates a unique 6-character alphanumeric code (`code`) used for student enrollment.
3. **`ClassEnrollment` (`class_enrollments` table):** Composite association table with `UniqueConstraint("class_id", "student_id")`.
4. **`ClassTeacher` (`class_teachers` table):** Maps co-teachers to classes with co-instruction permissions.
5. **`TeacherInvitation` (`teacher_invitations` table):** Tracks pending, accepted, and declined co-teaching invitations between teachers.
6. **`Assignment` (`assignments` table):** Holds student-visible `description`, private instructor `llm_prompt`, private `rubric_text`, `max_marks`, `deadline`, `results_published` visibility toggle, and optional Cloudinary handout attachments.
7. **`Submission` (`submissions` table):** Stores uploaded notebook location (`file_path` on local disk, `cloudinary_url` on cloud) and tracks pipeline progress via `SubmissionStatus` (`pending`, `processing`, `graded`, `flagged`, `error`).
8. **`Grade` (`grades` table):** Contains awarded `marks`, `max_marks`, AI `reasoning_text`, boolean `flagged`, `flag_reason`, and manual teacher override audit trails (`manually_edited`, `edited_by_admin_id`, `edited_at`).

---

## 8. Detailed LangGraph AI Grading Pipeline

The core evaluation logic is orchestrated as a compiled `StateGraph` in `backend/app/pipeline.py`.

```
                    ┌───────────────────────────┐
                    │      preprocess_node      │
                    └─────────────┬─────────────┘
                                  │
                                  ▼
                    ┌───────────────────────────┐
                    │   similarity_check_node   │
                    └─────────────┬─────────────┘
                                  │
                                  ▼
                    ┌───────────────────────────┐
                    │build_grading_requests_node│
                    └─────────────┬─────────────┘
                                  │
                                  ▼
                    ┌───────────────────────────┐
                    │     submit_batch_node     │
                    └─────────────┬─────────────┘
                                  │
                                  ▼
                    ┌───────────────────────────┐
                    │      poll_batch_node      │
                    └─────────────┬─────────────┘
                                  │
                                  ▼
                    ┌───────────────────────────┐
                    │     parse_results_node    │
                    └─────────────┬─────────────┘
                                  │
                                  ▼
                    ┌───────────────────────────┐
                    │    persist_results_node   │
                    └─────────────┬─────────────┘
                                  │
                                  ▼
                               [ END ]
```

### 8.1 State Definition (`PipelineState`)
The execution state is shared across all nodes via a typed dictionary:
```python
class PipelineState(TypedDict, total=False):
    assignment_id: int
    model: str
    assignment_title: str
    assignment_description: str
    rubric_text: str
    max_marks: float
    submissions: List[SubmissionItem]
    batch_id: Optional[str]
    batch_status: Optional[str]
    raw_batch_results: List[Any]
    errors: List[str]
    completed: bool
    direct_execution: bool
```

### 8.2 Detailed Node Walkthrough

#### Node 1: `preprocess_node` (`backend/app/pipeline.py`)
- Reads all submissions matching `assignment_id` where `status` is in `[pending, processing, error]`.
- Flips their database status to `processing`.
- Downloads or verifies local notebook files using `ensure_local_file()`.
- Passes the `.ipynb` file to `notebook_processing.process_notebook()`:
  - Strips HTML tags and ANSI terminal color codes (`\x1b[...]`).
  - Removes base64 images, audio, and binary outputs.
  - Truncates oversized stream outputs to a maximum of 500 characters per item.
  - Drops empty cells (< 2 characters).
  - Calculates estimated token savings (typically achieving ~43% reduction).
- Extracts clean code cell tuples `[(cell_index, source_code), ...]`.

#### Node 2: `similarity_check_node` (`backend/app/pipeline.py`)
- Executes once across **all valid submissions** for the assignment.
- Calls `similarity.find_similar_pairs(valid_subs, threshold=0.75)`.
- If two or more students exhibit AST or token similarity $\ge 75\%$, a `SimilarityFlag` object is constructed containing matched cell indices, similarity percentage, and partner student identifiers.
- Attaches the flag directly to the student's submission item in state.

#### Node 3: `build_grading_requests_node` (`backend/app/pipeline.py`)
- Assembles system and user prompts for each student.
- Injects the assignment instructions, rubric, and cleaned notebook code.
- If a `SimilarityFlag` exists, it injects an explicit plagiarism warning instructing the model to flag the submission, award 0 marks, and document the matched partner.
- Prepares structured tool-call payloads (`_GRADE_TOOL`) or schema configuration.

#### Node 4: `submit_batch_node` (`backend/app/pipeline.py`)
- Detects the active provider (`settings.LLM_PROVIDER`, defaulting to `gemini`).
- **Google Gemini Engine:**
  - Iterates through prepared submissions sequentially.
  - Enforces a 4.1-second inter-request delay (`asyncio.sleep(4.1)`) to respect Google AI Studio Free Tier rate limits (15 Requests Per Minute).
  - Invokes `grading.grade_with_gemini()` using `gemini-flash-latest` with native `response_schema=GeminiGradeSchema`.
  - Implements multi-model failover across `[gemini-flash-latest, gemini-3.5-flash-lite, gemini-3.7-flash, gemini-3.8-flash, gemini-3.6-flash, gemini-3.5-flash, gemini-2.5-flash]` upon encountering HTTP 429 / `RESOURCE_EXHAUSTED`.
- **Anthropic Claude Engine:**
  - If configured, submits the entire payload to the Anthropic Message Batches API (`client.messages.batches.create`) or executes direct concurrent requests if `direct_execution=True`.

#### Node 5: `poll_batch_node` (`backend/app/pipeline.py`)
- If using Claude Message Batches, polls the batch status every 2.0 seconds until `processing_status == "ended"` or timeout occurs (300 seconds).
- For Gemini or direct execution, passes through immediately.

#### Node 6: `parse_results_node` (`backend/app/pipeline.py`)
- Coerces raw LLM responses into structured `GradeResult` dataclasses:
  - Validates `marks`, `max_marks`, `reasoning`, `flagged`, and `flag_reason`.
  - Clamps marks within `[0.0, max_marks]`.
  - **Plagiarism Safety Invariant:** If `similarity_flag` was provided but the LLM omitted `flagged=true`, the parser forcefully overrides `flagged=True` and populates `flag_reason` with the pre-computed AST match explanation.
- Handles isolated per-submission failures gracefully without crashing other cohort grades.

#### Node 7: `persist_results_node` (`backend/app/pipeline.py`)
- Commits results to PostgreSQL:
  - Upserts records in the `grades` table.
  - Sets `Submission.status` to `flagged` (if similarity detected), `graded` (if successful), or `error` (if preprocessing/LLM failed).
  - Updates timestamp `graded_at = now()`.

---

## 9. Notebook Submission Lifecycle

```
[Student / Teacher]
        │
        ├── Student: POST /submissions/upload (Enforces deadline)
        └── Teacher: POST /admin/assignments/{id}/submissions/upload (Overrides deadline)
        │
        ▼
[Storage & DB Record]
        ├── File saved to uploads/assignment_{id}/student_{student_id}_{filename}
        ├── Optional mirror upload to Cloudinary (raw resource type)
        └── Submission row created with status = 'pending'
        │
        ▼
[Teacher Cohort Review]
        └── Instructor opens "Evaluation & Grading" tab in ClassDetailPage
        │
        ▼
[Trigger Evaluation]
        ├── Single Recheck: POST /admin/submissions/{id}/recheck
        └── Batch Evaluation: POST /admin/assignments/{id}/trigger-grading
        │
        ▼
[LangGraph Execution]
        ├── Cleaning & output truncation (notebook_processing.py)
        ├── Dual-engine AST & N-gram plagiarism check (similarity.py)
        └── Gemini structured JSON evaluation against custom rubric (grading.py)
        │
        ▼
[Database Persistence]
        ├── Grade row created with marks, reasoning, and plagiarism flags
        └── Submission status updated to 'graded' or 'flagged'
        │
        ▼
[Instructor Verification & Publishing]
        ├── Teacher reviews marks table, inspects flagged code, or overrides scores
        └── Teacher clicks "Publish Results to Students" (POST .../publish-results)
        │
        ▼
[Student Visibility]
        └── Student opens StudentPortal.jsx or Classwork tab to view scores and feedback
```

---

## 10. Plagiarism & Similarity Detection Engine

Implemented entirely in `backend/app/similarity.py`, the system detects illicit code sharing across submissions without incurring LLM token costs:

### 10.1 Dual-Engine Methodology
Each pair of student submissions is evaluated using two independent analysis vectors:

1. **Token-Level N-Gram Similarity (`_tokenize_code`):**
   - Python's standard `tokenize` module generates a stream of lexical tokens.
   - Strips comments, docstrings, indent/dedent markers, and whitespace.
   - Normalizes literals: all strings become `"STR"` and numbers become `"NUM"`.
   - Computes `difflib.SequenceMatcher` ratio on the token sequences.
   - Catches: Direct copy-pasting, line reordering, and comment stripping.

2. **AST Structural Normalization (`_ast_normalize`):**
   - Parses the code cell into an Abstract Syntax Tree via `ast.parse()`.
   - Uses an `ast.NodeTransformer` subclass (`_VariableNormalizer`) to traverse variable, argument, and function names.
   - Renames identifiers canonically in the order they appear (`v0, v1, v2...`).
   - Unparses the normalized tree back into standard Python code.
   - Computes `SequenceMatcher` ratio on the normalized code.
   - Catches: Variable-renaming obfuscation (e.g., changing `total_loss` to `tl`).

### 10.2 Combined Cell & Pair Scoring
$$\text{Cell Score} = \max(\text{Token Score}, \text{AST Score})$$

$$\text{Pair Overall Score} = \frac{\sum_{\text{matched cells}} \text{Cell Score} \times \text{Cell Length}}{\sum_{\text{matched cells}} \text{Cell Length}}$$

- **Performance Optimization:** Cell token lists and AST representations are computed once and cached in a hash map `(submission_id, cell_index)`. A fast token Jaccard pre-filter eliminates ~80% of pairwise comparisons before expensive sequence matching runs.

---

## 11. Security & Authentication Architecture

### 11.1 Authentication Pathways
1. **Password Authentication:**
   - Password hashing uses `bcrypt` (`hashpw` with salt rounds).
   - Login generates a signed JSON Web Token (JWT) using `python-jose` with `HS256`.
   - Token payload includes `sub` (User ID string) and `exp` (expiration time).
2. **Google OAuth 2.0 Integration:**
   - Client sends Google ID token credential to `POST /auth/google`.
   - Backend validates the token against `GOOGLE_CLIENT_ID` via `google.auth.transport.requests` and `google.oauth2.id_token`.
   - Auto-registers new users, sets `profile_completed = False`, and returns a standard AutoGrade JWT.
3. **Password Reset via Cryptographic OTP:**
   - Generates a 6-digit random code using `secrets.randbelow(900000) + 100000`.
   - Stored in-memory with a 10-minute expiration window.
   - Dispatched via SMTP or HTTPS HTTP API (Brevo/Resend).

### 11.2 Role-Based Access Control (RBAC)
- Enforced via FastAPI dependencies in `backend/app/auth.py`:
  - `get_current_user`: Extracts and decodes Bearer token from headers or query parameters.
  - `require_role(UserRole.admin)`: Enforces administrative / teacher privileges (returns HTTP 403 Forbidden if violated).
  - Class-level authorization helper `is_user_teacher_or_admin(class_id, user, session)` in `backend/app/main.py`: Checks if the user is the class creator, a registered co-teacher in `class_teachers`, or a global admin.

---

## 12. Asynchronous Grading & Batch Processing

Batch grading operations run asynchronously to prevent blocking the web server:
- **FastAPI Background Tasks:** In `POST /admin/assignments/{id}/trigger-grading`, the LangGraph execution is dispatched using `BackgroundTasks.add_task(run_grading_pipeline, assignment_id)` unless `direct=True` is explicitly passed.
- **Database Status Lifecycle:**
  - Before execution: Submissions are marked `pending`.
  - Pipeline start: Switched to `processing`.
  - Pipeline completion: Flipped to `graded`, `flagged`, or `error`.
- **Teacher Rate-Limit Pacing:** When evaluating multiple student submissions via Google Gemini Free Tier, an automated 4.1-second pacing delay ensures operations stay strictly below the 15 RPM quota limit.

---

## 13. External Services & Integrations

1. **Google AI Studio / Gemini API:**
   - Generates structured grading evaluations with native JSON schema validation (`GeminiGradeSchema`).
   - Automatically falls back across multiple Gemini Flash model variants.
2. **Anthropic Claude API:**
   - Alternate grading provider supporting large batch evaluations via the Message Batches API.
3. **Cloudinary Cloud Storage:**
   - Secure raw cloud storage for assignment handouts and student `.ipynb` notebook submissions with local filesystem fallback.
4. **Google Firebase Firestore:**
   - Powers real-time class stream announcements, teacher posts, and student discussion feeds.
5. **Brevo & Resend Email Services:**
   - Dispatches transactional OTP emails over HTTPS port 443, bypassing cloud hosting provider blocks on outbound SMTP ports (25, 465, 587).

---

## 14. Error Handling & Fallback Strategies

| Component | Failure Mode | Defensive Strategy & Fallback |
|---|---|---|
| **Notebook Parser** | Corrupt JSON / invalid `.ipynb` format | Catches `json.JSONDecodeError` and `nbformat.ValidationError`; sets submission status to `error` and records human-readable reason without crashing the pipeline. |
| **Output Cleaning** | Extreme payload size / ANSI explosion | Strips all ANSI codes; hard-truncates cell outputs at 500 characters; replaces binary data with text placeholders. |
| **Similarity Engine** | Malformed Python syntax in code cell | `tokenize.TokenError` falls back to whitespace splitting; `ast.parse` syntax errors are caught and skipped, allowing clean cells to continue. |
| **Gemini LLM API** | Quota exhaustion (`RESOURCE_EXHAUSTED` / 429) | Gracefully iterates through an ordered fallback list of 7 model versions; logs progress and reports quota reset times if all fail. |
| **LLM Output Parsing** | Malformed JSON / missing tool schema call | Catches parse errors, attempts JSON regex extraction, and records `GradingParseError` per submission. |
| **Plagiarism Enforcement**| LLM ignores copy flag in prompt context | Python parser enforces an invariant: if `similarity_flag` is present, `flagged=True` and `flag_reason` are automatically injected into the final `Grade` row. |
| **Cloud Storage** | Cloudinary API down or credentials missing | Automatically catches network errors and stores files on local disk (`backend/uploads/`). |
| **Email Delivery** | Cloud host blocks SMTP ports (e.g. Render) | Detects SMTP timeout/failure and automatically switches to Brevo or Resend HTTP REST APIs over port 443. |

---

## 15. Important Design Decisions & Trade-Offs

1. **Deterministic AST Similarity vs. LLM Embeddings:**
   - *Decision:* Used Python's stdlib `ast` and `tokenize` modules rather than vector embeddings or LLM-based plagiarism checks.
   - *Rationale:* Deterministic, zero token cost, reproducible, executes in < 3 seconds across 150 students, and provides exact line/cell matches for TA inspection.
2. **Strict Teacher Control (No Auto-Grading on Submit):**
   - *Decision:* Submissions remain `pending` until an instructor explicitly clicks "Grade Pending" or "Recheck All".
   - *Rationale:* Prevents grading against incomplete rubrics, prevents rate-limit exhaustion during submission rushes, and ensures all submissions are present for cohort plagiarism scanning.
3. **Unified Identity Model (`Student` table for all roles):**
   - *Decision:* Single table for both students and instructors, controlled via `role` enum.
   - *Rationale:* Simplifies JWT issuance, password hashing, Google OAuth, and enables a single user to be a student in one course and a co-teacher in another.
4. **Local Disk Fallback for Cloud Storage:**
   - *Decision:* `ensure_local_file()` checks local disk first, downloads from Cloudinary if missing, or saves directly to disk if Cloudinary is unconfigured.
   - *Rationale:* Allows the entire application to run completely offline or in local Docker environments without requiring third-party cloud credentials.

---

## 16. Potential Limitations & Technical Challenges

1. **In-Memory OTP Store:** The OTP store (`_OTP_STORE`) is held in process memory. In a multi-worker deployment (e.g., multiple Uvicorn workers behind a load balancer), an OTP issued by worker A may fail verification on worker B. *Recommendation: Migrate OTP storage to Redis.*
2. **Synchronous Pacing Delay in Gemini Batch:** The 4.1s sleep pacing in `submit_batch_node` is sequential. For large cohorts (e.g. 200 students), batch grading takes ~14 minutes. *Recommendation: Implement a token-bucket async worker pool or utilize Gemini Batch API.*
3. **Execution Sandbox Omission:** While AutoGrade safely evaluates notebooks without running code, it currently cannot verify dynamic test case pass rates. *Recommendation: Integrate an isolated Docker/gVisor runner for dynamic unit testing alongside LLM grading.*

---

## 17. Key Source Files to Read First

For any AI agent or new engineer exploring this repository, read these files in the specified order:

1. **`backend/app/models.py`**: Understand the database entities, relationships, foreign keys, and status enums.
2. **`backend/app/pipeline.py`**: The central 7-node LangGraph workflow orchestrating the grading lifecycle.
3. **`backend/app/grading.py`**: Structured JSON schema definition, prompt engineering, and multi-model fallback logic.
4. **`backend/app/similarity.py`**: AST normalization, token sequence matching, and copy case detection.
5. **`backend/app/notebook_processing.py`**: Token-efficient `.ipynb` sanitization and output truncation.
6. **`backend/app/main.py`**: API route definitions, class-level authorization checks, and teacher upload handlers.
7. **`frontend/src/api.js`**: Client-side API client mapping every backend capability.
8. **`frontend/src/pages/ClassDetailPage.jsx`**: The core instructor dashboard managing classwork, evaluation tables, and student rosters.

---

## 18. Interview-Relevant Technical Highlights

- **Token Cost Optimization:** Implemented a preprocessor that strips base64 binary blobs, truncates verbose terminal streams, and normalizes ANSI escapes, reducing LLM token consumption by over 40%.
- **Deterministic Plagiarism Defense:** Developed a dual-engine plagiarism detector combining AST variable canonicalization (`ast.NodeTransformer`) and token sequence matching, capable of comparing 11,000+ student pairs in under 3 seconds.
- **Fail-Safe AI Architecture:** Built an automated 7-model failover circuit breaker for Google Gemini to seamlessly survive API rate limits (`RESOURCE_EXHAUSTED` / HTTP 429) without dropping student evaluations.
- **Stateful Workflow Orchestration:** Leveraged **LangGraph** to build a declarative, fault-tolerant state-machine pipeline that isolates per-student grading failures and guarantees atomic database updates.
- **Dual-Path Network Fallback:** Architected multi-channel email dispatching that dynamically routes through HTTPS port 443 (Brevo / Resend REST APIs) when cloud environments block standard SMTP ports.

