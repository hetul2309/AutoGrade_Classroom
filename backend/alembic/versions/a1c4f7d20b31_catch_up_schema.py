"""catch_up_schema

Brings a database at the initial revision up to the models as they were before
single-file submissions. Every table, column, index and enum is checked first, so
it is safe on databases that create_all or the old scripts already changed.

Revision ID: a1c4f7d20b31
Revises: 9189970e1a0d
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'a1c4f7d20b31'
down_revision: Union[str, None] = '9189970e1a0d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


INVITATION_STATUSES = ('pending', 'accepted', 'declined')


def _timestamp(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _fk(name: str, target: str, ondelete: str = 'CASCADE', nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey(target, ondelete=ondelete), nullable=nullable)


def _new_tables():
    """Tables the initial revision never created, in dependency order."""
    invitation_status = sa.Enum(*INVITATION_STATUSES, name='invitation_status').with_variant(
        postgresql.ENUM(*INVITATION_STATUSES, name='invitation_status', create_type=False),
        'postgresql',
    )
    return [
        ('classes', [
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('name', sa.String(255), nullable=False),
            sa.Column('section', sa.String(255), nullable=False),
            sa.Column('code', sa.String(10), nullable=False),
            sa.Column('color', sa.String(100), nullable=False),
            _fk('teacher_id', 'students.id'),
            _timestamp('created_at'),
        ], {'id': False, 'code': True, 'teacher_id': False}),
        ('class_enrollments', [
            sa.Column('id', sa.Integer(), primary_key=True),
            _fk('class_id', 'classes.id'),
            _fk('student_id', 'students.id'),
            _timestamp('enrolled_at'),
            sa.UniqueConstraint('class_id', 'student_id', name='uq_class_student'),
        ], {'id': False, 'class_id': False, 'student_id': False}),
        ('class_teachers', [
            sa.Column('id', sa.Integer(), primary_key=True),
            _fk('class_id', 'classes.id'),
            _fk('teacher_id', 'students.id'),
            _timestamp('added_at'),
            sa.UniqueConstraint('class_id', 'teacher_id', name='uq_class_co_teacher'),
        ], {'id': False, 'class_id': False, 'teacher_id': False}),
        ('teacher_invitations', [
            sa.Column('id', sa.Integer(), primary_key=True),
            _fk('class_id', 'classes.id'),
            _fk('inviter_id', 'students.id'),
            _fk('invitee_id', 'students.id'),
            sa.Column('status', invitation_status, nullable=False),
            _timestamp('created_at'),
            sa.Column('responded_at', sa.DateTime(timezone=True), nullable=True),
        ], {'id': False, 'class_id': False, 'inviter_id': False, 'invitee_id': False, 'status': False}),
        ('user_notifications', [
            sa.Column('id', sa.Integer(), primary_key=True),
            _fk('user_id', 'students.id'),
            sa.Column('type', sa.String(50), nullable=False),
            sa.Column('title', sa.String(255), nullable=False),
            sa.Column('message', sa.Text(), nullable=False),
            sa.Column('is_read', sa.Boolean(), nullable=False),
            _fk('invitation_id', 'teacher_invitations.id', nullable=True),
            _fk('class_id', 'classes.id', nullable=True),
            _timestamp('created_at'),
        ], {'id': False, 'user_id': False, 'type': False, 'invitation_id': False, 'class_id': False}),
    ]


def _new_columns():
    """Columns the initial revision lacks on its own tables."""
    return {
        'students': [
            sa.Column('first_name', sa.String(100), nullable=True),
            sa.Column('last_name', sa.String(100), nullable=True),
            sa.Column('student_id_str', sa.String(100), nullable=True),
            sa.Column('avatar_url', sa.String(500), nullable=True),
            sa.Column('profile_completed', sa.Boolean(), nullable=False, server_default=sa.true()),
        ],
        'assignments': [
            sa.Column('class_id', sa.Integer(), nullable=True),
            sa.Column('llm_prompt', sa.Text(), nullable=True),
            sa.Column('plagiarism_policy', sa.Text(), nullable=True),
            sa.Column('results_published', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('attachment_path', sa.String(500), nullable=True),
            sa.Column('attachment_name', sa.String(255), nullable=True),
            sa.Column('cloudinary_url', sa.String(500), nullable=True),
            sa.Column('cloudinary_public_id', sa.String(255), nullable=True),
        ],
        'submissions': [
            sa.Column('cloudinary_url', sa.String(500), nullable=True),
            sa.Column('cloudinary_public_id', sa.String(255), nullable=True),
        ],
    }


def _create_missing_index(table: str, column: str, unique: bool) -> None:
    name = f'ix_{table}_{column}'
    if name not in {index['name'] for index in sa.inspect(op.get_bind()).get_indexes(table)}:
        op.create_index(name, table, [column], unique=unique)


def upgrade() -> None:
    bind = op.get_bind()

    if bind.dialect.name == 'postgresql':
        postgresql.ENUM(*INVITATION_STATUSES, name='invitation_status').create(bind, checkfirst=True)

    for table, columns, indexes in _new_tables():
        if not sa.inspect(bind).has_table(table):
            op.create_table(table, *columns)
        else:
            present = {c['name'] for c in sa.inspect(bind).get_columns(table)}
            for column in columns:
                if isinstance(column, sa.Column) and column.name not in present:
                    op.add_column(table, column)
        for column_name, unique in indexes.items():
            _create_missing_index(table, column_name, unique)

    for table, columns in _new_columns().items():
        present = {c['name'] for c in sa.inspect(bind).get_columns(table)}
        missing = [c for c in columns if c.name not in present]
        if not missing:
            continue
        # Batch mode because SQLite cannot add a foreign key to an existing table.
        with op.batch_alter_table(table) as batch:
            for column in missing:
                batch.add_column(column)
            if table == 'assignments' and 'class_id' not in present:
                batch.create_foreign_key(
                    'assignments_class_id_fkey', 'classes', ['class_id'], ['id'],
                    ondelete='SET NULL',
                )

    _create_missing_index('assignments', 'class_id', False)


def downgrade() -> None:
    # Intentionally empty: this revision cannot tell what it added from what was
    # already there, so dropping anything could destroy existing data.
    pass
