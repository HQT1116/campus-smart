"""End-to-end SDK -> domain -> SQL, sharing no application globals."""
import asyncio
from contextlib import AsyncExitStack
from time import monotonic, time
from uuid import uuid4
import httpx
import pytest
from sqlalchemy import select, func
from app.core.config import Settings
from app.core.errors import AppError
from app.schemas.tools import ToolContext, ToolRequest
from app.models.tools import ToolCall
from app.models.business import BusinessPreview, Bill
from mcp_helpers import TicketRedis, server_lifespan
from test_business_api import business, confirmation


@pytest.fixture
async def remote(business):
    from app.adapters.mcp_client import McpClientAdapter
    from app.adapters.mcp_context import McpInvocationStore
    from app.mcp_servers.billing import create_server as billing_server
    from app.mcp_servers.venue import create_server as venue_server
    from app.services.tool_gateway import ToolGateway
    from app.services.tools import ToolExecutor
    client, app, _ = business
    cfg = Settings(_env_file=None, mcp_billing_service_token='billing-test', mcp_venue_service_token='venue-test')
    store = McpInvocationStore(TicketRedis())
    billing = billing_server(cfg, store, app.state.tool_repo, app.state.business, app.state.workflow)
    venue = venue_server(cfg, store, app.state.tool_repo, app.state.business, app.state.workflow)
    async def router(scope, receive, send):
        target = venue if scope['server'][1] == 8101 else billing
        await target(scope, receive, send)
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(server_lifespan(billing))
        await stack.enter_async_context(server_lifespan(venue))
        adapter = McpClientAdapter(cfg, transport=httpx.ASGITransport(app=router))
        gateway = ToolGateway(adapter, store, app.state.tool_repo, cfg)
        executor = ToolExecutor(app.state.business, app.state.tool_repo, cfg, workflow=app.state.workflow, gateway=gateway)
        yield client, app, gateway, executor, store, billing, venue
        await adapter.close()


async def run_context(app, user='demo-user'):
    cid = (await app.state.repo.create(user, 'mcp'))['conversation_id']
    run = await app.state.repo.accept(user, cid, str(uuid4()), '查询', answer_mode='tools')
    await app.state.repo.start(user, cid, run['run_id'])
    return ToolContext(user_id=user, conversation_id=cid, run_id=run['run_id'])


async def invoke(executor, context, name, args=None, **kwargs):
    events = []
    async def emit(kind, payload): events.append((kind, payload))
    result = await executor.execute(context, ToolRequest(id='call', name=name, arguments=args or {}), emit, **kwargs)
    return result, events


async def test_six_tools_preserve_user_confirmation_and_exact_preview_audit(remote):
    client, app, gateway, executor, *_ = remote
    context = await run_context(app)
    venues, _ = await invoke(executor, context, 'list_venues')
    assert {item['venue_id'] for item in venues['items']} == {'gym-a', 'court-b'}
    availability, _ = await invoke(executor, context, 'check_availability', {'venue_id':'gym-a', 'date':'2099-12-20'})
    assert availability['slots'][0]['available'] is True
    for name, args in [('preview_bill', {'bill_type':'other','amount':20.25,'due_date':'2099-12-31'}),
                       ('preview_reservation', {'venue_id':'gym-a','date':'2099-12-20','start_time':'18:00','end_time':'19:00'})]:
        preview, events = await invoke(executor, context, name, args)
        assert preview['status'] == 'pending_confirmation'
        assert [event[0] for event in events] == ['tool_start','tool_result']
        async with app.state.database.session() as s:
            call = await s.get(ToolCall, events[0][1]['tool_call_id'])
            assert call.result_summary['preview_id'] == preview['preview_id']
            assert call.result_summary['preview_committed'] is True
        kind = 'bills' if name == 'preview_bill' else 'reservations'
        assert (await client.get('/api/v1/'+kind)).json()['data'] == []
        response = await client.post('/api/v1/'+kind+'/confirm', json=confirmation(preview, name))
        assert response.status_code == 200
        assert (await client.post('/api/v1/'+kind+'/confirm', json=confirmation(preview, name))).json() ['data'] == response.json()['data']
    bills, _ = await invoke(executor, context, 'list_bills')
    reservations, _ = await invoke(executor, context, 'list_reservations')
    assert bills['items'][0]['amount'] == 20.25
    assert len(reservations['items']) == 1
    async with app.state.database.session() as s:
        assert await s.scalar(select(func.count()).select_from(ToolCall)) == 6


async def test_unauthorized_arguments_and_expired_run_never_execute(remote):
    _, app, _, executor, *_ = remote
    context = await run_context(app)
    for name, args, code in [('list_bills', {'user_id':'other'}, 'TOOL_ARGUMENTS_INVALID'),
                             ('confirm_bill', {}, 'TOOL_NOT_ALLOWED')]:
        with pytest.raises(AppError) as error: await invoke(executor, context, name, args)
        assert error.value.code == code
    foreign = context.model_copy(update={'user_id':'other'})
    with pytest.raises(AppError): await invoke(executor, foreign, 'list_bills')
    await app.state.repo.finish(context.user_id, context.conversation_id, context.run_id, '完成', 'completed')
    with pytest.raises(AppError) as error: await invoke(executor, context, 'list_bills')
    assert error.value.code == 'RUN_EXPIRED'
    async with app.state.database.session() as s:
        assert await s.scalar(select(func.count()).select_from(Bill)) == 0


async def test_service_auth_is_required_before_discovery_and_does_not_claim_tickets(remote):
    _, _, _, _, store, billing, _ = remote
    from app.schemas.mcp import Invocation
    from app.adapters.mcp_context import arguments_digest
    ticket = await store.issue(Invocation(server_id='billing', name='list_bills', arguments_digest=arguments_digest({}),
        context={}, tool_call_id='x', projection_mode='legacy_v1', expires_at=time()+20, request_id='req'))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=billing), base_url='http://127.0.0.1:8102') as http:
        denied = await http.post('/api/v1/mcp', json={'jsonrpc':'2.0','method':'initialize','id':1})
        assert denied.status_code == 401
    # Initialization/discovery in ordinary calls must not consume the invocation.
    assert (await store.claim(ticket, 'billing', 'list_bills', {})).tool_call_id == 'x'


async def test_concurrent_users_do_not_share_invocation_headers(remote):
    _, app, _, executor, *_ = remote
    first, second = await run_context(app, 'alice'), await run_context(app, 'bob')
    outputs = await asyncio.gather(invoke(executor, first, 'list_bills'), invoke(executor, second, 'list_bills'))
    assert [result[0]['items'] for result in outputs] == [[], []]
    for context in (first, second):
        rows = await app.state.tool_repo.list_for_runs(context.user_id, context.conversation_id, [context.run_id])
        assert rows[context.run_id][0]['status'] == 'succeeded'


async def test_lost_preview_response_restores_sql_without_repeating_prepare(remote):
    _, app, gateway, executor, *_ = remote
    context = await run_context(app)
    original = gateway.client.call
    async def drop(*args, **kwargs):
        await original(*args, **kwargs)
        raise AppError('MCP_SERVER_UNAVAILABLE', 'response lost', 503)
    gateway.client.call = drop
    with pytest.raises(AppError):
        await invoke(executor, context, 'preview_bill', {'bill_type':'other','amount':20.25,'due_date':'2099-12-31'})
    async with app.state.database.session() as s:
        assert await s.scalar(select(func.count()).select_from(BusinessPreview)) == 1
        assert await s.scalar(select(func.count()).select_from(Bill)) == 0
        call = await s.scalar(select(ToolCall))
        identity = call.result_summary['preview_id']
        assert call.result_summary['preview_committed'] is True
    restored = await app.state.workflow.get(context.user_id, identity)
    assert restored['status'] == 'pending_confirmation'


async def test_preview_association_uses_exact_call_when_same_run_has_other_pending_calls(remote):
    _,app,gateway,executor,*_=remote
    context=await run_context(app)
    unrelated=await app.state.tool_repo.start(context,'preview_bill',{'fields':[]})
    result,events=await invoke(executor,context,'preview_bill',{'bill_type':'other','amount':20.25,'due_date':'2099-12-31'})
    async with app.state.database.session() as session:
        chosen=await session.get(ToolCall,events[0][1]['tool_call_id'])
        other=await session.get(ToolCall,unrelated['tool_call_id'])
        assert chosen.result_summary['preview_id']==result['preview_id']
        assert chosen.result_summary['preview_committed'] is True
        assert other.result_summary is None
    await app.state.tool_repo.finish(context,unrelated['tool_call_id'],'interrupted',0)
