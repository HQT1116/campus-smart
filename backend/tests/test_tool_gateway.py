from time import monotonic
import pytest
from app.schemas.mcp import GatewayCallContext
from app.schemas.tools import ToolRequest
from app.services.run_budget import RunBudgetState
from app.core.errors import AppError
from test_mcp_business import remote, run_context
from test_business_api import business


async def test_budget_reserved_once_and_agent_whitelist_is_enforced(remote):
    _, app, gateway, *_ = remote
    context = await run_context(app)
    budget = RunBudgetState(10, 1, monotonic()+15)
    call = GatewayCallContext(context, monotonic()+5, budget=budget, agent_id='billing_agent')
    events = []
    async def emit(kind, payload): events.append((kind, payload))
    result = await gateway.invoke(call, ToolRequest(id='x', name='list_bills', arguments={}), emit)
    assert result.data['items'] == []
    assert budget.action_calls == 1
    with pytest.raises(AppError) as error:
        await gateway.invoke(call, ToolRequest(id='x2', name='list_bills', arguments={}), emit)
    assert error.value.code == 'ORCHESTRATION_BUDGET_EXHAUSTED'
    denied = GatewayCallContext(context, monotonic()+5, agent_id='knowledge_agent')
    with pytest.raises(AppError) as error:
        await gateway.invoke(denied, ToolRequest(id='x3', name='list_bills', arguments={}), emit)
    assert error.value.code == 'TOOL_NOT_ALLOWED'


@pytest.mark.parametrize('cancel_count',[2,3])
async def test_repeated_cancellation_waits_for_durable_audit_settlement(cancel_count):
    import asyncio
    from app.core.config import Settings
    from app.schemas.tools import ToolContext
    from app.services.tool_gateway import ToolGateway
    started,settling,release=asyncio.Event(),asyncio.Event(),asyncio.Event()
    class Audit:
        completed=False
        async def start(self,*args): return {'tool_call_id':'call'}
        async def finish(self,*args,**kwargs):
            settling.set();await release.wait();self.completed=True
            assert args[2]=='interrupted'
            return {'tool_call_id':'call','status':'interrupted'}
    class Client:
        async def discover(self,*args,**kwargs): pass
        async def call(self,*args,**kwargs): started.set();await asyncio.Event().wait()
    class Store:
        async def issue(self,*args): return 'ticket'
        async def cancel(self,*args): pass
    async def emit(*args): pass
    audit=Audit()
    gateway=ToolGateway(Client(),Store(),audit,Settings(_env_file=None))
    context=ToolContext(user_id='u',conversation_id='c',run_id='r')
    runner=asyncio.create_task(gateway.invoke(GatewayCallContext(context,monotonic()+10),ToolRequest(id='x',name='list_bills',arguments={}),emit))
    await asyncio.wait_for(started.wait(),1);runner.cancel()
    await asyncio.wait_for(settling.wait(),1)
    for _ in range(cancel_count-1):
        runner.cancel();await asyncio.sleep(0)
    release.set()
    with pytest.raises(asyncio.CancelledError): await runner
    assert audit.completed
