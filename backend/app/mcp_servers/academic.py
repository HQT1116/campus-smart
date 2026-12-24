import asyncio
import json
from time import monotonic, time
from uuid import uuid4
from pydantic import ValidationError
from mcp import types
from mcp.server.lowlevel import Server
from app.core.errors import AppError
from app.services.tool_registry import contracts
from app.adapters.mcp_client import SAFE_ERRORS
from app.mcp_servers.common import transport_app


def create_server(settings, store, papers):
    server=Server('academic_server',version='1.0.0')
    selected={name:contracts[name] for name in ('search_papers','get_paper')}
    @server.list_tools()
    async def listing():
        return [types.Tool(name=name,inputSchema=contract.input_schema(),outputSchema=contract.output_schema(),
            description='查询公开论文元数据和摘要，不读取全文。') for name,contract in selected.items()]
    @server.call_tool(validate_input=False)
    async def call(name,arguments):
        request_id=str(uuid4())
        try:
            if name not in selected:raise AppError('TOOL_NOT_ALLOWED','该工具未开放。',400)
            invocation=await store.claim(server.request_context.request.headers.get('X-Campus-Invocation'),'academic',name,arguments)
            request_id=invocation.request_id
            if invocation.context or invocation.working_history:raise AppError('MCP_CONTEXT_INVALID','学术工具上下文无效。',403)
            try:args=selected[name].input_type.model_validate(arguments)
            except ValidationError:raise AppError('TOOL_ARGUMENTS_INVALID','论文参数不符合要求。',400) from None
            remaining=invocation.expires_at-time()
            if remaining<=0:raise AppError('MCP_CONTEXT_INVALID','工具执行上下文已过期。',403)
            async with asyncio.timeout(remaining):
                data=await (papers.search(args,deadline=monotonic()+remaining) if name=='search_papers' else papers.get(args,deadline=monotonic()+remaining))
            data=selected[name].validate_output(data,'legacy_v1')
            if len(json.dumps(data,ensure_ascii=False).encode())>settings.academic_result_max_bytes:raise AppError('PAPER_RESULT_LIMIT','论文结果超过容量。',503)
            result=dict(contract_version=1,data=data)
            return types.CallToolResult(content=[types.TextContent(type='text',text=json.dumps(result,ensure_ascii=False))],structuredContent=result)
        except asyncio.CancelledError:raise
        except Exception as exc:
            code=exc.code if isinstance(exc,AppError) and exc.code in SAFE_ERRORS else 'TOOL_TIMEOUT' if isinstance(exc,TimeoutError) else 'PAPER_UPSTREAM_UNAVAILABLE'
            result=dict(code=code,message=SAFE_ERRORS[code][0],request_id=request_id)
            return types.CallToolResult(isError=True,content=[types.TextContent(type='text',text=json.dumps(result,ensure_ascii=False))],structuredContent=result)
    return transport_app(server,'academic',settings)
