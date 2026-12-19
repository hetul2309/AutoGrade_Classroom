@AGENTS.md

# AutoGrade 2.0: single-file submissions

## Hard rules
- Git commits and pushes are the user's to make. Never run `git commit` or `git push`.
- Test only against a separate test database in Docker. Never the dev database, never Neon.
  Before running pytest, Alembic or a script, confirm which database it will connect to;
  the app and Alembic get their URLs from different places.
- Never read or print `.env`.

## Status (2026-12-19)
- Stage 1 (database and schemas) is done, not yet committed or applied to any real database.
- Still to do by the user: stamp and upgrade Neon and the local dev database (see README).
- Next stages: upload endpoints, pipeline, similarity, frontend.

## For the next stage
- Upload endpoints don't set `original_filename` or `file_type` yet, and don't enforce
  `allowed_file_types`. Set `original_filename` after `file_path`, which clears it.
- Already failing before Stage 1: `test_student_blocked_from_admin_endpoints` and
  `test_renamed_variable_plagiarism_caught`.
- Blank the Gemini, Cloudinary and email variables when running tests, so nothing
  external is called.
