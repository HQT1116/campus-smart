"""Bounded multipart upload boundary for the existing RAG ingestion pipeline."""
import asyncio
import hashlib
import json
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import UploadFile

from app.core.errors import AppError
from app.schemas.knowledge_upload import KnowledgeDocumentStatus, UploadMetadata

SUPPORTED_EXTENSIONS = {".md", ".txt", ".pdf"}


class KnowledgeUploadService:
    def __init__(self, ingestion, repository, settings):
        self.ingestion = ingestion
        self.repository = repository
        self.settings = settings

    async def upload(self, upload: UploadFile, metadata: UploadMetadata, idempotency_key: str | None = None) -> dict:
        if idempotency_key is not None:
            try:
                UUID(str(idempotency_key))
            except (ValueError, TypeError):
                raise AppError("IDEMPOTENCY_KEY_INVALID", "Idempotency-Key 必须是 UUID。", 400) from None
        filename = (upload.filename or "").strip()
        extension = Path(filename).suffix.lower()
        if extension not in SUPPORTED_EXTENSIONS:
            raise AppError("DOCUMENT_TYPE_UNSUPPORTED", "仅支持 Markdown、纯文本与 PDF 文件。", 400)

        self.settings.rag_import_root.mkdir(parents=True, exist_ok=True)
        temporary = self.settings.rag_import_root / f"upload-{uuid4().hex}{extension}"
        total = 0
        try:
            handle = await asyncio.to_thread(temporary.open, "wb")
            while True:
                block = await upload.read(1024 * 1024)
                if not block:
                    break
                total += len(block)
                if total > self.settings.rag_upload_max_bytes:
                    raise AppError("DOCUMENT_LIMIT_EXCEEDED", "上传文件超过大小限制。", 413)
                await asyncio.to_thread(handle.write, block)
            await asyncio.to_thread(handle.close)
            if total == 0:
                raise AppError("DOCUMENT_EMPTY", "上传文件为空。", 400)
            source_hash = hashlib.sha256(await asyncio.to_thread(temporary.read_bytes)).hexdigest()
            fingerprint = hashlib.sha256(json.dumps({
                "source_key": metadata.source_key, "title": metadata.title,
                "source_url": metadata.source_url, "source_hash": source_hash,
            }, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            import_id = None
            if idempotency_key and self.repository is not None and hasattr(self.repository, "claim_import"):
                claimed, created = await self.repository.claim_import(
                    str(idempotency_key), fingerprint, metadata.source_key, metadata.title, metadata.source_url)
                if not created:
                    return {k: claimed[k] for k in KnowledgeDocumentStatus.model_fields if k in claimed}
                import_id = claimed["import_id"]
                await self.repository.update_import(import_id, status="processing")
            try:
                result = await self.ingestion.ingest(
                    temporary, metadata.source_key, metadata.title, metadata.source_url
                )
            except Exception as exc:
                if import_id:
                    await self.repository.update_import(
                        import_id, status="failed",
                        error_code=(exc.code if isinstance(exc, AppError) else "DOCUMENT_IMPORT_FAILED"),
                    )
                raise
            if import_id:
                await self.repository.update_import(import_id, status=result.get("status", "ready"), result=result,
                    error_code=result.get("error_code"))
            return KnowledgeDocumentStatus(
                document_id=result["document_id"],
                version_id=result.get("version_id"),
                version=result.get("version"),
                source_key=metadata.source_key,
                title=metadata.title,
                source_url=metadata.source_url,
                status=result["status"],
                chunk_count=result.get("chunk_count", 0),
                error_code=result.get("error_code"),
                enabled=True,
                active=result["status"] in ("ready", "unchanged"),
            ).model_dump()
        finally:
            if 'handle' in locals() and not handle.closed:
                await asyncio.to_thread(handle.close)
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            await upload.close()

    async def list_documents(self):
        if self.repository is None or not hasattr(self.repository, "list_documents"):
            return {"knowledge_base_revision": 0, "items": []}
        return await self.repository.list_documents()

    async def import_status(self, idempotency_key):
        if self.repository is None or not hasattr(self.repository, "get_import"):
            raise AppError("KNOWLEDGE_IMPORT_NOT_FOUND", "导入记录不存在。", 404)
        result = await self.repository.get_import(idempotency_key)
        if result is None:
            raise AppError("KNOWLEDGE_IMPORT_NOT_FOUND", "导入记录不存在。", 404)
        return result
