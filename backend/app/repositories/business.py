"""SQL persistence and transaction/locking primitives for simulated business."""
from contextlib import asynccontextmanager

from sqlalchemy import select, text
from app.core.errors import AppError
from app.models.business import BusinessPreview, Reservation, Venue


class BusinessRepository:
    def __init__(self, database, chat):
        self.db, self.chat = database, chat

    @asynccontextmanager
    async def transaction(self):
        async with self.db.session() as session:
            # SQLite has no row locks. Acquire its writer reservation before reads.
            if session.bind.dialect.name == 'sqlite':
                await session.execute(text('BEGIN IMMEDIATE'))
            else:
                await session.begin()
            try:
                yield session
                await session.commit()
            except BaseException:
                await session.rollback()
                raise

    async def owned_preview(self, session, user, identity, lock=False):
        query = select(BusinessPreview).where(BusinessPreview.id == identity, BusinessPreview.user_id == user)
        row = await session.scalar(query.with_for_update().execution_options(populate_existing=True) if lock else query)
        if row is None:
            raise AppError('PREVIEW_NOT_FOUND', '预览不存在。', 404)
        return row

    async def venue(self, session, identity, lock=False):
        query = select(Venue).where(Venue.id == identity)
        row = await session.scalar(query.with_for_update() if lock else query)
        if row is None:
            raise AppError('VENUE_NOT_FOUND', '场馆不存在。', 404)
        return row

    async def occupied(self, session, fields):
        return await session.scalar(select(Reservation.id).where(
            Reservation.venue_id == fields['venue_id'], Reservation.date == fields['date'],
            Reservation.start_time == fields['start_time']).with_for_update()) is not None
