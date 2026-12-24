import asyncio
import socket
from time import monotonic
import pytest


async def test_official_client_uses_real_loopback_tcp_and_service_auth():
    import uvicorn
    from app.core.config import Settings
    from app.mcp_servers.academic import create_server
    from app.adapters.mcp_client import McpClientAdapter
    from mcp_helpers import TicketRedis
    from app.adapters.mcp_context import McpInvocationStore
    sock=socket.socket();sock.bind(('127.0.0.1',0));sock.setblocking(False)
    cfg=Settings(_env_file=None,mcp_academic_service_token='loopback-test',
        mcp_academic_url=f'http://127.0.0.1:{sock.getsockname()[1]}/api/v1/mcp')
    app=create_server(cfg,McpInvocationStore(TicketRedis()),None)
    server=uvicorn.Server(uvicorn.Config(app,log_config=None,access_log=False,lifespan='on',timeout_graceful_shutdown=2))
    task=asyncio.create_task(server.serve(sockets=[sock]))
    client=McpClientAdapter(cfg)
    try:
        async with asyncio.timeout(5):
            while not server.started:
                if task.done():await task
                await asyncio.sleep(.01)
        found=await client.discover('academic',deadline=monotonic()+5)
        assert set(found)=={'search_papers','get_paper'}
    finally:
        await client.close();server.should_exit=True
        await asyncio.wait_for(task,5);sock.close()


@pytest.mark.parametrize('remaining,expected_code',[(3,None),(.4,'TOOL_TIMEOUT')])
async def test_tool_response_uses_operation_deadline_instead_of_connect_timeout(remaining,expected_code):
    from time import time
    import uvicorn
    from app.core.config import Settings
    from app.core.errors import AppError
    from app.mcp_servers.academic import create_server
    from app.adapters.mcp_client import McpClientAdapter
    from app.adapters.mcp_context import McpInvocationStore,arguments_digest
    from app.schemas.mcp import Invocation
    from app.schemas.papers import PaperSearchResult
    from mcp_helpers import TicketRedis
    class Papers:
        calls=0
        async def search(self,args,**kwargs):
            self.calls+=1
            await asyncio.sleep(.6)
            return PaperSearchResult(items=[],returned_count=0,total_matches=0,offset=0,has_more=False,
                coverage='page',query_filters=args,cache_status='miss',fetched_at='2026-12-21T00:00:00Z').model_dump()
    sock=socket.socket();sock.bind(('127.0.0.1',0));sock.setblocking(False)
    cfg=Settings(_env_file=None,mcp_academic_service_token='loopback-timeout',mcp_connect_timeout_seconds=.3,
        mcp_academic_url=f'http://127.0.0.1:{sock.getsockname()[1]}/api/v1/mcp')
    store=McpInvocationStore(TicketRedis());papers=Papers()
    server=uvicorn.Server(uvicorn.Config(create_server(cfg,store,papers),log_config=None,access_log=False,
        lifespan='on',timeout_graceful_shutdown=2))
    task=asyncio.create_task(server.serve(sockets=[sock]));client=McpClientAdapter(cfg)
    try:
        async with asyncio.timeout(5):
            while not server.started:
                if task.done():await task
                await asyncio.sleep(.01)
        await client.discover('academic',deadline=monotonic()+3)
        args={'query':'retrieval'}
        ticket=await store.issue(Invocation(server_id='academic',name='search_papers',arguments_digest=arguments_digest(args),
            context={},tool_call_id='call',projection_mode='legacy_v1',expires_at=time()+5,request_id='test'))
        if expected_code:
            with pytest.raises(AppError) as caught:
                await client.call('academic','search_papers',args,ticket=ticket,deadline=monotonic()+remaining)
            assert caught.value.code==expected_code
        else:
            result=await client.call('academic','search_papers',args,ticket=ticket,deadline=monotonic()+remaining)
            assert result['items']==[] and result['total_matches']==0
        assert papers.calls==1
    finally:
        await client.close();server.should_exit=True
        await asyncio.wait_for(task,5);sock.close()
