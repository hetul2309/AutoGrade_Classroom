"""security_scan

Adds submissions.scan_status / scan_score / scan_detail / scanned_at and
grades.flag_type. Adds columns only: no existing row is updated or deleted.
Existing submissions read as "unscanned" through the column default.

Revision ID: c3e9f1a47d58
Revises: b2d5a8e31c42
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c3e9f1a47d58'
down_revision: Union[str, None] = 'b2d5a8e31c42'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(table: str) -> set:
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    present = _columns('submissions')
    for column in (
        sa.Column('scan_status', sa.String(16), nullable=False, server_default='unscanned'),
        sa.Column('scan_score', sa.Float(), nullable=True),
        sa.Column('scan_detail', sa.Text(), nullable=True),
        sa.Column('scanned_at', sa.DateTime(timezone=True), nullable=True),
    ):
        if column.name not in present:
            op.add_column('submissions', column)
    if 'flag_type' not in _columns('grades'):
        op.add_column('grades', sa.Column('flag_type', sa.String(16), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('grades') as batch:
        batch.drop_column('flag_type')
    with op.batch_alter_table('submissions') as batch:
        for name in ('scanned_at', 'scan_detail', 'scan_score', 'scan_status'):
            batch.drop_column(name)
