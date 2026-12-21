from sqlalchemy import String, Integer, Float, JSON, ForeignKey, ForeignKeyConstraint, UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column
from app.models.chat import Base, TIME, TEXT, utcnow
from datetime import datetime


class MemoryUserState(Base):
    __tablename__='memory_user_states'
    user_id: Mapped[str] = mapped_column(String(64),primary_key=True)
    revision: Mapped[int] = mapped_column(Integer,default=0)
    forget_before_by_key: Mapped[dict] = mapped_column(JSON,default=dict)


class MemoryProfileJob(Base):
    __tablename__='memory_profile_jobs'
    __table_args__=(Index('ix_memory_profile_due','user_id','phase','next_attempt_at','lease_expires_at'),)
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64))
    compaction_ids: Mapped[list] = mapped_column(JSON)
    source_hash: Mapped[str] = mapped_column(String(64))
    phase: Mapped[str] = mapped_column(String(16),default='pending')
    draft: Mapped[dict | None] = mapped_column(JSON,nullable=True)
    claim_token: Mapped[str | None] = mapped_column(String(36),nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(TIME,nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer,default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(TIME,nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64),nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIME,default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TIME,default=utcnow)


class MemoryCompaction(Base):
    __tablename__='memory_compactions'
    __table_args__=(UniqueConstraint('conversation_id','expected_cursor',name='uq_memory_compaction_source'),
        ForeignKeyConstraint(['conversation_id','created_by_run_id'],['chat_runs.conversation_id','chat_runs.id']),
        Index('ix_memory_compaction_due','phase','next_attempt_at','lease_expires_at'))
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64))
    conversation_id: Mapped[str] = mapped_column(ForeignKey('conversations.id'))
    created_by_run_id: Mapped[str] = mapped_column(String(36))
    expected_cursor: Mapped[int] = mapped_column(Integer)
    target_cursor: Mapped[int] = mapped_column(Integer)
    source_message_ids: Mapped[list] = mapped_column(JSON)
    source_hash: Mapped[str] = mapped_column(String(64))
    phase: Mapped[str] = mapped_column(String(16),default='pending')
    profile_job_id: Mapped[str | None] = mapped_column(ForeignKey('memory_profile_jobs.id'),nullable=True)
    draft: Mapped[dict | None] = mapped_column(JSON,nullable=True)
    claim_token: Mapped[str | None] = mapped_column(String(36),nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(TIME,nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer,default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(TIME,nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64),nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIME,default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TIME,default=utcnow)


class MemoryRecord(Base):
    __tablename__='memory_records'
    __table_args__=(Index('ix_memory_owner_kind_status','user_id','kind','status','expires_at'),
        Index('ix_memory_owner_preference','user_id','preference_key','status'))
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))
    preference_key: Mapped[str | None] = mapped_column(String(64),nullable=True)
    value: Mapped[str | None] = mapped_column(String(80),nullable=True)
    text: Mapped[str] = mapped_column(TEXT)
    record_version: Mapped[int] = mapped_column(Integer,default=1)
    revision: Mapped[int] = mapped_column(Integer,default=0)
    basis: Mapped[str | None] = mapped_column(String(16),nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float,nullable=True)
    status: Mapped[str] = mapped_column(String(16),default='staged')
    compaction_id: Mapped[str | None] = mapped_column(ForeignKey('memory_compactions.id'),nullable=True)
    profile_job_id: Mapped[str | None] = mapped_column(ForeignKey('memory_profile_jobs.id'),nullable=True)
    supersedes_record_id: Mapped[str | None] = mapped_column(String(36),nullable=True)
    source_conversation_id: Mapped[str | None] = mapped_column(ForeignKey('conversations.id'),nullable=True)
    source_message_ids: Mapped[list] = mapped_column(JSON,default=list)
    source_hash: Mapped[str] = mapped_column(String(64))
    source_time: Mapped[datetime] = mapped_column(TIME)
    content_hash: Mapped[str] = mapped_column(String(64))
    embedding_profile: Mapped[str] = mapped_column(String(64))
    model_id: Mapped[str] = mapped_column(String(120),default='')
    extraction_schema_version: Mapped[int] = mapped_column(Integer,default=1)
    expires_at: Mapped[datetime] = mapped_column(TIME)
    deleted_at: Mapped[datetime | None] = mapped_column(TIME,nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIME,default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TIME,default=utcnow)


class MemoryOperation(Base):
    __tablename__='memory_operations'
    __table_args__=(UniqueConstraint('user_id','idempotency_key',name='uq_memory_operation_key'),
        Index('ix_memory_operation_due','phase','next_attempt_at'))
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64))
    operation_kind: Mapped[str] = mapped_column(String(24))
    idempotency_key: Mapped[str] = mapped_column(String(36))
    payload_hash: Mapped[str] = mapped_column(String(64))
    target_record_id: Mapped[str] = mapped_column(String(36))
    phase: Mapped[str] = mapped_column(String(16),default='pending')
    result: Mapped[dict | None] = mapped_column(JSON,nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer,default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(TIME,nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64),nullable=True)


class MemoryAccessAudit(Base):
    __tablename__='memory_access_audits'
    __table_args__=(ForeignKeyConstraint(['conversation_id','run_id'],['chat_runs.conversation_id','chat_runs.id']),
        Index('ix_memory_audit_run','user_id','run_id','created_at'))
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str] = mapped_column(String(36))
    conversation_id: Mapped[str] = mapped_column(String(36))
    consumer_id: Mapped[str] = mapped_column(String(80))
    action_kind: Mapped[str] = mapped_column(String(16))
    query_digest: Mapped[str | None] = mapped_column(String(64),nullable=True)
    result_count: Mapped[int] = mapped_column(Integer,default=0)
    status: Mapped[str] = mapped_column(String(16))
    error_code: Mapped[str | None] = mapped_column(String(64),nullable=True)
    elapsed_ms: Mapped[int] = mapped_column(Integer,default=0)
    created_at: Mapped[datetime] = mapped_column(TIME,default=utcnow)
