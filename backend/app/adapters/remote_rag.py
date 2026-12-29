"""Existing RAG interface backed exclusively by the knowledge MCP server."""
import asyncio
from time import monotonic, time
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4
import httpx
from app.core.errors import AppError
from app.schemas.tools import ToolContext, ToolRequest
from app.schemas.mcp import GatewayCallContext, SourceReadInvocation
from app.services.run_budget import current_budget


class RemoteRagService:
    def __init__(self, gateway, settings): self.gateway, self.settings = gateway, settings

    async def retrieve(self, query, context_budget=None, *, history=None, gateway_context=None, document_id=None):
        if gateway_context is None:
            raise AppError('MCP_CONTEXT_INVALID', '检索缺少可信运行上下文。', 403)
        async def silent(*_): pass
        result = await self.gateway.invoke(gateway_context, ToolRequest(id=str(uuid4()), name='knowledge_search',
            arguments=dict(query=query, context_budget=context_budget, document_id=document_id)), silent, history=history)
        data = result.data
        return {**data, 'revision':data['knowledge_base_revision'], 'context':''}

    async def read(self, arguments, *, gateway_context=None):
        if gateway_context is None:
            raise AppError('MCP_CONTEXT_INVALID', '阅读缺少可信运行上下文。', 403)
        async def silent(*_): pass
        result = await self.gateway.invoke(gateway_context, ToolRequest(id=str(uuid4()),
            name='knowledge_read', arguments=arguments), silent)
        return result.data

    async def source(self, chunk_id, *, user):
        store = self.gateway.store
        ticket = await store.issue(SourceReadInvocation(user_id=user, chunk_id=chunk_id, expires_at=time()+self.settings.mcp_connect_timeout_seconds))
        parsed = urlsplit(self.settings.mcp_knowledge_url)
        endpoint = urlunsplit((parsed.scheme, parsed.netloc, '/api/v1/internal/knowledge/chunks/read', '', ''))
        try:
            async with asyncio.timeout(self.settings.mcp_connect_timeout_seconds):
                from app.adapters.mcp_client import BoundedTransport
                injected=self.gateway.client.transport
                transport=BoundedTransport(injected or httpx.AsyncHTTPTransport(retries=0),self.settings.mcp_wire_max_bytes,owns_inner=injected is None)
                async with httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False,
                        headers={'Authorization':'Bearer '+self.settings.mcp_knowledge_service_token.get_secret_value(), 'X-Campus-Invocation':ticket,'Accept-Encoding':'identity'}) as http:
                    response = await http.post(endpoint, json={'chunk_id':chunk_id})
                    if len(response.content) > self.settings.mcp_wire_max_bytes: raise ValueError('Oversized source')
                    if response.status_code == 404: raise AppError('KNOWLEDGE_NOT_FOUND', '资料不存在。', 404)
                    response.raise_for_status()
                    from app.services.rag import verified_source
                    return verified_source(response.json()['data'])
        except AppError: raise
        except Exception:
            raise AppError('KNOWLEDGE_UNAVAILABLE', '资料原文暂时不可用。', 503) from None
        finally:
            await store.cancel(ticket)
