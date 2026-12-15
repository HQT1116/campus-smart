"""Exercise actual SQL writes through user-visible preview/confirm boundaries."""
import asyncio

import httpx
import pytest
from sqlalchemy import text

from app.core.config import Settings
from app.main import create_app
from test_migrations import migrate

RESERVATION = dict(venue_id='gym-a', date='2099-12-20', start_time='18:00', end_time='19:00')
BILL = dict(bill_type='facility_fee', amount=20.25, due_date='2099-12-31')


@pytest.fixture
async def business(tmp_path):
    url = f'sqlite+aiosqlite:///{tmp_path / "business.db"}'
    migrate(url, 'upgrade', 'head')
    app = create_app(Settings(_env_file=None, mysql_url=url))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        yield client, app, url
    await app.state.database.close()


async def preview(client, kind='reservations', fields=None):
    response = await client.post(f'/api/v1/{kind}/preview', json=fields or (RESERVATION if kind == 'reservations' else BILL))
    assert response.status_code == 200, response.text
    data = response.json()['data']
    assert data.get('preview_id'), '预览必须生成服务端持久化快照后才能确认'
    return data


def confirmation(p, key='confirm-1'):
    return dict(preview_id=p['preview_id'], confirmed=True, idempotency_key=key)


async def test_preview_is_durable_and_confirmation_is_idempotent(business):
    client, app, url = business
    p = await preview(client)
    assert p['status'] == 'pending_confirmation' and p['simulated'] is True
    assert (await client.get('/api/v1/reservations')).json()['data'] == []
    first = await client.post('/api/v1/reservations/confirm', json=confirmation(p))
    duplicate = await client.post('/api/v1/reservations/confirm', json=confirmation(p))
    assert first.status_code == duplicate.status_code == 200
    assert first.json()['data']['reservation_id'] == duplicate.json()['data']['reservation_id']
    # A new app/connection must see the existing result, without any POST replay.
    restarted = create_app(Settings(_env_file=None, mysql_url=url))
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=restarted), base_url='http://test') as other:
            assert len((await other.get('/api/v1/reservations')).json()['data']) == 1
            restored = (await other.get('/api/v1/business/previews/' + p['preview_id'])).json()['data']
            assert restored['status'] == 'confirmed' and restored['result'] == first.json()['data']
    finally:
        await restarted.state.database.close()
    async with app.state.database.session() as session:
        assert await session.scalar(text("select count(*) from business_events where action='confirmed'")) == 1


async def test_old_direct_write_and_implicit_confirmation_are_rejected(business):
    client, *_ = business
    direct = await client.post('/api/v1/reservations/confirm', json={**RESERVATION, 'idempotency_key':'unsafe'})
    assert direct.status_code == 400
    p = await preview(client)
    for body in [dict(preview_id=p['preview_id'], idempotency_key='no-consent'),
                 {**confirmation(p), 'confirmed':False}, {**confirmation(p), 'confirmed':1},
                 {**confirmation(p), 'user_id':'someone'}]:
        assert (await client.post('/api/v1/reservations/confirm', json=body)).status_code == 400
    assert (await client.get('/api/v1/reservations')).json()['data'] == []


async def test_bill_creation_is_private_and_key_cannot_change_payload(business):
    client, *_ = business
    p = await preview(client, 'bills')
    assert (await client.get('/api/v1/bills')).json()['data'] == []
    first = await client.post('/api/v1/bills/confirm', json=confirmation(p))
    assert first.status_code == 200 and first.json()['data']['amount'] == 20.25
    assert (await client.post('/api/v1/bills/confirm', json=confirmation(p))).json()['data'] == first.json()['data']
    p2 = await preview(client, 'bills', {**BILL, 'amount':30})
    conflict = await client.post('/api/v1/bills/confirm', json=confirmation(p2))
    assert conflict.status_code == 409 and conflict.json()['error']['code'] == 'IDEMPOTENCY_CONFLICT'
    different_key = await client.post('/api/v1/bills/confirm', json=confirmation(p, 'other-key'))
    assert different_key.status_code == 409
    assert 'user_id' not in str(first.json()['data'])
    foreign = {'X-Demo-User-Id':'other'}
    assert (await client.get('/api/v1/bills', headers=foreign)).json()['data'] == []
    assert (await client.get('/api/v1/business/previews/' + p['preview_id'], headers=foreign)).status_code == 404
    assert (await client.post('/api/v1/bills/confirm', json=confirmation(p), headers=foreign)).status_code == 404
    assert (await client.post('/api/v1/business/previews/' + p['preview_id'] + '/cancel', headers=foreign)).status_code == 404


async def test_expired_cancelled_and_cross_kind_previews_never_write(business):
    client, app, _ = business
    cancelled = await preview(client)
    assert (await client.post('/api/v1/business/previews/' + cancelled['preview_id'] + '/cancel', json={})).status_code == 200
    assert (await client.post('/api/v1/reservations/confirm', json=confirmation(cancelled))).status_code == 409
    expired = await preview(client)
    async with app.state.database.session() as session, session.begin():
        await session.execute(text("update business_previews set expires_at='2000-01-01 00:00:00' where id=:id"), {'id':expired['preview_id']})
    response = await client.post('/api/v1/reservations/confirm', json=confirmation(expired))
    assert response.status_code == 409 and response.json()['error']['code'] == 'PREVIEW_EXPIRED'
    bill = await preview(client, 'bills')
    assert (await client.post('/api/v1/reservations/confirm', json=confirmation(bill))).status_code == 404
    assert (await client.get('/api/v1/reservations')).json()['data'] == []


async def test_competing_previews_recheck_slot_and_one_wins(business):
    client, app, _ = business
    p1, p2 = await preview(client), await preview(client)
    results = await asyncio.gather(
        client.post('/api/v1/reservations/confirm', json=confirmation(p1, 'race-1')),
        client.post('/api/v1/reservations/confirm', json=confirmation(p2, 'race-2')))
    assert sorted(r.status_code for r in results) == [200, 409]
    availability = await client.post('/api/v1/venues/gym-a/availability', json={'date':RESERVATION['date']})
    assert availability.json()['data']['slots'][0]['available'] is False
    async with app.state.database.session() as session:
        assert await session.scalar(text('select count(*) from reservations')) == 1
        assert await session.scalar(text("select count(*) from business_events where action='confirmed'")) == 1


@pytest.mark.parametrize('kind,fields', [
    ('reservations', {**RESERVATION, 'date':'2026-02-30'}),
    ('reservations', {**RESERVATION, 'date':'2000-01-01'}),
    ('reservations', {**RESERVATION, 'start_time':'20:00'}),
    ('bills', {**BILL, 'amount':0}), ('bills', {**BILL, 'amount':20.251}),
    ('bills', {**BILL, 'bill_type':'arbitrary'}), ('bills', {**BILL, 'due_date':'2000-01-01'}),
])
async def test_invalid_business_fields_are_structured_errors(business, kind, fields):
    client, *_ = business
    response = await client.post(f'/api/v1/{kind}/preview', json=fields)
    assert response.status_code == 400
    assert {'code','message','request_id'} <= response.json()['error'].keys()


async def test_unavailable_database_never_falls_back_to_memory():
    app = create_app(Settings(_env_file=None))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.post('/api/v1/bills/preview', json=BILL)
        assert response.status_code == 503 and response.json()['error']['code'] == 'DATABASE_UNAVAILABLE'


async def test_same_preview_concurrent_confirmation_creates_one_result(business):
    client,app,_ = business
    p = await preview(client,'bills')
    results = await asyncio.gather(*[client.post('/api/v1/bills/confirm',json=confirmation(p)) for _ in range(2)])
    assert all(r.status_code == 200 for r in results)
    assert results[0].json()['data'] == results[1].json()['data']
    async with app.state.database.session() as s:
        assert await s.scalar(text('select count(*) from bills')) == 1


async def test_confirm_rolls_back_if_atomic_business_audit_fails(business):
    client,app,_ = business
    p = await preview(client,'bills')
    async with app.state.database.session() as s,s.begin():
        await s.execute(text("CREATE TRIGGER fail_confirm_audit BEFORE INSERT ON business_events WHEN NEW.action = 'confirmed' BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END"))
    result = await client.post('/api/v1/bills/confirm',json=confirmation(p))
    assert result.status_code in (409,503)
    assert (await client.get('/api/v1/bills')).json()['data'] == []
    restored = (await client.get('/api/v1/business/previews/'+p['preview_id'])).json()['data']
    assert restored['status'] == 'pending_confirmation' and restored['result'] is None
    async with app.state.database.session() as s,s.begin():
        await s.execute(text('DROP TRIGGER fail_confirm_audit'))
    assert (await client.post('/api/v1/bills/confirm',json=confirmation(p))).status_code == 200


async def test_lock_rereads_preview_state_instead_of_reusing_cached_pending(business):
    client,app,_=business
    p=await preview(client,'bills')
    repo=app.state.workflow.repo
    async with repo.transaction() as s:
        loaded=await repo.owned_preview(s,'demo-user',p['preview_id'])
        assert loaded.status=='pending_confirmation'
        # Reproduce a state change after the initial read, before acquiring the row lock.
        await s.execute(text("update business_previews set status='cancelled' where id=:id"),{'id':p['preview_id']})
        locked=await repo.owned_preview(s,'demo-user',p['preview_id'],lock=True)
        assert locked.status=='cancelled'
