"""single_file_submissions

Adds assignments.allowed_file_types and submissions.original_filename / file_type,
and backfills existing submissions (all of which are notebooks).

Revision ID: b2d5a8e31c42
Revises: a1c4f7d20b31
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b2d5a8e31c42'
down_revision: Union[str, None] = 'a1c4f7d20b31'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(table: str) -> set:
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


# One statement, portable across PostgreSQL and SQLite. In the inner query,
# backslashes become "/" and rtrim() removes every trailing non-"/" character,
# which leaves the directory; whatever follows it is the file name. The prefix
# added at upload time is then stripped.
BACKFILL = r"""
UPDATE submissions
SET file_type = '.ipynb',
    original_filename = COALESCE(submissions.original_filename, NULLIF(substr(
        CASE
            WHEN substr(src.name, 1, length(src.long_prefix)) = src.long_prefix
                THEN substr(src.name, length(src.long_prefix) + 1)
            WHEN substr(src.name, 1, length(src.short_prefix)) = src.short_prefix
                THEN substr(src.name, length(src.short_prefix) + 1)
            ELSE src.name
        END, 1, 255), ''))
FROM (
    SELECT id,
           substr(path, length(rtrim(path, replace(path, '/', ''))) + 1) AS name,
           'assignment_' || CAST(assignment_id AS TEXT) || '_'
               || CAST(student_id AS TEXT) || '_' AS long_prefix,
           'student_' || CAST(student_id AS TEXT) || '_' AS short_prefix
    FROM (
        SELECT id, student_id, assignment_id, replace(file_path, '\', '/') AS path
        FROM submissions
        WHERE file_type IS NULL
    ) AS normalised
) AS src
WHERE submissions.id = src.id
"""


def upgrade() -> None:
    if 'allowed_file_types' not in _columns('assignments'):
        op.add_column('assignments', sa.Column(
            'allowed_file_types', sa.String(100), nullable=False, server_default='.ipynb',
            comment='Comma-separated file extensions students may submit',
        ))

    present = _columns('submissions')
    if 'original_filename' not in present:
        op.add_column('submissions', sa.Column('original_filename', sa.String(255), nullable=True))
    if 'file_type' not in present:
        op.add_column('submissions', sa.Column('file_type', sa.String(16), nullable=True))

    op.execute(BACKFILL)


def downgrade() -> None:
    with op.batch_alter_table('submissions') as batch:
        batch.drop_column('file_type')
        batch.drop_column('original_filename')
    with op.batch_alter_table('assignments') as batch:
        batch.drop_column('allowed_file_types')
