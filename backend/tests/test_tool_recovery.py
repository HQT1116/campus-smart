import json
from time import monotonic

import pytest

from app.core.config import Settings
from app.core.errors import AppError
from app.schemas.mcp import GatewayCallContext
from app.schemas.tools import ToolContext, ToolRequest
from app.services.agent import AgentService
from app.services.tool_gateway import ToolGateway
from app.services.tool_recovery import recoverability, retry_read
from app.services.tools import ToolExecutor
from app.services.run_budget import RunBudgetState, current_budget


class DecisionModel:
    def __init__(self, decisions):
        self.decisions = list(decisions)
        self.inputs = []

    async def decide_tools(self, messages, definitions):
        self.inputs.append(json.loads(json.dumps(messages)))
        return self.decisions.pop(0)

    async def stream(self, messages):
        from app.adapters.llm import ModelChunk
        yield ModelChunk(content='工具失败后仍然完成了处理。')
        yield ModelChunk(finish_reason='stop')


class FlakyExecutor:
    def __init__(self):
        self.attempts = 0

    def definitions(self):
        return []

    async def execute(self, context, request, emit, **kwargs):
        self.attempts += 1
        if self.attempts == 1:
            raise AppError('TOOL_DEPENDENCY_ERROR', '依赖暂时不可用。', 503)
        return {'simulated': True, 'items': []}


@pytest.mark.asyncio
async def test_agent_returns_tool_failure_to_model_and_allows_next_decision():
    model = DecisionModel([
        {'calls': [{'id': 'c1', 'name': 'list_venues', 'arguments': {}}]},
        {'calls': [{'id': 'c2', 'name': 'list_venues', 'arguments': {}}]},
        {'calls': []},
    ])
    executor = FlakyExecutor()
    agent = AgentService(model, executor, Settings(_env_file=None))
    events = []

    async def emit(kind, payload):
        events.append((kind, payload))

    chunks = [chunk async for chunk in agent.stream('u', {'conversation_id': 'c', 'run_id': 'r'},
        [{'role': 'system', 'content': 'query'}, {'role': 'user', 'content': '场馆'}], emit)]

    assert executor.attempts == 2
    tool_messages = [m for m in model.inputs[1] if m.get('role') == 'tool']
    assert tool_messages and json.loads(tool_messages[-1]['content'])['error']['code'] == 'TOOL_DEPENDENCY_ERROR'
    assert any(m.get('tool_call_id') == 'c2' and json.loads(m['content']).get('items') == [] for m in model.inputs[2] if m.get('role') == 'tool')
    assert ''.join(chunk.content for chunk in chunks) == '工具失败后仍然完成了处理。'


class FlakyClient:
    def __init__(self):
        self.calls = 0

    async def discover(self, *args, **kwargs):
        return None

    async def call(self, *args, **kwargs):
        self.calls += 1
        if self.calls < 3:
            raise AppError('TOOL_TIMEOUT', '工具查询超时。', 503)
        return {'items': [], 'simulated': True}


class InvocationStore:
    async def issue(self, invocation):
        return 'ticket'

    async def cancel(self, ticket):
        return None


class Audit:
    async def start(self, *args):
        return {'tool_call_id': 'call-1'}

    async def finish(self, *args, **kwargs):
        return {'tool_call_id': 'call-1', 'status': 'succeeded'}

    async def authorize_invocation(self, *args, **kwargs):
        return None


@pytest.mark.asyncio
async def test_gateway_retries_transient_read_failures_with_bounded_attempts():
    client = FlakyClient()
    gateway = ToolGateway(client, InvocationStore(), Audit(), Settings(
        _env_file=None, tool_retry_backoff_seconds=0.001))
    context = ToolContext(user_id='u', conversation_id='c', run_id='r')
    call = GatewayCallContext(context, monotonic() + 2)

    async def emit(*args):
        return None

    result = await gateway.invoke(call, ToolRequest(id='x', name='list_venues', arguments={}), emit)
    assert result.data['items'] == [] and client.calls == 3


def test_write_parameter_errors_are_returned_for_agent_correction():
    assert recoverability('TOOL_ARGUMENTS_INVALID', write=True) == 'invalid_input'
    assert recoverability('VALIDATION_ERROR', write=True) == 'invalid_input'
    assert recoverability('TOOL_RESULT_LIMIT') == 'invalid_input'
    assert recoverability('MCP_RESULT_LIMIT') == 'invalid_input'


@pytest.mark.asyncio
async def test_retry_read_reserves_each_physical_attempt():
    calls = 0
    retries = 0

    async def operation():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise AppError('TOOL_TIMEOUT', '工具查询超时。', 503)
        return {'ok': True}

    async def before_retry():
        nonlocal retries
        retries += 1

    result, attempts = await retry_read(operation, deadline=monotonic() + 2,
        max_attempts=3, backoff_seconds=0, before_retry=before_retry)
    assert result == {'ok': True} and attempts == 2 and calls == 2 and retries == 1


@pytest.mark.asyncio
async def test_legacy_tool_executor_counts_physical_retries_in_run_budget():
    class Business:
        calls = 0

        async def list_venues(self):
            self.calls += 1
            if self.calls == 1:
                raise AppError('TOOL_TIMEOUT', '工具查询超时。', 503)
            return {'simulated': True, 'items': []}

    class Audit: 
        async def start(self, *args): return {'tool_call_id': 'call-1'}
        async def finish(self, *args, **kwargs): return {'tool_call_id': 'call-1', 'status': 'succeeded'}

    from app.schemas.tools import ToolContext, ToolRequest
    from app.core.config import Settings
    budget = RunBudgetState(4, 4, monotonic() + 5)
    token = current_budget.set(budget)
    try:
        executor = ToolExecutor(Business(), Audit(), Settings(_env_file=None, tool_retry_backoff_seconds=0))
        async def emit(*args): pass
        result = await executor.execute(ToolContext(user_id='u', conversation_id='c', run_id='r'),
            ToolRequest(id='x', name='list_venues', arguments={}), emit)
    finally:
        current_budget.reset(token)
    assert result['items'] == [] and executor.business.calls == 2
    assert list(budget.read_attempts.values()) == [2]
