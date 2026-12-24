from time import monotonic
import httpx
import pytest
from app.core.config import Settings
from app.schemas.tools import ToolRequest
from app.schemas.mcp import GatewayCallContext
from mcp_helpers import TicketRedis, server_lifespan
from test_business_api import business
from test_mcp_business import run_context
from test_papers import ATOM
from test_paper_service import Cache


async def test_academic_server_exposes_two_tools_and_receives_no_user_context(business):
    from app.mcp_servers.academic import create_server
    from app.adapters.arxiv import ArxivProvider
    from app.adapters.mcp_context import McpInvocationStore
    from app.adapters.mcp_client import McpClientAdapter
    from app.services.papers import PaperService
    from app.services.tool_gateway import ToolGateway
    _, app, _ = business
    cfg=Settings(_env_file=None,mcp_academic_service_token='academic-test')
    class InspectStore(McpInvocationStore):
        async def issue(self, value):
            assert value.context == {} and value.working_history == []
            return await super().issue(value)
    store=InspectStore(TicketRedis())
    async def handler(request):return httpx.Response(200,content=ATOM)
    provider=ArxivProvider(transport=httpx.MockTransport(handler))
    service=PaperService(provider,Cache(),cfg)
    server=create_server(cfg,store,service)
    async with server_lifespan(server):
        adapter=McpClientAdapter(cfg,transport=httpx.ASGITransport(app=server))
        gateway=ToolGateway(adapter,store,app.state.tool_repo,cfg)
        assert set(await adapter.discover('academic',deadline=monotonic()+5))=={'search_papers','get_paper'}
        context=await run_context(app)
        async def emit(*_):pass
        result=await gateway.invoke(GatewayCallContext(context,monotonic()+10,agent_id='academic_agent'),
            ToolRequest(id='paper',name='search_papers',arguments={'query':'retrieval'}),emit)
        assert result.data['items'][0]['version']==3
        await adapter.close()
    await provider.close()
