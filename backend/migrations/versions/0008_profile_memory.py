"""Durable five-episode profile aggregation; no model calls or data rewrites."""
from alembic import op,context
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision='0008_profile_memory'
down_revision='0007_three_level_memory'
branch_labels=depends_on=None
TIME=sa.DateTime().with_variant(mysql.DATETIME(fsp=6),'mysql')


def upgrade():
    columns=(
        sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('user_id',sa.String(64),nullable=False),
        sa.Column('compaction_ids',sa.JSON(),nullable=False),
        sa.Column('source_hash',sa.String(64),nullable=False),
        sa.Column('phase',sa.String(16),nullable=False),
        sa.Column('draft',sa.JSON(),nullable=True),
        sa.Column('claim_token',sa.String(36),nullable=True),
        sa.Column('lease_expires_at',TIME,nullable=True),
        sa.Column('attempt_count',sa.Integer(),nullable=False),
        sa.Column('next_attempt_at',TIME,nullable=True),
        sa.Column('error_code',sa.String(64),nullable=True),
        sa.Column('created_at',TIME,nullable=False),
        sa.Column('updated_at',TIME,nullable=False))
    online=not context.is_offline_mode()
    inspector=sa.inspect(op.get_bind()) if online else None
    if inspector is not None and inspector.has_table('memory_profile_jobs'):
        existing={c['name']:c for c in inspector.get_columns('memory_profile_jobs')}
        if set(existing)!={c.name for c in columns}: raise RuntimeError('Unexpected profile table columns')
        for col in columns:
            value=existing[col.name]
            if (not isinstance(value['type'],col.type._type_affinity) or value['nullable']!=col.nullable
                or (isinstance(col.type,sa.String) and value['type'].length!=col.type.length)):
                raise RuntimeError('Unexpected profile table structure')
        if inspector.get_pk_constraint('memory_profile_jobs')['constrained_columns']!=['id']:
            raise RuntimeError('Unexpected profile primary key')
        if inspector.get_unique_constraints('memory_profile_jobs') or inspector.get_foreign_keys('memory_profile_jobs'):
            raise RuntimeError('Unexpected profile constraints')
        if op.get_bind().dialect.name=='mysql':
            options=inspector.get_table_options('memory_profile_jobs')
            if options.get('mysql_collate')!='utf8mb4_bin' or options.get('mysql_engine')!='InnoDB':
                raise RuntimeError('Unexpected profile storage options')
    else:
        op.create_table('memory_profile_jobs',*columns,
            mysql_engine='InnoDB',mysql_charset='utf8mb4',mysql_collate='utf8mb4_bin')
    indexes={i['name']:i for i in sa.inspect(op.get_bind()).get_indexes('memory_profile_jobs')} if online else {}
    fields=['user_id','phase','next_attempt_at','lease_expires_at']
    if 'ix_memory_profile_due' not in indexes: op.create_index('ix_memory_profile_due','memory_profile_jobs',fields)
    elif indexes['ix_memory_profile_due']['column_names']!=fields: raise RuntimeError('Unexpected profile index')
    for table in ('memory_compactions','memory_records'):
        existing={c['name']:c for c in sa.inspect(op.get_bind()).get_columns(table)} if online else {}
        fks=sa.inspect(op.get_bind()).get_foreign_keys(table) if online else []
        column=existing.get('profile_job_id')
        if column and (not isinstance(column['type'],sa.String) or column['type'].length!=36 or not column['nullable']):
            raise RuntimeError('Unexpected profile reference column')
        matches=[f for f in fks if 'profile_job_id' in f['constrained_columns']]
        if matches and (len(matches)!=1 or matches[0]['constrained_columns']!=['profile_job_id']
            or matches[0]['referred_table']!='memory_profile_jobs' or matches[0]['referred_columns']!=['id']
            or matches[0]['name']!='fk_'+table+'_profile'):
            raise RuntimeError('Unexpected profile foreign key')
        if column and matches: continue
        with op.batch_alter_table(table) as batch:
            if not column: batch.add_column(sa.Column('profile_job_id',sa.String(36),nullable=True))
            if not matches: batch.create_foreign_key('fk_'+table+'_profile','memory_profile_jobs',['profile_job_id'],['id'])


def downgrade():
    for table in ('memory_records','memory_compactions'):
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint('fk_'+table+'_profile',type_='foreignkey')
            batch.drop_column('profile_job_id')
    op.drop_table('memory_profile_jobs')
