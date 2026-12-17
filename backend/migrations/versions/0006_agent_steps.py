"""Audited bounded ReAct steps; legacy tool calls retain nullable correlation."""
from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = '0006_agent_steps'
down_revision = '0005_tool_task_id'
branch_labels = depends_on = None
OPTIONS = dict(mysql_engine='InnoDB',mysql_charset='utf8mb4',mysql_collate='utf8mb4_bin')


def ensure_index(table,name,columns,online):
    indexes={item['name']:item for item in sa.inspect(op.get_bind()).get_indexes(table)} if online else {}
    if name in indexes:
        if indexes[name]['column_names']!=columns or indexes[name]['unique']:
            raise RuntimeError(f'Unexpected existing index: {name}')
    else:
        op.create_index(name,table,columns)


def validate_existing_steps(columns):
    inspector=sa.inspect(op.get_bind())
    existing={column['name']:column for column in inspector.get_columns('agent_steps')}
    if set(existing)!={column.name for column in columns}:
        raise RuntimeError('Unexpected existing agent_steps columns')
    for column in columns:
        actual=existing[column.name]
        if not isinstance(actual['type'],column.type._type_affinity) or actual['nullable']!=column.nullable:
            raise RuntimeError('Unexpected existing agent_steps column type')
        if isinstance(column.type,sa.String) and actual['type'].length!=column.type.length:
            raise RuntimeError('Unexpected existing agent_steps column length')
    if inspector.get_pk_constraint('agent_steps')['constrained_columns']!=['id']:
        raise RuntimeError('Unexpected existing agent_steps primary key')
    unique=inspector.get_unique_constraints('agent_steps')
    if not any(item['name']=='uq_agent_step_identity' and item['column_names']==['run_id','task_id','step_no'] for item in unique):
        raise RuntimeError('Unexpected existing agent_steps unique constraint')
    foreign=inspector.get_foreign_keys('agent_steps')
    if len(foreign)!=1 or foreign[0]['constrained_columns']!=['conversation_id','run_id'] or foreign[0]['referred_table']!='chat_runs' or foreign[0]['referred_columns']!=['conversation_id','id']:
        raise RuntimeError('Unexpected existing agent_steps foreign key')
    if op.get_bind().dialect.name=='mysql':
        options=inspector.get_table_options('agent_steps')
        if options.get('mysql_engine')!='InnoDB' or options.get('mysql_collate')!='utf8mb4_bin':
            raise RuntimeError('Unexpected existing agent_steps table options')
        if any(getattr(existing[name]['type'],'fsp',None)!=6 for name in ('created_at','finished_at')):
            raise RuntimeError('Unexpected existing agent_steps time precision')


def upgrade():
    online=not context.is_offline_mode()
    existing={column['name']:column for column in sa.inspect(op.get_bind()).get_columns('tool_calls')} if online else {}
    if 'step_no' in existing:
        column=existing['step_no']
        if not isinstance(column['type'],sa.Integer) or not column['nullable']:
            raise RuntimeError('Unexpected existing tool_calls.step_no')
    else:
        op.add_column('tool_calls',sa.Column('step_no',sa.Integer(),nullable=True))
    ensure_index('tool_calls','ix_tool_run_task_step',['run_id','task_id','step_no','created_at','id'],online)
    columns=[
        sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('run_id',sa.String(36),nullable=False),
        sa.Column('conversation_id',sa.String(36),nullable=False),
        sa.Column('user_id',sa.String(64),nullable=False),
        sa.Column('task_id',sa.String(8),nullable=False),
        sa.Column('step_no',sa.Integer(),nullable=False),
        sa.Column('action_kind',sa.String(16),nullable=False),
        sa.Column('action_name',sa.String(64),nullable=False),
        sa.Column('status',sa.String(16),nullable=False),
        sa.Column('safe_summary',sa.JSON(),nullable=False),
        sa.Column('error_code',sa.String(64),nullable=True),
        sa.Column('elapsed_ms',sa.Integer(),nullable=False),
        sa.Column('created_at',sa.DateTime().with_variant(mysql.DATETIME(fsp=6),'mysql'),nullable=False),
        sa.Column('finished_at',sa.DateTime().with_variant(mysql.DATETIME(fsp=6),'mysql'),nullable=True)]
    if online and sa.inspect(op.get_bind()).has_table('agent_steps'):
        validate_existing_steps(columns)
    else:
        op.create_table('agent_steps',*columns,
            sa.ForeignKeyConstraint(['conversation_id','run_id'],['chat_runs.conversation_id','chat_runs.id']),
            sa.UniqueConstraint('run_id','task_id','step_no',name='uq_agent_step_identity'),**OPTIONS)
    ensure_index('agent_steps','ix_agent_step_run',['run_id','task_id','step_no'],online)


def downgrade():
    op.drop_index('ix_agent_step_run',table_name='agent_steps')
    op.drop_table('agent_steps')
    op.drop_index('ix_tool_run_task_step',table_name='tool_calls')
    op.drop_column('tool_calls','step_no')
