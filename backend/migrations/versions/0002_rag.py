"""Versioned public knowledge and chat payload hash scheme."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0002_rag"
down_revision = "0001_chat_memory"
branch_labels = None
depends_on = None
TIME = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")
TEXT = sa.Text().with_variant(mysql.LONGTEXT(), "mysql")
OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_bin"}


def upgrade():
    op.add_column("chat_runs", sa.Column("payload_hash_version", sa.Integer(), nullable=False, server_default="1"))
    op.create_table("knowledge_bases",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("embedding_profile", sa.String(64), nullable=False), **OPTIONS)
    op.create_table("knowledge_documents",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("knowledge_base_id", sa.String(64), sa.ForeignKey("knowledge_bases.id"), nullable=False),
        sa.Column("source_key", sa.String(191), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("source_url", sa.String(2000)),
        sa.Column("active_version_id", sa.String(36)),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", TIME, nullable=False), sa.Column("updated_at", TIME, nullable=False),
        sa.UniqueConstraint("knowledge_base_id", "source_key", name="uq_knowledge_source"), **OPTIONS)
    op.create_table("knowledge_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("knowledge_documents.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("source_hash", sa.String(64), nullable=False),
        sa.Column("pipeline_fingerprint", sa.String(64), nullable=False),
        sa.Column("embedding_profile", sa.String(64), nullable=False),
        sa.Column("title", sa.String(200), nullable=False), sa.Column("source_url", sa.String(2000)),
        sa.Column("status", sa.String(16), nullable=False), sa.Column("error_code", sa.String(64)),
        sa.Column("config_snapshot", sa.JSON(), nullable=False), sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("import_lease_expires_at", TIME, nullable=False),
        sa.Column("created_at", TIME, nullable=False), sa.Column("published_at", TIME),
        sa.UniqueConstraint("document_id", "version", name="uq_knowledge_version"), **OPTIONS)
    op.create_index("ix_knowledge_import_lease", "knowledge_versions", ["status", "import_lease_expires_at"])
    op.create_table("knowledge_chunks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("version_id", sa.String(36), sa.ForeignKey("knowledge_versions.id"), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", TEXT, nullable=False), sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("heading_path", sa.JSON(), nullable=False),
        sa.Column("line_start", sa.Integer()), sa.Column("line_end", sa.Integer()),
        sa.Column("page_start", sa.Integer()), sa.Column("page_end", sa.Integer()),
        sa.Column("previous_chunk_id", sa.String(36)), sa.Column("next_chunk_id", sa.String(36)),
        sa.UniqueConstraint("version_id", "chunk_index", name="uq_knowledge_chunk_index"), **OPTIONS)


def downgrade():
    op.drop_table("knowledge_chunks")
    op.drop_table("knowledge_versions")
    op.drop_table("knowledge_documents")
    op.drop_table("knowledge_bases")
    op.drop_column("chat_runs", "payload_hash_version")
