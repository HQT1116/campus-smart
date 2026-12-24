import asyncio
from time import monotonic
import pytest
from mcp import types
from app.core.errors import AppError
from app.core.config import Settings
from mcp_helpers import protocol_server


def definition():
    from app.services.tool_registry import contracts
    contract = contracts['list_bills']
    return dict(name='list_bills', inputSchema=contract.input_schema(), outputSchema=contract.output_schema())


def cfg():
    return Settings(_env_file=None, mcp_billing_service_token='internal-test')


async def test_real_protocol_discovery_and_structured_result():
    from app.adapters.mcp_client import McpClientAdapter
    async def handler(name, arguments):
        return dict(contract_version=1, data=dict(simulated=True, items=[]))
    async with protocol_server([definition(), dict(name='confirm_bill', inputSchema={'type': 'object'})], handler) as transport:
        client = McpClientAdapter(cfg(), transport=transport)
        assert set(await client.discover('billing', deadline=monotonic()+5)) == {'list_bills'}
        result = await client.call('billing', 'list_bills', {}, ticket='opaque', deadline=monotonic()+5)
        assert result == {'simulated': True, 'items': []}
        await client.close()


@pytest.mark.parametrize('response,code', [
    (types.CallToolResult(isError=True, content=[types.TextContent(type='text', text='private provider token')]), 'TOOL_DEPENDENCY_ERROR'),
    (types.CallToolResult(content=[types.TextContent(type='text', text='looks successful')]), 'MCP_RESULT_INVALID'),
    (types.CallToolResult(content=[], structuredContent={'contract_version': 2, 'data': {}}), 'MCP_RESULT_INVALID'),
])
async def test_errors_and_unstructured_results_never_become_evidence(response, code):
    from app.adapters.mcp_client import McpClientAdapter
    async def handler(*_): return response
    async with protocol_server([definition()], handler) as transport:
        client = McpClientAdapter(cfg(), transport=transport)
        with pytest.raises(AppError) as error:
            await client.call('billing', 'list_bills', {}, ticket='opaque', deadline=monotonic()+5)
        assert error.value.code == code
        assert 'private' not in error.value.message


async def test_timeout_does_not_repeat_tool_call_and_client_closes():
    from app.adapters.mcp_client import McpClientAdapter
    called = []
    async def handler(*_):
        called.append(1)
        await asyncio.sleep(5)
        return {}
    async with protocol_server([definition()], handler) as transport:
        client = McpClientAdapter(cfg(), transport=transport)
        await client.discover('billing', deadline=monotonic()+5)
        with pytest.raises(AppError) as error:
            await client.call('billing', 'list_bills', {}, ticket='opaque', deadline=monotonic()+.05)
        assert error.value.code == 'TOOL_TIMEOUT'
        assert len(called) == 1
        await client.close()
        with pytest.raises(AppError):
            await client.discover('billing', deadline=monotonic()+5)


async def test_wire_bytes_are_limited_before_sdk_json_allocation():
    import httpx
    from app.adapters.mcp_client import BoundedTransport
    consumed=[]
    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(20): consumed.append(1);yield b'x'*100
        async def aclose(self): pass
    async def handler(request):return httpx.Response(200,stream=Stream())
    async with httpx.AsyncClient(transport=BoundedTransport(httpx.MockTransport(handler),250)) as client:
        with pytest.raises(AppError) as caught: await client.get('http://127.0.0.1/test')
    assert caught.value.code=='MCP_RESULT_LIMIT' and len(consumed)==3
