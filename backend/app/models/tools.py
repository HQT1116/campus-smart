from sqlalchemy import String, Integer, ForeignKeyConstraint, Index, JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.models.chat import Base, TIME, utcnow
from datetime import datetime


class ToolCall(Base):
    __tablename__ = 'tool_calls'
    __table_args__ = (
        ForeignKeyConstraint(['conversation_id', 'run_id'], ['chat_runs.conversation_id', 'chat_runs.id']),
        Index('ix_tool_run_created', 'run_id', 'created_at', 'id'),
        Index('ix_tool_run_task_created', 'run_id', 'task_id', 'created_at', 'id'),
        Index('ix_tool_status', 'status'),
        Index('ix_tool_run_task_step', 'run_id', 'task_id', 'step_no', 'created_at', 'id'),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(String(36))
    run_id: Mapped[str] = mapped_column(String(36))
    task_id: Mapped[str | None] = mapped_column(String(8), nullable=True)
    step_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    user_id: Mapped[str] = mapped_column(String(64))
    tool_name: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    arguments_summary: Mapped[dict] = mapped_column(JSON)
    result_summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    elapsed_ms: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIME, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(TIME, nullable=True)
