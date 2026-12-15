"""Persistent simulated business, immutable previews and atomic audit."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = '0004_business'
down_revision = '0003_tool_calls'
branch_labels = depends_on = None
TIME = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql')
OPTIONS = dict(mysql_engine='InnoDB', mysql_charset='utf8mb4', mysql_collate='utf8mb4_bin')


def upgrade():
    op.create_table('venues', sa.Column('id',sa.String(64),primary_key=True),
        sa.Column('name',sa.String(100),nullable=False), sa.Column('type',sa.String(32),nullable=False), **OPTIONS)
    op.bulk_insert(sa.table('venues',sa.column('id',sa.String),sa.column('name',sa.String),sa.column('type',sa.String)), [
        dict(id='gym-a',name='东区体育馆',type='gym'),dict(id='court-b',name='网球场 B',type='court')])
    op.create_table('business_drafts',
        sa.Column('conversation_id',sa.String(36),sa.ForeignKey('conversations.id'),primary_key=True),
        sa.Column('kind',sa.String(16),primary_key=True),sa.Column('user_id',sa.String(64),nullable=False),
        sa.Column('fields',sa.JSON(),nullable=False), **OPTIONS)
    op.create_table('business_previews',sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('user_id',sa.String(64),nullable=False),
        sa.Column('conversation_id',sa.String(36),sa.ForeignKey('conversations.id')),
        sa.Column('kind',sa.String(16),nullable=False),sa.Column('status',sa.String(24),nullable=False),
        sa.Column('fields',sa.JSON(),nullable=False),sa.Column('result',sa.JSON()),
        sa.Column('idempotency_key',sa.String(64)),sa.Column('created_at',TIME,nullable=False),
        sa.Column('expires_at',TIME,nullable=False),sa.UniqueConstraint('user_id','idempotency_key',name='uq_business_key'), **OPTIONS)
    op.create_index('ix_preview_owner_created','business_previews',['user_id','created_at','id'])
    op.create_table('reservations',sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('user_id',sa.String(64),nullable=False),
        sa.Column('preview_id',sa.String(36),sa.ForeignKey('business_previews.id'),nullable=False,unique=True),
        sa.Column('venue_id',sa.String(64),sa.ForeignKey('venues.id'),nullable=False),
        sa.Column('date',sa.String(10),nullable=False),sa.Column('start_time',sa.String(5),nullable=False),
        sa.Column('end_time',sa.String(5),nullable=False),sa.Column('status',sa.String(16),nullable=False),
        sa.Column('created_at',TIME,nullable=False),sa.UniqueConstraint('venue_id','date','start_time',name='uq_reservation_slot'), **OPTIONS)
    op.create_index('ix_reservation_owner','reservations',['user_id','id'])
    op.create_table('bills',sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('user_id',sa.String(64),nullable=False),
        sa.Column('preview_id',sa.String(36),sa.ForeignKey('business_previews.id'),nullable=False,unique=True),
        sa.Column('bill_type',sa.String(32),nullable=False),sa.Column('amount',sa.Numeric(12,2),nullable=False),
        sa.Column('due_date',sa.String(10),nullable=False),sa.Column('status',sa.String(16),nullable=False),
        sa.Column('created_at',TIME,nullable=False), **OPTIONS)
    op.create_index('ix_bill_owner','bills',['user_id','id'])
    op.create_table('business_events',sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('user_id',sa.String(64),nullable=False),
        sa.Column('preview_id',sa.String(36),sa.ForeignKey('business_previews.id'),nullable=False),
        sa.Column('kind',sa.String(16),nullable=False),sa.Column('action',sa.String(16),nullable=False),
        sa.Column('result_id',sa.String(36)),sa.Column('created_at',TIME,nullable=False), **OPTIONS)


def downgrade():
    for name in ['business_events','bills','reservations','business_previews','business_drafts','venues']:
        op.drop_table(name)
