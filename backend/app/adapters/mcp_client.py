"""Official SDK behind application contracts; each operation owns its session."""
import asyncio
import json
from contextlib import asynccontextmanager
from time import monotonic
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from app.core.errors import AppError
from app.schemas.mcp import WireResult
from app.services.tool_registry import contracts, approve_discovery

SAFE_ERRORS = {
    'KNOWLEDGE_NOT_FOUND': ('资料不存在或已停用。', 404),
    'KNOWLEDGE_CHANGED': ('资料已更新，请重新检索。', 409),
    'KNOWLEDGE_INDEX_INCONSISTENT': ('资料原文或索引核验失败。', 503),
    'KNOWLEDGE_READ_LIMIT': ('文档超过本轮阅读容量。', 503),
    'RAG_TIMEOUT': ('资料检索超时。', 503),
    'EMBEDDING_TIMEOUT': ('向量服务超时。', 503),
    'EMBEDDING_UNAVAILABLE': ('向量服务暂时不可用。', 503),
    'PAPER_NOT_FOUND': ('论文不存在。', 404),
    'PAPER_QUERY_INVALID': ('论文检索条件无效。', 400),
    'PAPER_RATE_LIMITED': ('论文请求超过上游限流期限。', 503),
    'PAPER_UPSTREAM_UNAVAILABLE': ('论文上游暂时不可用。', 503),
    'PAPER_RESPONSE_INVALID': ('论文元数据未通过校验。', 503),
    'PAPER_RESULT_LIMIT': ('论文结果超过容量。', 503),
    'TOOL_ARGUMENTS_INVALID': ('工具参数不符合要求。', 400),
    'TOOL_NOT_ALLOWED': ('该工具未开放。', 400),
    'TOOL_TIMEOUT': ('工具查询超时。', 503),
    'VENUE_NOT_FOUND': ('场馆不存在。', 404),
    'VALIDATION_ERROR': ('业务参数无效，请检查日期、时段、类型和金额。', 400),
    'SLOT_UNAVAILABLE': ('该模拟时段已被预约，请选择其他时段。', 409),
    'RESOURCE_FORBIDDEN': ('资源归属无效。', 403),
    'RUN_EXPIRED': ('本轮执行已结束。', 409),
    'TOOL_TASK_INVALID': ('工具任务归属无效。', 409),
    'TOOL_AUDIT_UNAVAILABLE': ('工具审计暂时不可用。', 503),
    'MCP_CONTEXT_INVALID': ('工具执行上下文无效。', 403),
    'MCP_CONTEXT_UNAVAILABLE': ('工具执行授权暂时不可用。', 503),
    'MCP_INVOCATION_REPLAY': ('工具执行授权已被使用。', 403),
    'MCP_RESULT_INVALID': ('工具返回结果不符合契约。', 503),
    'MCP_RESULT_LIMIT': ('工具结果超过容量限制。', 503),
}


def transport_error(exc):
    # AnyIO task groups wrap exceptions raised inside SDK context managers.
    if isinstance(exc, BaseExceptionGroup):
        leaves = [transport_error(child) for child in exc.exceptions]
        return next((error for error in leaves if error.code != 'MCP_SERVER_UNAVAILABLE'), leaves[0])
    if isinstance(exc, AppError): return exc
    if isinstance(exc, TimeoutError): return AppError('TOOL_TIMEOUT', '工具查询超时。', 503)
    return AppError('MCP_SERVER_UNAVAILABLE', '领域工具服务暂时不可用。', 503)


class BoundedStream(httpx.AsyncByteStream):
    def __init__(self,stream,limit): self.stream,self.limit=stream,limit
    async def __aiter__(self):
        size=0
        async for chunk in self.stream:
            size+=len(chunk)
            if size>self.limit:
                await self.stream.aclose()
                raise AppError('MCP_RESULT_LIMIT','工具传输结果超过容量。',503)
            yield chunk
    async def aclose(self): await self.stream.aclose()


class BoundedTransport(httpx.AsyncBaseTransport):
    def __init__(self,inner,limit,*,owns_inner=True): self.inner,self.limit,self.owns_inner=inner,limit,owns_inner
    async def handle_async_request(self,request):
        response=await self.inner.handle_async_request(request)
        # Internal servers use identity encoding; reject compressed expansion.
        if response.headers.get('content-encoding','identity')!='identity':
            await response.aclose()
            raise AppError('MCP_RESULT_INVALID','工具传输格式无效。',503)
        try: declared=int(response.headers.get('content-length','0'))
        except ValueError: declared=self.limit+1
        if declared>self.limit:
            await response.aclose()
            raise AppError('MCP_RESULT_LIMIT','工具传输结果超过容量。',503)
        response.stream=BoundedStream(response.stream,self.limit)
        return response
    async def aclose(self):
        if self.owns_inner: await self.inner.aclose()


class McpClientAdapter:
    def __init__(self, settings, *, transport=None):
        self.settings, self.transport = settings, transport
        self.cache, self.closed = {}, False
        self.active={}
        self.slots = {domain: asyncio.Semaphore(settings.mcp_max_in_flight_per_server)
                      for domain in ('venue', 'billing', 'knowledge', 'academic')}

    @asynccontextmanager
    async def _session(self, server_id, ticket=None):
        self._ensure_open()
        owner=asyncio.current_task()
        self.active[owner]=self.active.get(owner,0)+1
        headers = {'Authorization': 'Bearer ' + getattr(self.settings, f'mcp_{server_id}_service_token').get_secret_value()}
        headers['Accept-Encoding']='identity'
        if ticket is not None: headers['X-Campus-Invocation'] = ticket
        transport=BoundedTransport(self.transport or httpx.AsyncHTTPTransport(retries=0),self.settings.mcp_wire_max_bytes,owns_inner=self.transport is None)
        # Reads use the enclosing initialize/discovery/operation deadline. A
        # connection timeout must not cut off valid, slower domain responses.
        phase_timeout=self.settings.mcp_connect_timeout_seconds
        timeout=httpx.Timeout(None,connect=phase_timeout,write=phase_timeout,pool=phase_timeout)
        try:
            async with httpx.AsyncClient(headers=headers, transport=transport, follow_redirects=False,
                    trust_env=False, timeout=timeout) as http:
                async with streamable_http_client(getattr(self.settings, f'mcp_{server_id}_url'), http_client=http) as (read, write, _):
                    async with ClientSession(read, write) as session:
                        async with asyncio.timeout(self.settings.mcp_connect_timeout_seconds):
                            await session.initialize()
                        yield session
        finally:
            self.active[owner]-=1
            if not self.active[owner]:self.active.pop(owner)

    def _ensure_open(self):
        if self.closed: raise AppError('MCP_SERVER_UNAVAILABLE', '工具连接已关闭。', 503)

    async def discover(self, server_id, *, deadline):
        self._ensure_open()
        cached = self.cache.get(server_id)
        if cached and cached[0] > monotonic(): return cached[1]
        try:
            async with asyncio.timeout_at(min(deadline, monotonic()+self.settings.mcp_connect_timeout_seconds)):
                async with self.slots[server_id], self._session(server_id) as session:
                    tools, cursor = [], None
                    for _ in range(4):
                        result = await session.list_tools(cursor=cursor)
                        tools.extend(tool.model_dump(by_alias=True, exclude_none=True) for tool in result.tools)
                        if len(json.dumps(tools, ensure_ascii=False).encode()) > self.settings.mcp_wire_max_bytes:
                            raise AppError('MCP_RESULT_LIMIT', '工具发现结果超过容量。', 503)
                        cursor = result.nextCursor
                        if cursor is None: break
                    else: raise AppError('MCP_CONTRACT_MISMATCH', '工具发现分页超过限制。', 503)
                    approved = approve_discovery(server_id, tools)
                    self.cache[server_id] = (monotonic()+self.settings.mcp_discovery_ttl_seconds, approved)
                    return approved
        except AppError: raise
        except Exception as exc:
            raise transport_error(exc) from None

    async def call(self, server_id, name, arguments, *, ticket, deadline, projection='legacy_v1'):
        self._ensure_open()
        try:
            if name not in await self.discover(server_id, deadline=deadline):
                raise AppError('TOOL_NOT_ALLOWED', '该工具未通过准入。', 400)
            if len(json.dumps(arguments, ensure_ascii=False, allow_nan=False).encode()) > self.settings.mcp_wire_max_bytes//2:
                raise AppError('TOOL_ARGUMENTS_INVALID', '工具参数超过容量。', 400)
            async with asyncio.timeout_at(deadline):
                async with self.slots[server_id], self._session(server_id, ticket) as session:
                    try:
                        response = await session.call_tool(name, arguments)
                    except RuntimeError:
                        raise AppError('MCP_RESULT_INVALID', '工具返回结果不符合契约。', 503) from None
            raw = response.model_dump_json(by_alias=True).encode()
            if len(raw) > self.settings.mcp_wire_max_bytes:
                raise AppError('MCP_RESULT_LIMIT', '工具结果超过容量限制。', 503)
            if response.isError:
                code = (response.structuredContent or {}).get('code')
                if code in SAFE_ERRORS:
                    message, status = SAFE_ERRORS[code]
                    raise AppError(code, message, status)
                raise AppError('TOOL_DEPENDENCY_ERROR', '领域工具处理失败。', 503)
            try:
                result = WireResult.model_validate(response.structuredContent)
                data = contracts[name].validate_output(result.data, projection)
            except (ValueError, TypeError):
                raise AppError('MCP_RESULT_INVALID', '工具返回结果不符合契约。', 503) from None
            maximum = contracts[name].max_bytes if server_id == 'knowledge' else min(contracts[name].max_bytes, self.settings.tool_result_max_bytes)
            if len(json.dumps(data, ensure_ascii=False, allow_nan=False).encode()) > maximum:
                raise AppError('MCP_RESULT_LIMIT', '工具结果超过容量限制。', 503)
            return data
        except AppError: raise
        except TimeoutError:
            raise AppError('TOOL_TIMEOUT', '工具查询超时。', 503) from None
        except Exception as exc:
            raise transport_error(exc) from None

    async def close(self):
        self.closed = True
        self.cache.clear()
        tasks=[task for task in self.active if task is not asyncio.current_task()]
        for task in tasks:task.cancel()
        if tasks:await asyncio.gather(*tasks,return_exceptions=True)
        if self.transport is not None:await self.transport.aclose()
