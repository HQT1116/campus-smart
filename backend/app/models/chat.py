from datetime import datetime
from sqlalchemy import String, Text, Integer, DateTime, ForeignKey, ForeignKeyConstraint, UniqueConstraint, Index, JSON
from sqlalchemy.dialects.mysql import LONGTEXT, DATETIME
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

TEXT = Text().with_variant(LONGTEXT(), "mysql")
TIME = DateTime().with_variant(DATETIME(fsp=6), "mysql")


def utcnow():
    return datetime.utcnow()


class Base(DeclarativeBase):
    pass


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (Index("ix_conversation_owner_updated", "user_id", "updated_at", "id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(80), default="新对话")
    next_message_seq: Mapped[int] = mapped_column(Integer, default=1)
    context_version: Mapped[int] = mapped_column(Integer, default=0)
    memory_policy: Mapped[str] = mapped_column(String(24),default='legacy_v1',server_default='legacy_v1')
    working_archived_through_seq: Mapped[int] = mapped_column(Integer,default=0,server_default='0')
    active_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    summary_text: Mapped[str | None] = mapped_column(TEXT, nullable=True)
    summary_through_seq: Mapped[int] = mapped_column(Integer, default=0)
    summary_updated_at: Mapped[datetime | None] = mapped_column(TIME, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIME, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TIME, default=utcnow)
    last_message_at: Mapped[datetime | None] = mapped_column(TIME, nullable=True)


class ChatRun(Base):
    __tablename__ = "chat_runs"
    __table_args__ = (
        UniqueConstraint("conversation_id", "client_request_id", name="uq_run_client_request"),
        UniqueConstraint("conversation_id", "id", name="uq_run_conversation_id"),
        Index("ix_run_status_lease", "status", "lease_expires_at"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"))
    user_id: Mapped[str] = mapped_column(String(64))
    client_request_id: Mapped[str] = mapped_column(String(36))
    payload_hash: Mapped[str] = mapped_column(String(64))
    payload_hash_version: Mapped[int] = mapped_column(Integer, default=2, server_default="1")
    user_message_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    assistant_message_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    lease_expires_at: Mapped[datetime] = mapped_column(TIME)
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    usage: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIME, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(TIME, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(TIME, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(TIME, nullable=True)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "seq", name="uq_message_seq"),
        ForeignKeyConstraint(["conversation_id", "run_id"], ["chat_runs.conversation_id", "chat_runs.id"]),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"))
    run_id: Mapped[str] = mapped_column(String(36))
    seq: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(TEXT, default="")
    status: Mapped[str] = mapped_column(String(16))
    message_metadata: Mapped[dict | None] = mapped_column("metadata", JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIME, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TIME, default=utcnow)

