from datetime import datetime
from decimal import Decimal

from sqlalchemy import String, JSON, Numeric, ForeignKey, UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column
from app.models.chat import Base, TIME, utcnow


class Venue(Base):
    __tablename__ = 'venues'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    type: Mapped[str] = mapped_column(String(32))


class BusinessDraft(Base):
    __tablename__ = 'business_drafts'
    conversation_id: Mapped[str] = mapped_column(ForeignKey('conversations.id'), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64))
    fields: Mapped[dict] = mapped_column(JSON)


class BusinessPreview(Base):
    __tablename__ = 'business_previews'
    __table_args__ = (UniqueConstraint('user_id','idempotency_key', name='uq_business_key'),
                      Index('ix_preview_owner_created','user_id','created_at','id'))
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64))
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey('conversations.id'), nullable=True)
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(24))
    fields: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIME, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(TIME)


class Reservation(Base):
    __tablename__ = 'reservations'
    __table_args__ = (UniqueConstraint('venue_id','date','start_time', name='uq_reservation_slot'),
                      Index('ix_reservation_owner','user_id','id'))
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64))
    preview_id: Mapped[str] = mapped_column(ForeignKey('business_previews.id'), unique=True)
    venue_id: Mapped[str] = mapped_column(ForeignKey('venues.id'))
    date: Mapped[str] = mapped_column(String(10))
    start_time: Mapped[str] = mapped_column(String(5))
    end_time: Mapped[str] = mapped_column(String(5))
    status: Mapped[str] = mapped_column(String(16), default='confirmed')
    created_at: Mapped[datetime] = mapped_column(TIME, default=utcnow)


class Bill(Base):
    __tablename__ = 'bills'
    __table_args__ = (Index('ix_bill_owner','user_id','id'),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64))
    preview_id: Mapped[str] = mapped_column(ForeignKey('business_previews.id'), unique=True)
    bill_type: Mapped[str] = mapped_column(String(32))
    amount: Mapped[Decimal] = mapped_column(Numeric(12,2))
    due_date: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(16), default='created')
    created_at: Mapped[datetime] = mapped_column(TIME, default=utcnow)


class BusinessEvent(Base):
    __tablename__ = 'business_events'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64))
    preview_id: Mapped[str] = mapped_column(ForeignKey('business_previews.id'))
    kind: Mapped[str] = mapped_column(String(16))
    action: Mapped[str] = mapped_column(String(16))
    result_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIME, default=utcnow)
