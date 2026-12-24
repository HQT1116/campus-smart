"""Opaque, expiring, single-claim internal invocation tickets."""
import hashlib
import json
import math
import secrets
from time import time
from app.core.errors import AppError
from app.schemas.mcp import Invocation, SourceReadInvocation

CLAIM_SCRIPT = """
local raw = redis.call('GET', KEYS[1])
if not raw then return nil end
local record = cjson.decode(raw)
if record.state ~= 'issued' then return 'REPLAY' end
record.state = 'claimed'
redis.call('SET', KEYS[1], cjson.encode(record), 'KEEPTTL')
return raw
"""


def arguments_digest(arguments):
    return hashlib.sha256(json.dumps(arguments, sort_keys=True, ensure_ascii=False,
        allow_nan=False, separators=(',', ':')).encode()).hexdigest()


class McpInvocationStore:
    def __init__(self, redis, *, ttl=45, namespace='campus:mcp:invocation:'):
        self.redis, self.ttl, self.namespace = redis, ttl, namespace

    def _key(self, ticket):
        if not isinstance(ticket, str) or not 20 <= len(ticket) <= 128:
            raise AppError('MCP_CONTEXT_INVALID', '工具执行上下文无效。', 403)
        return self.namespace + hashlib.sha256(ticket.encode()).hexdigest()

    async def issue(self, invocation):
        remaining = min(self.ttl, invocation.expires_at-time())
        if remaining <= 0:
            raise AppError('MCP_CONTEXT_INVALID', '工具执行上下文已过期。', 403)
        ticket = secrets.token_urlsafe(32)
        try:
            saved = await self.redis.set(self._key(ticket), json.dumps(
                {'state': 'issued', 'invocation': invocation.model_dump()}, ensure_ascii=False, allow_nan=False),
                ex=max(1, math.ceil(remaining)), nx=True)
            if not saved: raise RuntimeError('ticket collision')
        except Exception:
            raise AppError('MCP_CONTEXT_UNAVAILABLE', '工具执行授权暂时不可用。', 503) from None
        return ticket

    async def _claim(self, ticket):
        key = self._key(ticket)
        try:
            raw = await self.redis.eval(CLAIM_SCRIPT, 1, key)
        except Exception:
            raise AppError('MCP_CONTEXT_UNAVAILABLE', '工具执行授权暂时不可用。', 503) from None
        if raw in ('REPLAY', b'REPLAY'):
            raise AppError('MCP_INVOCATION_REPLAY', '工具执行授权已被使用。', 403)
        return raw

    async def claim(self, ticket, server_id, name, arguments):
        raw = await self._claim(ticket)
        try:
            invocation = Invocation.model_validate(json.loads(raw)['invocation'])
            if (invocation.server_id != server_id or invocation.name != name
                    or invocation.expires_at <= time()
                    or invocation.arguments_digest != arguments_digest(arguments)):
                raise ValueError('invalid binding')
            return invocation
        except (TypeError, ValueError, KeyError):
            raise AppError('MCP_CONTEXT_INVALID', '工具执行上下文无效或已过期。', 403) from None

    async def claim_source_read(self, ticket, chunk_id):
        raw = await self._claim(ticket)
        try:
            invocation = SourceReadInvocation.model_validate(json.loads(raw)['invocation'])
            if invocation.chunk_id != chunk_id or invocation.expires_at <= time(): raise ValueError('Invalid source ticket')
            return invocation
        except (TypeError, ValueError, KeyError):
            raise AppError('MCP_CONTEXT_INVALID', '原文读取上下文无效。', 403) from None

    async def cancel(self, ticket):
        try:
            await self.redis.delete(self._key(ticket))
        except Exception:
            raise AppError('MCP_CONTEXT_UNAVAILABLE', '工具执行授权暂时不可用。', 503) from None

    async def close(self):
        await self.redis.aclose()
