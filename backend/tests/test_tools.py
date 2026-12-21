import asyncio
import json

import pytest

from app.adapters.database import Database
from app.core.config import Settings
from app.core.errors import AppError
from app.models.chat import Base
from app.repositories.chat import ChatRepository


@pytest.fixture
async def tools(tmp_path):
    from app.adapters.business import InMemoryBusinessAdapter
    from app.services.business import BusinessQueryService
    from app.repositories.tools import ToolRepository
    from app.services.tools import ToolExecutor
    from app.schemas.tools import ToolContext
    cfg = Settings(_env_file=None, mysql_url=f'sqlite+aiosqlite:///{tmp_path / "tools.db"}', tool_timeout_seconds=0.05)
    db = Database(cfg.mysql_url)
    repo = ChatRepository(db, cfg)
    audit = ToolRepository(db, repo)
    adapter = InMemoryBusinessAdapter()
    adapter.bills.update(a=dict(bill_id='b-a', user_id='alice', bill_type='fee', amount=20.0, due_date='2026-12-31', status='created'),
                         b=dict(bill_id='b-b', user_id='bob', bill_type='private-secret', amount=80.0, due_date='2026-12-31', status='created'))
    executor = ToolExecutor(BusinessQueryService(adapter), audit, cfg)
    async with db.engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    cid = (await repo.create('alice', 'tools'))['conversation_id']
    from uuid import uuid4
    ids = await repo.accept('alice', cid, str(uuid4()), '查询')
    await repo.start('alice', cid, ids['run_id'])
    context = ToolContext(user_id='alice', conversation_id=cid, run_id=ids['run_id'])
    events = []
    async def emit(kind, payload):
        events.append((kind, payload))
    try:
        yield executor, context, emit, events, adapter, audit, repo
    finally:
        await db.close()


async def execute(tools, name='list_bills', arguments=None):
    from app.schemas.tools import ToolRequest
    executor, context, emit, *_ = tools
    return await executor.execute(context, ToolRequest(id='model-call', name=name, arguments=arguments or {}), emit)


async def test_private_query_uses_server_owner_and_persists_safe_audit(tools):
    result = await execute(tools)
    assert result['simulated'] is True
    assert [b['bill_id'] for b in result['items']] == ['b-a']
    assert 'user_id' not in json.dumps(result)
    _, context, _, events, _, audit, _ = tools
    rows = (await audit.list_for_runs('alice', context.conversation_id, [context.run_id]))[context.run_id]
    assert rows[0]['status'] == 'succeeded' and rows[0]['tool_name'] == 'list_bills'
    assert [e[0] for e in events] == ['tool_start', 'tool_result']
    for _, payload in events:
        assert set(payload) <= {'tool_call_id', 'tool_name', 'status', 'elapsed_ms', 'error_code', 'message', 'task_id'}
        visible = {key: value for key, value in payload.items() if key != 'tool_call_id'}
        assert 'private-secret' not in json.dumps(visible) and 'b-a' not in json.dumps(visible)


@pytest.mark.parametrize('name,args,code', [
    ('confirm_bill', {}, 'TOOL_NOT_ALLOWED'), ('http_get', {'url':'https://secret.invalid'}, 'TOOL_NOT_ALLOWED'),
    ('list_bills', {'user_id':'bob'}, 'TOOL_ARGUMENTS_INVALID'),
    ('check_availability', {'venue_id':'gym-a', 'date':'2026-02-30'}, 'TOOL_ARGUMENTS_INVALID'),
    ('check_availability', {'venue_id':'gym-a'}, 'TOOL_ARGUMENTS_INVALID'),
    ('check_availability', {'venue_id':'absent', 'date':'2026-12-15'}, 'VENUE_NOT_FOUND')])
async def test_unsafe_or_invalid_calls_never_become_success(tools, name, args, code):
    with pytest.raises(AppError) as error:
        await execute(tools, name, args)
    assert error.value.code == code
    _, context, _, events, _, audit, _ = tools
    row = (await audit.list_for_runs('alice', context.conversation_id, [context.run_id]))[context.run_id][0]
    assert row['status'] in ('blocked', 'failed') and row['error_code'] == code
    assert events[-1][0] == 'tool_result'
    assert 'secret.invalid' not in json.dumps(events)


async def test_wrong_context_cannot_read_or_audit_other_users_run(tools):
    executor, context, emit, events, _, audit, _ = tools
    from app.schemas.tools import ToolRequest
    with pytest.raises(AppError) as error:
        await executor.execute(context.model_copy(update={'user_id':'bob'}), ToolRequest(id='x', name='list_bills', arguments={}), emit)
    assert error.value.status == 404 and not events
    with pytest.raises(AppError):
        await audit.list_for_runs('bob', context.conversation_id, [context.run_id])


async def test_dependency_failure_is_sanitized_and_audited_once(tools):
    _, context, _, events, adapter, audit, _ = tools
    async def broken(user):
        raise RuntimeError('private-secret-password')
    adapter.list_bills = broken
    with pytest.raises(AppError) as error:
        await execute(tools)
    assert error.value.code == 'TOOL_DEPENDENCY_ERROR'
    row = (await audit.list_for_runs('alice', context.conversation_id, [context.run_id]))[context.run_id][0]
    assert row['status'] == 'failed'
    assert 'private-secret' not in json.dumps(events)


async def test_timeout_and_cancellation_terminate_query_and_audit(tools):
    _, context, _, events, adapter, audit, _ = tools
    stopped = asyncio.Event()
    async def slow(user):
        try:
            await asyncio.sleep(5)
        finally:
            stopped.set()
    adapter.list_bills = slow
    with pytest.raises(AppError) as error:
        await execute(tools)
    assert error.value.code == 'TOOL_TIMEOUT' and stopped.is_set()
    task = asyncio.create_task(execute(tools))
    while len(events) < 3:
        await asyncio.sleep(0.001)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    rows = (await audit.list_for_runs('alice', context.conversation_id, [context.run_id]))[context.run_id]
    assert [r['status'] for r in rows] == ['failed', 'interrupted']


async def test_query_service_reuses_demo_availability(tools):
    result = await execute(tools, 'check_availability', {'venue_id':'gym-a','date':'2026-12-15'})
    assert result['venue_id'] == 'gym-a' and result['slots'][0]['start_time'] == '18:00'


@pytest.mark.parametrize('provider_code', ['PROVIDER_PRIVATE', 'VENUE_NOT_FOUND'])
async def test_adapter_error_never_echoes_external_messages(tools, provider_code):
    adapter = tools[4]
    async def unavailable(user):
        raise AppError(provider_code, 'private-secret-password', 503)
    adapter.list_bills = unavailable
    with pytest.raises(AppError) as error:
        await execute(tools)
    assert error.value.code in ('TOOL_DEPENDENCY_ERROR', 'VENUE_NOT_FOUND') and 'private-secret' not in error.value.message


async def test_audit_write_failure_prevents_domain_query(tools):
    executor, context, emit, events, adapter, audit, _ = tools
    async def cannot_audit(*args):
        raise RuntimeError('storage unavailable')
    audit.start = cannot_audit
    adapter.list_bills = None  # Any query would fail differently.
    with pytest.raises(AppError) as failure:
        await execute(tools)
    assert failure.value.code=='TOOL_AUDIT_UNAVAILABLE'
    assert 'storage unavailable' not in failure.value.message
    assert not events


async def test_private_service_drops_foreign_rows_from_replacement_adapter(tools):
    adapter = tools[4]
    async def unfiltered(user):
        return list(adapter.bills.values())
    adapter.list_bills = unfiltered
    result = await execute(tools)
    assert [row['bill_id'] for row in result['items']] == ['b-a']


async def test_result_capacity_failure_is_audited_and_not_forwarded(tools):
    executor = tools[0]
    executor.settings.tool_result_max_bytes = 256
    tools[4].bills['a']['bill_type'] = 'x'*1000
    with pytest.raises(AppError) as error:
        await execute(tools)
    assert error.value.code == 'TOOL_RESULT_LIMIT'
    assert tools[3][-1][1]['status'] == 'failed'


async def test_completed_run_cannot_execute_another_query(tools):
    _, context, _, events, _, _, repo = tools
    await repo.finish(context.user_id,context.conversation_id,context.run_id,'done','completed')
    with pytest.raises(AppError) as error:
        await execute(tools)
    assert error.value.code == 'RUN_EXPIRED' and not events
