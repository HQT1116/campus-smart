import asyncio
from time import time
import pytest
from app.core.errors import AppError
from app.schemas.tools import ToolContext
from mcp_helpers import TicketRedis


def invocation(**changes):
    from app.schemas.mcp import Invocation
    from app.adapters.mcp_context import arguments_digest
    return Invocation(server_id='billing', name='list_bills', arguments_digest=arguments_digest({}),
        context=ToolContext(user_id='alice', conversation_id='c', run_id='r').model_dump(),
        tool_call_id='call-a', projection_mode='legacy_v1', expires_at=time()+20, request_id='req', **changes)


async def test_ticket_is_atomic_and_cannot_be_replayed_by_concurrent_calls():
    from app.adapters.mcp_context import McpInvocationStore
    store = McpInvocationStore(TicketRedis(), ttl=45)
    ticket = await store.issue(invocation())
    results = await asyncio.gather(*[store.claim(ticket, 'billing', 'list_bills', {}) for _ in range(8)], return_exceptions=True)
    assert sum(not isinstance(result, Exception) for result in results) == 1
    assert {result.code for result in results if isinstance(result, AppError)} == {'MCP_INVOCATION_REPLAY'}


@pytest.mark.parametrize('server,name,args', [('venue', 'list_bills', {}),
    ('billing', 'preview_bill', {}), ('billing', 'list_bills', {'user_id': 'bob'})])
async def test_ticket_binds_domain_tool_and_actual_arguments(server, name, args):
    from app.adapters.mcp_context import McpInvocationStore
    store = McpInvocationStore(TicketRedis())
    ticket = await store.issue(invocation())
    with pytest.raises(AppError) as error:
        await store.claim(ticket, server, name, args)
    assert error.value.code == 'MCP_CONTEXT_INVALID'


async def test_expired_cancelled_and_redis_failure_fail_closed():
    from app.adapters.mcp_context import McpInvocationStore
    redis = TicketRedis()
    store = McpInvocationStore(redis)
    expired = invocation().model_copy(update={'expires_at': time()-1})
    with pytest.raises(AppError): await store.issue(expired)
    ticket = await store.issue(invocation())
    await store.cancel(ticket)
    with pytest.raises(AppError): await store.claim(ticket, 'billing', 'list_bills', {})
    async def unavailable(*args, **kwargs): raise ConnectionError('redis-private-password')
    redis.set = unavailable
    with pytest.raises(AppError) as error: await store.issue(invocation())
    assert error.value.code == 'MCP_CONTEXT_UNAVAILABLE'
    assert 'password' not in error.value.message
