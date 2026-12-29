"""HTTP adapter for Knowledge Server management imports.

The management API is deliberately separate from MCP JSON-RPC. It is used by
the authenticated platform API and never exposed as an Agent tool.
"""
from pathlib import Path
from uuid import UUID
import httpx

from app.core.errors import AppError
from app.schemas.knowledge_upload import KnowledgeDocumentStatus, KnowledgeDocumentList, KnowledgeImportStatus, UploadMetadata


class RemoteKnowledgeImporter:
    def __init__(self, settings):
        self.settings = settings

    def _endpoint(self, suffix):
        from urllib.parse import urlsplit, urlunsplit
        parsed = urlsplit(self.settings.mcp_knowledge_url)
        return urlunsplit((parsed.scheme, parsed.netloc, suffix, '', ''))

    async def published_catalog(self):
        return await self._request('GET', self._endpoint('/api/v1/internal/knowledge/catalog'),
            headers=self._headers(), timeout_seconds=.25)

    def _headers(self, idempotency_key=None):
        headers = {
            'Authorization': 'Bearer ' + self.settings.mcp_knowledge_service_token.get_secret_value(),
            'Accept-Encoding': 'identity',
        }
        if idempotency_key:
            headers['Idempotency-Key'] = idempotency_key
        return headers

    async def _request(self, method, endpoint, *, timeout_seconds=None, **kwargs):
        timeout = httpx.Timeout(timeout_seconds or self.settings.mcp_knowledge_timeout_seconds,
            connect=self.settings.mcp_connect_timeout_seconds)
        async with httpx.AsyncClient(timeout=timeout, trust_env=False, follow_redirects=False) as client:
            try:
                response = await client.request(method, endpoint, **kwargs)
            except (httpx.TimeoutException, httpx.TransportError):
                raise AppError('KNOWLEDGE_SERVER_UNAVAILABLE', '知识库服务暂时不可用，请稍后查询导入状态。', 503) from None
        try:
            body = response.json()
        except ValueError:
            raise AppError('KNOWLEDGE_SERVER_INVALID_RESPONSE', '知识库服务返回格式无效。', 503) from None
        if not response.is_success:
            error = body.get('error') if isinstance(body, dict) else None
            code = error.get('code') if isinstance(error, dict) else None
            message = error.get('message') if isinstance(error, dict) else '知识库导入失败。'
            raise AppError(code or 'KNOWLEDGE_SERVER_ERROR', message, response.status_code)
        if isinstance(body, dict) and body.get('error'):
            error = body['error']
            raise AppError(error.get('code', 'KNOWLEDGE_SERVER_ERROR'), error.get('message', '知识库导入失败。'), 503)
        return body.get('data') if isinstance(body, dict) else body

    async def upload(self, upload, metadata: UploadMetadata, idempotency_key: str):
        try:
            UUID(str(idempotency_key))
        except (ValueError, TypeError):
            raise AppError('IDEMPOTENCY_KEY_INVALID', 'Idempotency-Key 必须是 UUID。', 400) from None
        filename = (upload.filename or '').strip()
        if Path(filename).suffix.lower() not in {'.md', '.txt', '.pdf'}:
            raise AppError('DOCUMENT_TYPE_UNSUPPORTED', '仅支持 Markdown、纯文本与 PDF 文件。', 400)
        content = await upload.read(self.settings.mcp_knowledge_import_max_bytes + 1)
        await upload.close()
        if not content:
            raise AppError('DOCUMENT_EMPTY', '上传文件为空。', 400)
        if len(content) > self.settings.mcp_knowledge_import_max_bytes:
            raise AppError('DOCUMENT_LIMIT_EXCEEDED', '上传文件超过大小限制。', 413)
        try:
            data = await self._request('POST', self._endpoint('/api/v1/internal/knowledge/documents/import'),
                timeout_seconds=self.settings.mcp_knowledge_import_timeout_seconds,
                headers=self._headers(idempotency_key),
                files={'file': (filename, content, 'application/octet-stream')},
                data={'source_key': metadata.source_key, 'title': metadata.title,
                      **({'source_url': metadata.source_url} if metadata.source_url else {})})
        except AppError as exc:
            # A timed out response may have committed the write. Query the same
            # idempotency key before exposing a failure to the browser.
            if exc.code in {'KNOWLEDGE_SERVER_UNAVAILABLE', 'KNOWLEDGE_SERVER_INVALID_RESPONSE'}:
                try:
                    return await self.import_status(idempotency_key)
                except AppError:
                    pass
            raise
        return KnowledgeDocumentStatus.model_validate(data).model_dump()

    async def list_documents(self):
        data = await self._request('GET', self._endpoint('/api/v1/internal/knowledge/documents'),
            headers=self._headers())
        return KnowledgeDocumentList.model_validate(data).model_dump()

    async def import_status(self, idempotency_key):
        data = await self._request('GET', self._endpoint('/api/v1/internal/knowledge/imports/' + idempotency_key),
            headers=self._headers())
        return KnowledgeImportStatus.model_validate(data).model_dump()
