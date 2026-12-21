"""Private memories, durable compaction and working context boundary."""
from alembic import op,context
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision='0007_three_level_memory'
down_revision='0006_agent_steps'
branch_labels=depends_on=None
OPTIONS=dict(mysql_engine='InnoDB',mysql_charset='utf8mb4',mysql_collate='utf8mb4_bin')
TIME=sa.DateTime().with_variant(mysql.DATETIME(fsp=6),'mysql')
TEXT=sa.Text().with_variant(mysql.LONGTEXT(),'mysql')


def upgrade():
    online=not context.is_offline_mode()
    columns={c['name']:c for c in sa.inspect(op.get_bind()).get_columns('conversations')} if online else {}
    for column in (sa.Column('memory_policy',sa.String(24),nullable=False,server_default='legacy_v1'),
                   sa.Column('working_archived_through_seq',sa.Integer(),nullable=False,server_default='0')):
        if column.name not in columns: op.add_column('conversations',column)
        elif not isinstance(columns[column.name]['type'],column.type._type_affinity) or columns[column.name]['nullable']:
            raise RuntimeError('Unexpected memory conversation column')
    # Migration schema is frozen here; never derive DDL from future application models.
    def create(name,*items):
        if online and sa.inspect(op.get_bind()).has_table(name):
            inspector=sa.inspect(op.get_bind())
            existing={c['name']:c for c in inspector.get_columns(name)}
            expected={c.name:c for c in items if isinstance(c,sa.Column)}
            if set(existing)!=set(expected): raise RuntimeError('Unexpected memory table columns')
            for key,column in expected.items():
                value=existing[key]
                if not isinstance(value['type'],column.type._type_affinity) or value['nullable']!=column.nullable:
                    raise RuntimeError('Unexpected memory table structure')
                if isinstance(column.type,sa.String) and value['type'].length!=column.type.length:
                    raise RuntimeError('Unexpected memory column length')
            if inspector.get_pk_constraint(name)['constrained_columns']!=[c.name for c in expected.values() if c.primary_key]:
                raise RuntimeError('Unexpected memory primary key')
            expected_unique={tuple(c._pending_colargs) for c in items if isinstance(c,sa.UniqueConstraint)}
            actual_unique={tuple(c['column_names']) for c in inspector.get_unique_constraints(name)}
            if expected_unique!=actual_unique: raise RuntimeError('Unexpected memory unique constraints')
            expected_fks={(tuple(c._pending_colargs),tuple(e.target_fullname for e in c.elements)) for c in items if isinstance(c,sa.ForeignKeyConstraint)}
            actual_fks={(tuple(c['constrained_columns']),tuple(c['referred_table']+'.'+field for field in c['referred_columns'])) for c in inspector.get_foreign_keys(name)}
            if expected_fks!=actual_fks: raise RuntimeError('Unexpected memory foreign keys')
            if op.get_bind().dialect.name=='mysql' and inspector.get_table_options(name).get('mysql_collate')!='utf8mb4_bin':
                raise RuntimeError('Unexpected memory collation')
            if op.get_bind().dialect.name=='mysql' and inspector.get_table_options(name).get('mysql_engine')!='InnoDB':
                raise RuntimeError('Unexpected memory engine')
            return
        op.create_table(name,*items,**OPTIONS)
    def col(name,type_,nullable=False,**kw): return sa.Column(name,type_,nullable=nullable,**kw)
    def s(name,n,nullable=False,**kw): return col(name,sa.String(n),nullable,**kw)
    def i(name): return col(name,sa.Integer())
    create('memory_user_states',s('user_id',64,primary_key=True),i('revision'),col('forget_before_by_key',sa.JSON()))
    create('memory_compactions',s('id',36,primary_key=True),s('user_id',64),s('conversation_id',36),s('created_by_run_id',36),
        i('expected_cursor'),i('target_cursor'),col('source_message_ids',sa.JSON()),s('source_hash',64),s('phase',16),
        col('draft',sa.JSON(),True),s('claim_token',36,True),col('lease_expires_at',TIME,True),i('attempt_count'),
        col('next_attempt_at',TIME,True),s('error_code',64,True),col('created_at',TIME),col('updated_at',TIME),
        sa.ForeignKeyConstraint(['conversation_id'],['conversations.id']),
        sa.ForeignKeyConstraint(['conversation_id','created_by_run_id'],['chat_runs.conversation_id','chat_runs.id']),
        sa.UniqueConstraint('conversation_id','expected_cursor',name='uq_memory_compaction_source'))
    create('memory_records',s('id',36,primary_key=True),s('user_id',64),s('kind',16),s('preference_key',64,True),s('value',80,True),
        col('text',TEXT),i('record_version'),i('revision'),s('basis',16,True),col('confidence',sa.Float(),True),s('status',16),
        s('compaction_id',36,True),s('supersedes_record_id',36,True),s('source_conversation_id',36,True),col('source_message_ids',sa.JSON()),
        s('source_hash',64),col('source_time',TIME),s('content_hash',64),s('embedding_profile',64),s('model_id',120),
        i('extraction_schema_version'),col('expires_at',TIME),col('deleted_at',TIME,True),col('created_at',TIME),col('updated_at',TIME),
        sa.ForeignKeyConstraint(['compaction_id'],['memory_compactions.id']),sa.ForeignKeyConstraint(['source_conversation_id'],['conversations.id']))
    create('memory_operations',s('id',36,primary_key=True),s('user_id',64),s('operation_kind',24),s('idempotency_key',36),
        s('payload_hash',64),s('target_record_id',36),s('phase',16),col('result',sa.JSON(),True),i('attempt_count'),
        col('next_attempt_at',TIME,True),s('error_code',64,True),sa.UniqueConstraint('user_id','idempotency_key',name='uq_memory_operation_key'))
    create('memory_access_audits',s('id',36,primary_key=True),s('user_id',64),s('run_id',36),s('conversation_id',36),
        s('consumer_id',80),s('action_kind',16),s('query_digest',64,True),i('result_count'),s('status',16),s('error_code',64,True),
        i('elapsed_ms'),col('created_at',TIME),sa.ForeignKeyConstraint(['conversation_id','run_id'],['chat_runs.conversation_id','chat_runs.id']))
    for table,name,fields in (
        ('memory_compactions','ix_memory_compaction_due',['phase','next_attempt_at','lease_expires_at']),
        ('memory_records','ix_memory_owner_kind_status',['user_id','kind','status','expires_at']),
        ('memory_records','ix_memory_owner_preference',['user_id','preference_key','status']),
        ('memory_operations','ix_memory_operation_due',['phase','next_attempt_at']),
        ('memory_access_audits','ix_memory_audit_run',['user_id','run_id','created_at'])):
        existing={x['name']:x for x in sa.inspect(op.get_bind()).get_indexes(table)} if online else {}
        if name not in existing: op.create_index(name,table,fields)
        elif existing[name]['column_names']!=fields: raise RuntimeError('Unexpected memory index')


def downgrade():
    for table in ('memory_access_audits','memory_operations','memory_records','memory_compactions','memory_user_states'):
        op.drop_table(table)
    op.drop_column('conversations','working_archived_through_seq')
    op.drop_column('conversations','memory_policy')
