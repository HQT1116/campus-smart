"""Opt-in test: only random expiring keys, no flush or production configuration."""
import asyncio
import os
from time import monotonic
from uuid import uuid4
import pytest
from app.core.errors import AppError


async def test_live_redis_atomic_ticket_and_shared_arxiv_spacing():
    url=os.environ.get('MCP_TEST_REDIS_URL')
    if not url:pytest.skip('MCP_TEST_REDIS_URL is not set')
    from redis.asyncio import Redis
    from app.adapters.mcp_context import McpInvocationStore
    from app.adapters.paper_cache import RedisPaperCache
    from app.core.config import Settings
    from test_mcp_context import invocation
    redis=Redis.from_url(url,decode_responses=True,socket_timeout=2)
    namespace=f'campus:test:mcp:{uuid4()}:'
    store=McpInvocationStore(redis,namespace=namespace)
    keys=[]
    try:
        ticket=await store.issue(invocation());keys.append(store._key(ticket))
        results=await asyncio.gather(*(store.claim(ticket,'billing','list_bills',{}) for _ in range(16)),return_exceptions=True)
        assert sum(not isinstance(r,Exception) for r in results)==1
        assert all(r.code=='MCP_INVOCATION_REPLAY' for r in results if isinstance(r,AppError))
        assert 0<await redis.ttl(keys[0])<=45
        first=RedisPaperCache(redis,Settings(_env_file=None));second=RedisPaperCache(redis,Settings(_env_file=None))
        first.namespace=second.namespace=namespace+'papers:'
        # Cache implementation stores its limiter namespace separately.
        first.limiter=second.limiter=namespace+'upstream:'
        starts=[];active=0;maximum=0
        async def work(cache):
            nonlocal active,maximum
            async with cache.upstream(monotonic()+8):
                starts.append(monotonic());active+=1;maximum=max(maximum,active)
                await asyncio.sleep(.03);active-=1
        await asyncio.gather(work(first),work(second))
        assert maximum==1 and starts[1]-starts[0]>=2.95
    finally:
        async for key in redis.scan_iter(match=namespace+'*'):keys.append(key)
        if keys:await redis.delete(*set(keys))
        await redis.aclose()
