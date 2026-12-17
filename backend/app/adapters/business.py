"""Replaceable demo data source. Writes remain legacy demo endpoints in phase 4."""


class InMemoryBusinessAdapter:
    def __init__(self):
        self.bills = {}
        self.reservations = {}
        self.venues = [
            {'venue_id': 'gym-a', 'name': '东区体育馆', 'type': 'gym'},
            {'venue_id': 'court-b', 'name': '网球场 B', 'type': 'court'},
        ]

    async def list_venues(self):
        return [dict(row) for row in self.venues]

    async def availability(self, venue_id, day):
        return {'venue_id': venue_id, 'date': day, 'slots': [
            {'start_time': '18:00', 'end_time': '19:00', 'available': True},
            {'start_time': '19:00', 'end_time': '20:00', 'available': True},
        ]}

    async def list_bills(self, user):
        # Filter before returning anything across the adapter boundary.
        return [dict(row) for row in self.bills.values() if row['user_id'] == user]


demo_business = InMemoryBusinessAdapter()


class SQLBusinessAdapter:
    """Replaceable persisted simulation source; never falls back to memory."""
    def __init__(self, database):
        self.db = database

    async def runtime_bills(self, user):
        from sqlalchemy import select
        from app.models.business import Bill
        async with self.db.session() as s:
            rows=(await s.scalars(select(Bill).where(Bill.user_id==user)
                .order_by(Bill.created_at.desc(),Bill.id).limit(21))).all()
            return [dict(bill_id=r.id,user_id=r.user_id,bill_type=r.bill_type,amount=r.amount,
                due_date=r.due_date,status=r.status) for r in rows]

    async def runtime_reservations(self, user):
        from sqlalchemy import select
        from app.models.business import Reservation
        async with self.db.session() as s:
            rows=(await s.scalars(select(Reservation).where(Reservation.user_id==user)
                .order_by(Reservation.created_at.desc(),Reservation.id).limit(21))).all()
            return [dict(reservation_id=r.id,user_id=r.user_id,venue_id=r.venue_id,date=r.date,
                start_time=r.start_time,end_time=r.end_time,status=r.status) for r in rows]

    async def list_venues(self):
        from sqlalchemy import select
        from app.models.business import Venue
        async with self.db.session() as s:
            return [dict(venue_id=r.id,name=r.name,type=r.type) for r in (await s.scalars(select(Venue).order_by(Venue.id))).all()]

    async def availability(self, venue_id, day):
        from sqlalchemy import select
        from app.models.business import Reservation
        async with self.db.session() as s:
            taken = set((await s.scalars(select(Reservation.start_time).where(
                Reservation.venue_id == venue_id,Reservation.date == day))).all())
        return dict(venue_id=venue_id,date=day,slots=[dict(start_time=start,end_time=end,available=start not in taken)
            for start,end in [('18:00','19:00'),('19:00','20:00')]])

    async def list_bills(self, user):
        from sqlalchemy import select
        from app.models.business import Bill
        async with self.db.session() as s:
            rows = (await s.scalars(select(Bill).where(Bill.user_id == user).order_by(Bill.created_at.desc(),Bill.id).limit(100))).all()
            return [dict(bill_id=r.id,user_id=r.user_id,bill_type=r.bill_type,amount=float(r.amount),due_date=r.due_date,status=r.status) for r in rows]

    async def list_reservations(self, user):
        from sqlalchemy import select
        from app.models.business import Reservation
        async with self.db.session() as s:
            rows = (await s.scalars(select(Reservation).where(Reservation.user_id == user)
                .order_by(Reservation.created_at.desc(),Reservation.id).limit(100))).all()
            return [dict(reservation_id=r.id,user_id=r.user_id,venue_id=r.venue_id,date=r.date,start_time=r.start_time,
                end_time=r.end_time,status=r.status) for r in rows]
