"""Read-only domain queries shared by HTTP and the tool gateway."""
from app.core.errors import AppError
from app.schemas.tools import VenueResult, AvailabilityResult, BillResult, AvailabilityArguments
from app.schemas.tools import ReservationResult


class BusinessQueryService:
    def __init__(self, adapter):
        self.adapter = adapter

    async def list_venues(self):
        return VenueResult(items=await self.adapter.list_venues()).model_dump()

    async def check_availability(self, venue_id, day):
        AvailabilityArguments(venue_id=venue_id, date=day)
        venues = await self.adapter.list_venues()
        if not any(row['venue_id'] == venue_id for row in venues):
            raise AppError('VENUE_NOT_FOUND', '场馆不存在。', 404)
        return AvailabilityResult.model_validate(await self.adapter.availability(venue_id, day)).model_dump()

    async def list_bills(self, user):
        rows = await self.adapter.list_bills(user)
        # Resource-level defense even if a replacement adapter returns a wider set.
        owned = [{key: row[key] for key in ('bill_id', 'bill_type', 'amount', 'due_date', 'status')}
                 for row in rows if row.get('user_id') == user]
        return BillResult(items=owned).model_dump()

    async def list_reservations(self, user):
        rows = await self.adapter.list_reservations(user)
        owned = [{key: row[key] for key in ('reservation_id','venue_id','date','start_time','end_time','status')}
                 for row in rows if row.get('user_id') == user]
        return ReservationResult(items=owned).model_dump()
