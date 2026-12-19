@AGENTS.md

# AutoGrade 2.0: single-file submissions

## Hard rules
- Git commits and pushes are the user's to make. Never run `git commit` or `git push`.
- Test only against a separate test database in Docker. Never the dev database, never Neon.
  Before running pytest, Alembic or a script, confirm which database it will connect to;
  the app and Alembic get their URLs from different places.
- Never read or print `.env`.

## Status (2026-12-20)
- Stage 1 (database and schemas) is done and committed, but not applied to any real database.
- Stage 2 (upload validation and downloads) and Stage 3 (grading every file type) are done,
  not yet committed.
- Still to do by the user: stamp and upgrade Neon and the local dev database (see README).
- Left: Stage 4 onwards, including the frontend (still offers only `.ipynb`) and similarity
  for source files (Stage 5).

## For the next stage
- Similarity runs only for `.ipynb`. Until Stage 5, `_parse_grade_result` also clears any
  flag the model sets on a source file; revisit both together.
- TrustGrade was left untouched: its prompt text still says "notebook".
- Already failing before Stage 1: `test_student_blocked_from_admin_endpoints` and
  `test_renamed_variable_plagiarism_caught`.
- Blank the Gemini, Anthropic, Cloudinary and email variables when running tests, so nothing
  external is called.
