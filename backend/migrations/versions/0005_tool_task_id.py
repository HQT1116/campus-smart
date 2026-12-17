"""Correlate tool audits with bounded multi-agent tasks; legacy calls stay null."""
from alembic import op
import sqlalchemy as sa

revision = '0005_tool_task_id'
down_revision = '0004_business'
branch_labels = depends_on = None


def upgrade():
    op.add_column('tool_calls',sa.Column('task_id',sa.String(8),nullable=True))
    op.create_index('ix_tool_run_task_created','tool_calls',['run_id','task_id','created_at','id'])


def downgrade():
    op.drop_index('ix_tool_run_task_created',table_name='tool_calls')
    op.drop_column('tool_calls','task_id')
