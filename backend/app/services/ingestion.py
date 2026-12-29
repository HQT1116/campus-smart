"""Bounded offline ingestion of public text and PDF evidence."""
import asyncio
import hashlib
import json
import logging
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.core.errors import AppError
from app.adapters.pdf import MinerUAdapter
from app.services.document_chunking import CHUNKER_VERSION, chunk_pdf, chunk_text

logger = logging.getLogger(__name__)
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_TEXT_CHARS = 2_000_000


class ImportMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    source_key: str = Field(min_length=1, max_length=191, pattern=r"^[A-Za-z0-9][A-Za-z0-9/_.-]*$")
    title: str = Field(min_length=1, max_length=200)
    source_url: str | None = Field(default=None, max_length=2000)

    @field_validator("source_url")
    @classmethod
    def public_url(cls, value):
        if value is None:
            return value
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("source_url must be an HTTP(S) URL without credentials")
        parsed.port
        return value


def sha256(value):
    return hashlib.sha256(value).hexdigest()


def read_document(path, root):
    try:
        resolved, allowed = Path(path).resolve(strict=True), Path(root).resolve(strict=True)
        if not resolved.is_relative_to(allowed) or not resolved.is_file():
            raise AppError("DOCUMENT_PATH_INVALID", "文件必须位于配置的导入根目录内。", 400)
        if resolved.suffix.lower() not in (".md", ".txt", ".pdf"):
            raise AppError("DOCUMENT_TYPE_UNSUPPORTED", "仅支持 Markdown、纯文本与 PDF。", 400)
        with resolved.open("rb") as handle:
            raw = handle.read(MAX_FILE_BYTES + 1)
    except (OSError, RuntimeError, ValueError) as exc:
        raise AppError("DOCUMENT_PATH_INVALID", "文件不存在、不可读取或路径无效。", 400) from exc
    if len(raw) > MAX_FILE_BYTES:
        raise AppError("DOCUMENT_LIMIT_EXCEEDED", "文件超过导入大小限制。", 400)
    if resolved.suffix.lower() == '.pdf':
        if not raw.startswith(b'%PDF-'):
            raise AppError('PDF_INVALID', 'PDF 文件特征无效。', 400)
        return raw, None, '.pdf'
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise AppError("DOCUMENT_ENCODING_INVALID", "文件必须使用 UTF-8 编码。", 400) from exc
    if len(text) > MAX_TEXT_CHARS:
        raise AppError("DOCUMENT_LIMIT_EXCEEDED", "正文超过导入长度限制。", 400)
    return raw, text, resolved.suffix.lower()


class IngestionService:
    def __init__(self, repository, embedding, vector, settings, pdf_parser=None):
        self.repo, self.embedding, self.vector, self.settings = repository, embedding, vector, settings
        self.pdf_parser = pdf_parser if pdf_parser is not None else MinerUAdapter(settings)

    async def ingest(self, path, source_key, title, source_url=None):
        try:
            meta = ImportMetadata(source_key=source_key, title=title, source_url=source_url)
        except ValidationError as exc:
            raise AppError("DOCUMENT_METADATA_INVALID", "资料标识、标题或来源网址无效。", 400) from exc
        raw, text, extension = read_document(path, self.settings.rag_import_root)
        config = {"parser": "text-v2", "cleaner": "lines-v2", "chunker": CHUNKER_VERSION,
            "target_chars": self.settings.rag_chunk_target_chars, "max_chars": self.settings.rag_chunk_max_chars,
            "overlap_chars": self.settings.rag_chunk_overlap_chars, "embedding_profile": self.settings.embedding_profile,
            "title": meta.title, "source_url": meta.source_url, "extension": extension}
        if extension == '.pdf':
            config.update(self.pdf_parser.fingerprint, cleaner='pdf-blocks-v2', chunker=CHUNKER_VERSION)
        pipeline = sha256(json.dumps(config, sort_keys=True, ensure_ascii=False).encode())
        await self.repo.recover_expired()
        result = await self.repo.begin_import(meta.source_key, meta.title, meta.source_url, sha256(raw), pipeline, config)
        if result["status"] in ("unchanged", "processing"):
            return result
        version_id = result["version_id"]
        try:
            async with asyncio.timeout(self.settings.rag_import_timeout_seconds):
                data_dir = Path(self.settings.rag_data_dir) / "versions" / version_id
                data_dir.mkdir(parents=True, exist_ok=False)
                (data_dir / ("source" + extension)).write_bytes(raw)
                if extension == '.pdf':
                    document = await self.pdf_parser.parse(data_dir / 'source.pdf', data_dir / 'mineru')
                    (data_dir / 'parsed.json').write_text(document.model_dump_json(indent=2), encoding='utf-8')
                    text = '\n\n'.join(block.text for block in document.blocks)
                    chunks = chunk_pdf(document, self.settings.rag_chunk_target_chars,
                        self.settings.rag_chunk_max_chars, self.settings.rag_chunk_overlap_chars)
                else:
                    chunks = chunk_text(text, extension == ".md", self.settings.rag_chunk_target_chars,
                        self.settings.rag_chunk_max_chars, self.settings.rag_chunk_overlap_chars)
                (data_dir / "parsed.txt").write_text(text, encoding="utf-8")
                await self.repo.store_chunks(version_id, chunks)
                records = await self.repo.version_chunks(version_id)
                batch_size = self.settings.embedding_batch_size
                for offset in range(0, len(records), batch_size):
                    batch = records[offset:offset + batch_size]
                    texts = ["\n".join([c["title"], " / ".join(c["heading_path"]), c["content"]]) for c in batch]
                    try:
                        vectors = await self.embedding.embed(texts)
                    except AppError as error:
                        if error.code not in ("EMBEDDING_TIMEOUT","EMBEDDING_RATE_LIMITED","EMBEDDING_UNAVAILABLE"):
                            raise
                        logger.info("knowledge_embedding_retry version_id=%s attempt=2",version_id)
                        await asyncio.sleep(0.2)
                        vectors = await self.embedding.embed(texts)
                    await self.vector.upsert(batch, vectors)
                if await self.vector.verify([c["id"] for c in records]) is False:
                    raise AppError("KNOWLEDGE_INDEX_INCONSISTENT", "资料索引核验失败。", 503)
                return await self.repo.publish(version_id)
        except BaseException as exc:
            if isinstance(exc, TimeoutError):
                error = AppError("DOCUMENT_PARSE_TIMEOUT", "资料导入超时。", 503)
            elif isinstance(exc, AppError):
                error = exc
            elif isinstance(exc, asyncio.CancelledError):
                error = AppError("IMPORT_CANCELLED", "资料导入已取消。", 409)
            else:
                error = AppError("DOCUMENT_IMPORT_FAILED", "资料导入失败，请查询版本状态。", 503)
            try:
                # A commit can succeed before its response fails. Never delete a published index.
                states = await self.repo.status(meta.source_key)
                persisted = next((s for s in states if s["version_id"] == version_id), None)
                if persisted and persisted["status"] in ("ready", "retired"):
                    return persisted
                await self.repo.fail(version_id, error.code)
                try:
                    await self.vector.delete_version(version_id)
                except Exception:
                    logger.warning("knowledge_import_cleanup_failed version_id=%s", version_id)
            except Exception:
                logger.warning("knowledge_import_state_unknown version_id=%s", version_id)
            logger.warning("knowledge_import_failed version_id=%s error_code=%s", version_id, error.code)
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise error from exc
