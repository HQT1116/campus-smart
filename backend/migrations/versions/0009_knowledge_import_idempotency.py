"""Persist document import idempotency and recovery state."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0009_knowledge_import"
down_revision = "0008_profile_memory"
branch_labels = None
depends_on = None
TIME = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")
OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_bin"}


def upgrade():
    op.create_table(
        "knowledge_imports",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("idempotency_key", sa.String(36), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column("source_key", sa.String(191), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("source_url", sa.String(2000), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("document_id", sa.String(36), nullable=True),
        sa.Column("version_id", sa.String(36), nullable=True),
        sa.Column("version", sa.Integer(), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("created_at", TIME, nullable=False),
        sa.Column("completed_at", TIME, nullable=True),
        sa.UniqueConstraint("idempotency_key", name="uq_knowledge_import_idempotency"),
        **OPTIONS,
    )
    op.create_index("ix_knowledge_import_status_created", "knowledge_imports", ["status", "created_at"])


def downgrade():
    op.drop_table("knowledge_imports")
