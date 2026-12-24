import json
from time import time
from uuid import uuid4
from starlette.routing import Route
from starlette.responses import JSONResponse
from app.core.errors import AppError
from app.mcp_servers.common import create_business_server
from app.services.rag import verified_source


def create_server(settings, store, audit, rag):
    app = create_business_server('knowledge', settings, store, audit, rag=rag)
    async def read(request):
        request_id = str(uuid4())
        try:
            body=b''
            async for chunk in request.stream():
                if len(body)+len(chunk)>1024: raise ValueError('Oversized body')
                body+=chunk
            args = json.loads(body)
            if not isinstance(args, dict) or set(args) != {'chunk_id'} or not isinstance(args['chunk_id'], str): raise ValueError('Invalid body')
            invocation = await store.claim_source_read(request.headers.get('X-Campus-Invocation'), args['chunk_id'])
            import asyncio
            async with asyncio.timeout(max(.001, invocation.expires_at-time())):
                item = verified_source(await rag.source(args['chunk_id']))
            return JSONResponse({'data': item, 'error':None, 'request_id':request_id})
        except Exception as exc:
            code = exc.code if isinstance(exc, AppError) and exc.code in ('KNOWLEDGE_NOT_FOUND','MCP_CONTEXT_INVALID','MCP_INVOCATION_REPLAY') else 'KNOWLEDGE_UNAVAILABLE'
            return JSONResponse({'data':None,'error':{'code':code,'message':'资料原文暂时不可用。','request_id':request_id},'request_id':request_id},
                status_code=exc.status if isinstance(exc, AppError) else 503)
    app.router.routes.append(Route('/api/v1/internal/knowledge/chunks/read', read, methods=['POST']))
    return app
