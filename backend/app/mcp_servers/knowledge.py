import json
from time import time
from uuid import uuid4
from starlette.routing import Route
from starlette.responses import JSONResponse
from app.core.errors import AppError
from app.mcp_servers.common import create_business_server
from app.services.rag import verified_source
from app.schemas.knowledge_upload import UploadMetadata


def create_server(settings, store, audit, rag):
    app = create_business_server('knowledge', settings, store, audit, rag=rag)
    async def catalog(request):
        request_id = str(uuid4())
        repository = getattr(rag, 'repository', None)
        try:
            rows = await repository.published_catalog() if repository is not None else []
            return JSONResponse({'data':rows,'error':None,'request_id':request_id})
        except Exception:
            return JSONResponse({'data':None,'error':{'code':'KNOWLEDGE_UNAVAILABLE',
                'message':'资料目录暂时不可用。','request_id':request_id},'request_id':request_id},status_code=503)
    app.router.routes.append(Route('/api/v1/internal/knowledge/catalog', catalog, methods=['GET']))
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

    async def import_document(request):
        request_id = str(uuid4())
        try:
            content_length = request.headers.get('content-length')
            if content_length and int(content_length) > settings.mcp_knowledge_import_max_bytes + 1024 * 1024:
                raise AppError('DOCUMENT_LIMIT_EXCEEDED', '上传文件超过大小限制。', 413)
            form = await request.form(max_files=1, max_fields=8,
                                      max_part_size=settings.mcp_knowledge_import_max_bytes)
            upload = form.get('file')
            if upload is None or not hasattr(upload, 'filename'):
                raise AppError('DOCUMENT_FILE_REQUIRED', '必须上传资料文件。', 400)
            try:
                metadata = UploadMetadata(
                    source_key=str(form.get('source_key', '')),
                    title=str(form.get('title', '')),
                    source_url=(str(form.get('source_url')) if form.get('source_url') else None),
                )
            except Exception:
                raise AppError('DOCUMENT_METADATA_INVALID', '资料标识、标题或来源网址无效。', 400) from None
            key = request.headers.get('idempotency-key')
            if not key:
                raise AppError('IDEMPOTENCY_KEY_REQUIRED', '导入必须提供 Idempotency-Key。', 400)
            importer = getattr(request.app.state, 'knowledge_import', None)
            if importer is None:
                raise AppError('KNOWLEDGE_IMPORT_UNAVAILABLE', '知识库导入服务尚未启动。', 503)
            result = await importer.upload(upload, metadata, key)
            return JSONResponse({'data': result, 'error': None, 'request_id': request_id}, status_code=201)
        except Exception as exc:
            code = exc.code if isinstance(exc, AppError) else 'KNOWLEDGE_IMPORT_FAILED'
            message = exc.message if isinstance(exc, AppError) else '资料导入失败，请查询导入状态。'
            status = exc.status if isinstance(exc, AppError) else 503
            return JSONResponse({'data': None, 'error': {'code': code, 'message': message, 'request_id': request_id},
                                 'request_id': request_id}, status_code=status)

    async def list_documents(request):
        request_id = str(uuid4())
        try:
            importer = getattr(request.app.state, 'knowledge_import', None)
            if importer is None:
                raise AppError('KNOWLEDGE_IMPORT_UNAVAILABLE', '知识库导入服务尚未启动。', 503)
            result = await importer.list_documents()
            return JSONResponse({'data': result, 'error': None, 'request_id': request_id})
        except Exception as exc:
            code = exc.code if isinstance(exc, AppError) else 'KNOWLEDGE_IMPORT_FAILED'
            message = exc.message if isinstance(exc, AppError) else '资料状态暂时不可用。'
            status = exc.status if isinstance(exc, AppError) else 503
            return JSONResponse({'data': None, 'error': {'code': code, 'message': message, 'request_id': request_id},
                                 'request_id': request_id}, status_code=status)

    async def import_status(request):
        request_id = str(uuid4())
        key = request.path_params.get('idempotency_key', '')
        try:
            from uuid import UUID
            UUID(key)
            importer = getattr(request.app.state, 'knowledge_import', None)
            if importer is None:
                raise AppError('KNOWLEDGE_IMPORT_UNAVAILABLE', '知识库导入服务尚未启动。', 503)
            result = await importer.import_status(key)
            return JSONResponse({'data': result, 'error': None, 'request_id': request_id})
        except Exception as exc:
            if isinstance(exc, ValueError):
                exc = AppError('IDEMPOTENCY_KEY_INVALID', 'Idempotency-Key 必须是 UUID。', 400)
            code = exc.code if isinstance(exc, AppError) else 'KNOWLEDGE_IMPORT_FAILED'
            message = exc.message if isinstance(exc, AppError) else '导入状态暂时不可用。'
            status = exc.status if isinstance(exc, AppError) else 503
            return JSONResponse({'data': None, 'error': {'code': code, 'message': message, 'request_id': request_id},
                                 'request_id': request_id}, status_code=status)

    app.router.routes.extend([
        Route('/api/v1/internal/knowledge/documents/import', import_document, methods=['POST']),
        Route('/api/v1/internal/knowledge/documents', list_documents, methods=['GET']),
        Route('/api/v1/internal/knowledge/imports/{idempotency_key}', import_status, methods=['GET']),
    ])
    return app
