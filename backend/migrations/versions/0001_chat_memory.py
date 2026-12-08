"""Initial conversation, run and message schema. Frozen independently of ORM models."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0001_chat_memory"
down_revision = None
branch_labels = None
depends_on = None
TIME = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")
TEXT = sa.Text().with_variant(mysql.LONGTEXT(), "mysql")
OPTIONS = {"mysql_engine":"InnoDB", "mysql_charset":"utf8mb4", "mysql_collate":"utf8mb4_bin"}


def upgrade():
    op.create_table("conversations",
        sa.Column("id",sa.String(36),primary_key=True), sa.Column("user_id",sa.String(64),nullable=False),
        sa.Column("title",sa.String(80),nullable=False), sa.Column("next_message_seq",sa.Integer(),nullable=False),
        sa.Column("context_version",sa.Integer(),nullable=False), sa.Column("active_run_id",sa.String(36)),
        sa.Column("summary_text",TEXT), sa.Column("summary_through_seq",sa.Integer(),nullable=False),
        sa.Column("summary_updated_at",TIME), sa.Column("created_at",TIME,nullable=False),
        sa.Column("updated_at",TIME,nullable=False), sa.Column("last_message_at",TIME), **OPTIONS)
    op.create_index("ix_conversation_owner_updated","conversations",["user_id","updated_at","id"])
    op.create_table("chat_runs",
        sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("conversation_id",sa.String(36),sa.ForeignKey("conversations.id"),nullable=False),
        sa.Column("user_id",sa.String(64),nullable=False), sa.Column("client_request_id",sa.String(36),nullable=False),
        sa.Column("payload_hash",sa.String(64),nullable=False), sa.Column("user_message_id",sa.String(36)),
        sa.Column("assistant_message_id",sa.String(36)), sa.Column("status",sa.String(16),nullable=False),
        sa.Column("lease_expires_at",TIME,nullable=False), sa.Column("model",sa.String(120)),
        sa.Column("usage",sa.JSON()), sa.Column("error_code",sa.String(64)), sa.Column("error_message",sa.String(300)),
        sa.Column("created_at",TIME,nullable=False), sa.Column("started_at",TIME), sa.Column("updated_at",TIME,nullable=False),
        sa.Column("finished_at",TIME),
        sa.UniqueConstraint("conversation_id","client_request_id",name="uq_run_client_request"),
        sa.UniqueConstraint("conversation_id","id",name="uq_run_conversation_id"), **OPTIONS)
    op.create_index("ix_run_status_lease","chat_runs",["status","lease_expires_at"])
    op.create_table("messages",
        sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("conversation_id",sa.String(36),sa.ForeignKey("conversations.id"),nullable=False),
        sa.Column("run_id",sa.String(36),nullable=False), sa.Column("seq",sa.Integer(),nullable=False),
        sa.Column("role",sa.String(16),nullable=False), sa.Column("content",TEXT,nullable=False),
        sa.Column("status",sa.String(16),nullable=False), sa.Column("metadata",sa.JSON()),
        sa.Column("created_at",TIME,nullable=False), sa.Column("updated_at",TIME,nullable=False),
        sa.UniqueConstraint("conversation_id","seq",name="uq_message_seq"),
        sa.ForeignKeyConstraint(["conversation_id","run_id"],["chat_runs.conversation_id","chat_runs.id"]), **OPTIONS)


def downgrade():
    op.drop_table("messages")
    op.drop_table("chat_runs")
    op.drop_table("conversations")
