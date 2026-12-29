"""Internal transport guard and final domain execution authorization."""
import asyncio
import hmac
import json
import re
from contextlib import asynccontextmanager
from time import time
from uuid import uuid4
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from app.core.errors import AppError
from app.schemas.mcp import CorrelatedToolContext, CorrelatedRuntimeToolContext
from app.services.tool_registry import contracts
from app.adapters.mcp_client import SAFE_ERRORS


class ServiceGuard:
    def __init__(self, app, token, settings):
        self.app, self.token, self.settings = app, token, settings
        self.in_flight = 0

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http': return await self.app(scope, receive, send)
        headers = {key.lower(): value for key, value in scope.get('headers', [])}
        auth = headers.get(b'authorization', b'')
        if not self.token or not hmac.compare_digest(auth, ('Bearer '+self.token).encode()):
            return await JSONResponse({'code':'MCP_AUTH_REQUIRED','message':'需要内部服务身份。','request_id':str(uuid4())}, status_code=401)(scope, receive, send)
        if headers.get(b'origin'):
            return await JSONResponse({'code':'MCP_ORIGIN_DENIED','message':'内部服务不接受浏览器请求。','request_id':str(uuid4())}, status_code=403)(scope, receive, send)
        if not re.fullmatch(rb'(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]{1,5})?',headers.get(b'host',b'').lower()):
            return await JSONResponse({'code':'MCP_HOST_DENIED','message':'内部服务地址无效。','request_id':str(uuid4())},status_code=403)(scope,receive,send)
        if self.in_flight >= self.settings.mcp_server_max_in_flight:
            return await JSONResponse({'code':'MCP_SERVER_BUSY','message':'领域服务繁忙。','request_id':str(uuid4())}, status_code=503)(scope, receive, send)
        self.in_flight += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.in_flight -= 1


class McpEndpoint:
    def __init__(self, manager): self.manager = manager
    async def __call__(self, scope, receive, send):
        await self.manager.handle_request(scope, receive, send)


def create_business_server(server_id, settings, store, audit, business=None, workflow=None, *, rag=None):
    server = Server(f'{server_id}_server', version='1.0.0')
    selected = {name: contract for name, contract in contracts.items() if contract.server_id == server_id}
    @server.list_tools()
    async def listing():
        return [types.Tool(name=name, description=f'校园{server_id}领域工具',
            inputSchema=contract.input_schema(), outputSchema=contract.output_schema()) for name, contract in selected.items()]

    @server.call_tool(validate_input=False)
    async def call(name, arguments):
        request_id = str(uuid4())
        try:
            if name not in selected: raise AppError('TOOL_NOT_ALLOWED', '该工具未开放。', 400)
            invocation = await store.claim(server.request_context.request.headers.get('X-Campus-Invocation'), server_id, name, arguments)
            request_id = invocation.request_id
            contract = selected[name]
            try:
                args = contract.input_type.model_validate(arguments)
                context_type = CorrelatedRuntimeToolContext if invocation.projection_mode == 'runtime_v1' else CorrelatedToolContext
                context = context_type.model_validate({**invocation.context, 'tool_call_id':invocation.tool_call_id})
            except ValidationError:
                raise AppError('TOOL_ARGUMENTS_INVALID', '工具参数不符合要求。', 400) from None
            remaining = invocation.expires_at-time()
            if remaining <= 0: raise AppError('MCP_CONTEXT_INVALID', '工具执行上下文已过期。', 403)
            async with asyncio.timeout(remaining):
                await audit.authorize_invocation(context, invocation.tool_call_id, name)
                if name == 'knowledge_search':
                    raw = await rag.retrieve(args.query, min(args.context_budget or settings.rag_context_max_tokens, settings.rag_context_max_tokens),
                        history=invocation.working_history if invocation.rewrite_reserved else None,
                        **({'document_id':args.document_id} if args.document_id else {}))
                    from app.schemas.mcp import KnowledgeItem
                    source_ids = {source['chunk_id'] for source in raw['sources']}
                    items = [{key:value for key,value in item.items() if key in KnowledgeItem.model_fields}
                        for item in raw['items'] if item['id'] in source_ids]
                    data = dict(status=raw['status'], knowledge_base_revision=raw['knowledge_base_revision'],
                        knowledge_base_id=settings.rag_knowledge_base_id, sources=raw['sources'], items=items,
                        degraded_steps=raw.get('degraded_steps', []), needs_clarification=raw.get('needs_clarification', False))
                elif name == 'knowledge_read': data = await rag.read(args.model_dump())
                elif name == 'list_venues': data = await business.list_venues()
                elif name == 'check_availability': data = await business.check_availability(args.venue_id, args.date)
                elif name == 'list_bills':
                    data = await (business.runtime_bills(context.user_id) if invocation.projection_mode == 'runtime_v1' else business.list_bills(context.user_id))
                elif name == 'list_reservations':
                    data = await (business.runtime_reservations(context.user_id) if invocation.projection_mode == 'runtime_v1' else business.list_reservations(context.user_id))
                else:
                    data = await workflow.prepare(context.user_id, 'bill' if name == 'preview_bill' else 'reservation',
                        args.model_dump(exclude={'reset'}, exclude_none=True), context.conversation_id, context=context, reset=args.reset)
                data = contract.validate_output(data, invocation.projection_mode)
                await audit.authorize_invocation(context, invocation.tool_call_id, name)
            maximum = contract.max_bytes if server_id == 'knowledge' else min(contract.max_bytes, settings.tool_result_max_bytes)
            if len(json.dumps(data, ensure_ascii=False, allow_nan=False).encode()) > maximum:
                raise AppError('MCP_RESULT_LIMIT', '工具结果超过容量限制。', 503)
            result = dict(contract_version=1, data=data)
            return types.CallToolResult(content=[types.TextContent(type='text', text=json.dumps(result, ensure_ascii=False))], structuredContent=result)
        except asyncio.CancelledError: raise
        except Exception as exc:
            code = 'TOOL_TIMEOUT' if isinstance(exc, TimeoutError) else exc.code if isinstance(exc, AppError) and exc.code in SAFE_ERRORS else 'TOOL_DEPENDENCY_ERROR'
            message = SAFE_ERRORS.get(code, ('领域工具处理失败。', 503))[0]
            result = dict(code=code, message=message, request_id=request_id)
            return types.CallToolResult(isError=True, content=[types.TextContent(type='text', text=json.dumps(result, ensure_ascii=False))], structuredContent=result)

    return transport_app(server, server_id, settings)


def transport_app(server, server_id, settings):
    manager = StreamableHTTPSessionManager(server, json_response=True, stateless=True,
        max_request_body_size=settings.mcp_wire_max_bytes, security_settings=TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=['127.0.0.1:*','localhost:*','[::1]:*'], allowed_origins=[]))
    @asynccontextmanager
    async def lifespan(app):
        async with manager.run(): yield
    app = Starlette(routes=[Route('/api/v1/mcp', McpEndpoint(manager), methods=['POST','GET','DELETE'])], lifespan=lifespan)
    app.add_middleware(ServiceGuard, token=getattr(settings, f'mcp_{server_id}_service_token').get_secret_value(), settings=settings)
    return app
