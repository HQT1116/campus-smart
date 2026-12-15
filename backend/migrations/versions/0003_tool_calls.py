"""Durable, redacted query-tool audit."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = '0003_tool_calls'
down_revision = '0002_rag'
branch_labels = None
depends_on = None
TIME = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql')


def upgrade():
    op.create_table('tool_calls',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('conversation_id', sa.String(36), nullable=False),
        sa.Column('run_id', sa.String(36), nullable=False),
        sa.Column('user_id', sa.String(64), nullable=False),
        sa.Column('tool_name', sa.String(64), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('arguments_summary', sa.JSON(), nullable=False),
        sa.Column('result_summary', sa.JSON()),
        sa.Column('elapsed_ms', sa.Integer(), nullable=False),
        sa.Column('error_code', sa.String(64)), sa.Column('error_type', sa.String(64)),
        sa.Column('created_at', TIME, nullable=False), sa.Column('finished_at', TIME),
        sa.ForeignKeyConstraint(['conversation_id', 'run_id'], ['chat_runs.conversation_id', 'chat_runs.id']),
        mysql_engine='InnoDB', mysql_charset='utf8mb4', mysql_collate='utf8mb4_bin')
    op.create_index('ix_tool_run_created', 'tool_calls', ['run_id', 'created_at', 'id'])
    op.create_index('ix_tool_status', 'tool_calls', ['status'])


def downgrade():
    op.drop_table('tool_calls')
