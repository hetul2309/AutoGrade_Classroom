@AGENTS.md

# AutoGrade 2.0: single-file submissions

## Hard rules
- Git commits and pushes are the user's to make. Never run `git commit` or `git push`.
- Test only against a separate test database in Docker. Never the dev database, never Neon.
  Before running pytest, Alembic or a script, confirm which database it will connect to;
  the app and Alembic get their URLs from different places.
- Never read or print `.env`.

## Status (2026-12-20)
- Stages 1-5 are committed. Stage 6 (cleanup) is done, not yet committed.
- Still to do by the user: stamp and upgrade Neon and the local dev database (see README).
- Current state and known issues: `PROJECT_STATE.md`.

## Similarity
- Runs for notebooks and for `.py`, `.java`, `.cpp`, `.c`, `.js`, within one file type.
  `.html` is not compared.
- Notebook flags go into the grading prompt and copy cases get 0 marks.
- Source file flags are advisory: the model never sees them, marks do not change, and
  students must not see the status, reason or partner. Teachers see everything.

## Tests
- `cd backend && uv run pytest`, with `DATABASE_URL` pointing at a migrated, empty test
  database (migrate with `ALEMBIC_DATABASE_URL`).
- Blank the Gemini, Anthropic, Cloudinary and email variables so nothing external is called.
- TrustGrade was left untouched: its prompt text still says "notebook".
