@AGENTS.md

# AutoGrade 2.0: single-file submissions

## Hard rules
- Git commits and pushes are the user's to make. Never run `git commit` or `git push`.
- Test only against a separate test database in Docker. Never the dev database, never Neon.
  Before running pytest, Alembic or a script, confirm which database it will connect to;
  the app and Alembic get their URLs from different places.
- Never read or print `.env`.

## Status (2026-12-24)
- Stages 1-6 and the single/multiple file type choice are committed. The security scan,
  always-on TrustGrade defences, flag display and login fixes are done, not yet committed.
- Still to do by the user: stamp and upgrade Neon and the local dev database (see README).
  The new code needs revision `c3e9f1a47d58` before it is deployed.
- Current state and known issues: `PROJECT_STATE.md`.

## Existing results must not change
- Migrations add columns with defaults only; they never update or delete existing rows.
- New behaviour is keyed to `grades.flag_type` and `submissions.scan_status`. Rows with
  `flag_type` NULL render as before, for teachers and students.
- Scan, clear, grading and recheck are refused (409) while results are published.
- `tests/fixtures/legacy_published_expected.json` was recorded with the old code. Do not
  regenerate it.

## File types
- The create and edit forms offer "Single file type" or "Multiple file types" (two or more).
  Stored as the `allowed_file_types` list; the API accepts one or more.

## Similarity
- Runs for notebooks and for `.py`, `.java`, `.cpp`, `.c`, `.js`, within one file type.
  `.html` is not compared.
- Notebook flags go into the grading prompt and copy cases get 0 marks.
- Source file flags are advisory: the model never sees them and marks do not change.
- Grades with `flag_type` set show the same flag line to teachers and (after publish) students:
  name only, no email, ID or percentage (`backend/app/grade_display.py`). Older source file
  flags (`flag_type` NULL) stay hidden from students.
- `compared_with` (admin grades list) counts other same-type submissions at read time. It is
  not a record of comparisons made.

## Tests
- `cd backend && uv run pytest`, with `DATABASE_URL` pointing at a migrated, empty test
  database (migrate with `ALEMBIC_DATABASE_URL`).
- Frontend: `cd frontend && node --test tests/` and `npm run build` (build from PowerShell;
  it fails from Git Bash with a lowercase drive letter).
- Blank the Gemini, Anthropic, Cloudinary and email variables so nothing external is called.

## Security scan and TrustGrade
- The grader-side defences are always on; `TRUSTGRADE_ENABLED` no longer exists.
- The scan is optional and teacher-started (`backend/app/security_scan.py`). Do not use
  `ml_detector.score_text` for it: that reads 5000 characters and fails open.
- `scan_score` and `scan_detail` are teacher-only.
