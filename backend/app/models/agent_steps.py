from datetime import datetime
from sqlalchemy import String, Integer, ForeignKeyConstraint, Index, JSON, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.models.chat import Base, TIME, utcnow


class AgentStep(Base):
    __tablename__ = 'agent_steps'
    __table_args__ = (
        ForeignKeyConstraint(['conversation_id','run_id'], ['chat_runs.conversation_id','chat_runs.id']),
        UniqueConstraint('run_id','task_id','step_no',name='uq_agent_step_identity'),
        Index('ix_agent_step_run','run_id','task_id','step_no'),
    )
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    run_id: Mapped[str] = mapped_column(String(36))
    conversation_id: Mapped[str] = mapped_column(String(36))
    user_id: Mapped[str] = mapped_column(String(64))
    task_id: Mapped[str] = mapped_column(String(8))
    step_no: Mapped[int] = mapped_column(Integer)
    action_kind: Mapped[str] = mapped_column(String(16))
    action_name: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    safe_summary: Mapped[dict] = mapped_column(JSON)
    error_code: Mapped[str | None] = mapped_column(String(64),nullable=True)
    elapsed_ms: Mapped[int] = mapped_column(Integer,default=0)
    created_at: Mapped[datetime] = mapped_column(TIME,default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(TIME,nullable=True)
