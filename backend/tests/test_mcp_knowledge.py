import hashlib
from time import monotonic
import httpx
import pytest
from app.core.config import Settings
from app.core.errors import AppError
from app.schemas.tools import ToolContext
from mcp_helpers import TicketRedis, server_lifespan
from test_business_api import business
from test_mcp_business import run_context


def evidence():
    content = '每天可以预约一次。'
    digest = hashlib.sha256(content.encode()).hexdigest()
    source = dict(source_id='S1',document_id='doc',version_id='ver',version=1,chunk_id='chunk',title='规则',
        content_hash=digest,excerpt=content,heading_path=[],line_start=1,line_end=1,
        page_start=None,page_end=None,source_url=None)
    item = dict(id='chunk',document_id='doc',version_id='ver',version=1,title='规则',content=content,
        content_hash=digest,heading_path=[],line_start=1,line_end=1,page_start=None,page_end=None,source_url=None)
    return source, item


class Rag:
    def __init__(self): self.calls=[]
    async def retrieve(self, query, context_budget=None, *, history=None):
        self.calls.append((query, history))
        source, item = evidence()
        return dict(status='matched',knowledge_base_revision=3,revision=3,sources=[source],items=[item],
            context='unused',degraded_steps=[],needs_clarification=False,knowledge_base_id='campus-public')
    async def source(self, chunk_id): return evidence()[1]
    async def read(self, arguments):
        from app.schemas.knowledge_reading import KnowledgeReadResult
        return KnowledgeReadResult(document_id='doc', version_id='ver', knowledge_base_revision=3,
            items=[evidence()[1]], total=1, next_offset=1, has_more=False, truncated=False).model_dump()


@pytest.fixture
async def knowledge(business):
    from app.mcp_servers.knowledge import create_server
    from app.adapters.mcp_context import McpInvocationStore
    from app.adapters.mcp_client import McpClientAdapter
    from app.services.tool_gateway import ToolGateway
    _, app, _ = business
    cfg = Settings(_env_file=None, mcp_knowledge_service_token='knowledge-test', rag_rewrite_enabled=True)
    store = McpInvocationStore(TicketRedis())
    rag = Rag()
    server = create_server(cfg, store, app.state.tool_repo, rag)
    async with server_lifespan(server):
        client = McpClientAdapter(cfg, transport=httpx.ASGITransport(app=server))
        gateway = ToolGateway(client, store, app.state.tool_repo, cfg)
        yield app, gateway, rag, cfg
        await client.close()


async def test_knowledge_results_include_verified_body_and_parent_budget(knowledge):
    from app.adapters.remote_rag import RemoteRagService
    from app.services.run_budget import RunBudgetState
    from app.schemas.mcp import GatewayCallContext
    app, gateway, rag, cfg = knowledge
    context = await run_context(app)
    budget = RunBudgetState(10, 4, monotonic()+20)
    remote = RemoteRagService(gateway, cfg)
    result = await remote.retrieve('预约规则', history=[{'role':'user','content':'规则'}],
        gateway_context=GatewayCallContext(context, monotonic()+10, budget=budget))
    assert result['items'][0]['content'] == '每天可以预约一次。'
    assert result['sources'][0]['content_hash'] == result['items'][0]['content_hash']
    assert result['revision'] == 3
    assert rag.calls == [('预约规则', [{'role':'user','content':'规则'}])]
    assert budget.action_calls == 1 and budget.llm_calls == 1
    # Internal retrieval audits do not introduce new legacy SSE/history tools.
    assert await app.state.tool_repo.list_for_runs(context.user_id, context.conversation_id, [context.run_id]) == {}


async def test_source_read_works_without_active_chat_and_does_not_retrieve(knowledge):
    from app.adapters.remote_rag import RemoteRagService
    app, gateway, rag, cfg = knowledge
    remote = RemoteRagService(gateway, cfg)
    result = await remote.source('chunk', user='demo-user')
    assert result['content'] == '每天可以预约一次。'
    assert rag.calls == []


async def test_mismatched_source_and_body_is_rejected(knowledge):
    from app.adapters.remote_rag import RemoteRagService
    from app.schemas.mcp import GatewayCallContext
    app, gateway, rag, cfg = knowledge
    original = rag.retrieve
    async def corrupt(*args, **kwargs):
        result = await original(*args, **kwargs)
        result['items'][0]['content'] = '伪造正文'
        return result
    rag.retrieve = corrupt
    context = await run_context(app)
    with pytest.raises(AppError) as error:
        await RemoteRagService(gateway, cfg).retrieve('规则',
            gateway_context=GatewayCallContext(context, monotonic()+10))
    assert error.value.code == 'MCP_RESULT_INVALID'


async def test_rewrite_requires_parent_model_budget_before_remote_execution(knowledge):
    from app.adapters.remote_rag import RemoteRagService
    from app.schemas.mcp import GatewayCallContext
    app,gateway,rag,cfg=knowledge
    context=await run_context(app)
    with pytest.raises(AppError) as error:
        await RemoteRagService(gateway,cfg).retrieve('规则',history=[{'role':'user','content':'规则'}],
            gateway_context=GatewayCallContext(context,monotonic()+10))
    assert error.value.code=='ORCHESTRATION_BUDGET_EXHAUSTED'
    assert rag.calls==[]


async def test_internal_source_read_rejects_non_loopback_host_before_ticket_claim(knowledge):
    from app.mcp_servers.knowledge import create_server
    app,gateway,rag,cfg=knowledge
    server=create_server(cfg,gateway.store,app.state.tool_repo,rag)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server),base_url='http://evil.example') as client:
        response=await client.post('/api/v1/internal/knowledge/chunks/read',json={'chunk_id':'chunk'},
            headers={'Authorization':'Bearer knowledge-test'})
    assert response.status_code==403
    assert response.json()['code']=='MCP_HOST_DENIED'


async def test_agent_document_read_uses_gateway_and_rejects_general_agent(knowledge):
    from app.adapters.remote_rag import RemoteRagService
    from app.schemas.mcp import GatewayCallContext
    app, gateway, rag, cfg = knowledge
    context = await run_context(app)
    remote = RemoteRagService(gateway, cfg)
    result = await remote.read(dict(anchor_chunk_id='chunk', mode='section'),
        gateway_context=GatewayCallContext(context, monotonic()+10, agent_id='knowledge_agent'))
    assert result['items'][0]['content'] == '每天可以预约一次。'
    with pytest.raises(AppError) as error:
        await remote.read(dict(anchor_chunk_id='chunk', mode='section'),
            gateway_context=GatewayCallContext(context, monotonic()+10, agent_id='general_agent'))
    assert error.value.code == 'TOOL_NOT_ALLOWED'


async def test_shared_remote_reader_audits_expansion_under_parent_budget(knowledge):
    from app.adapters.remote_rag import RemoteRagService
    from app.schemas.mcp import GatewayCallContext
    from app.services.knowledge_reading import KnowledgeReadingService
    from app.services.run_budget import RunBudgetState
    app,gateway,rag,cfg=knowledge
    context=await run_context(app)
    budget=RunBudgetState(10,4,monotonic()+20)
    result=await KnowledgeReadingService(RemoteRagService(gateway,cfg),None,cfg).retrieve('整篇文档',
        gateway_context=GatewayCallContext(context,monotonic()+15,budget=budget,agent_id='knowledge_agent'))
    assert result['items'][0]['content']=='每天可以预约一次。'
    assert '全部' in result['reading_scope'] and budget.action_calls==2
    assert await app.state.tool_repo.list_for_runs(context.user_id,context.conversation_id,[context.run_id])=={}
