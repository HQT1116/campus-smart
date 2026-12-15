"""Bounded offline ingestion of public text and PDF evidence."""
import asyncio
import hashlib
import json
import logging
import re
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.core.errors import AppError
from app.adapters.pdf import MinerUAdapter

logger = logging.getLogger(__name__)
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_TEXT_CHARS = 2_000_000
MAX_CHUNKS = 5000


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


def chunk_text(text, markdown, target, maximum, overlap):
    """Retain original line numbers and never overlap across headings."""
    sections, headings, block, block_lines = [], [], [], []

    def flush():
        if block:
            sections.append((list(headings), list(block), list(block_lines)))
            block.clear()
            block_lines.clear()

    in_code = False
    for number, original in enumerate(text.splitlines(), 1):
        clean = "".join(c for c in original if c == "\t" or ord(c) >= 32).rstrip()
        if markdown and clean.lstrip().startswith(chr(96) * 3):
            in_code = not in_code
        heading = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", clean) if markdown and not in_code else None
        if heading:
            flush()
            headings[:] = headings[:len(heading[1]) - 1] + [heading[2]]
        elif not clean.strip():
            flush()
        else:
            block.append(clean)
            block_lines.append(number)
    flush()
    # Markdown tables can touch prose without a blank line. Extract them before packing.
    structured = []
    for heading, lines, numbers in sections:
        offset, plain_start = 0, 0
        while offset + 1 < len(lines):
            if markdown and "|" in lines[offset] and re.fullmatch(r"[\s|:\-]+", lines[offset + 1]):
                if offset > plain_start:
                    structured.append((heading, lines[plain_start:offset], numbers[plain_start:offset]))
                end = offset + 2
                while end < len(lines) and "|" in lines[end]:
                    end += 1
                structured.append((heading, lines[offset:end], numbers[offset:end]))
                offset, plain_start = end, end
            else:
                offset += 1
        if plain_start < len(lines):
            structured.append((heading, lines[plain_start:], numbers[plain_start:]))
    packed = []
    for heading, lines, numbers in structured:
        is_table = markdown and len(lines) >= 2 and "|" in lines[0] and re.fullmatch(r"[\s|:\-]+", lines[1])
        previous_table = packed and len(packed[-1][1]) >= 2 and "|" in packed[-1][1][0] and re.fullmatch(r"[\s|:\-]+", packed[-1][1][1])
        if packed and not is_table and not previous_table and packed[-1][0] == heading and len("\n".join(packed[-1][1] + [""] + lines)) <= target:
            packed[-1][1].append("")
            packed[-1][2].append(packed[-1][2][-1])
            packed[-1][1].extend(lines)
            packed[-1][2].extend(numbers)
        else:
            packed.append((heading, lines, numbers))
    chunks = []

    def append_chunk(content, heading, first_line, last_line):
        chunks.append({"id": str(uuid4()), "chunk_index": len(chunks), "content": content,
            "content_hash": sha256(content.encode()), "heading_path": heading,
            "line_start": first_line, "line_end": last_line, "page_start": None, "page_end": None})

    for heading, lines, numbers in packed:
        if markdown and len(lines) >= 2 and "|" in lines[0] and re.fullmatch(r"[\s|:\-]+", lines[1]):
            header, group = lines[:2], []
            for index, line in enumerate(lines[2:], 2):
                candidate = "\n".join(header + group + [line])
                if len(candidate) > maximum and group:
                    append_chunk("\n".join(header + group), heading, numbers[0], numbers[index - 1])
                    group = []
                    candidate = "\n".join(header + [line])
                if len(candidate) > maximum:
                    raise AppError("DOCUMENT_LIMIT_EXCEEDED", "表格单行超过切片上限，请调整资料。", 400)
                group.append(line)
            if group:
                append_chunk("\n".join(header + group), heading, numbers[0], numbers[-1])
            continue
        content, positions = "\n".join(lines), []
        for line, number in zip(lines, numbers):
            positions.extend([number] * (len(line) + 1))
        start = 0
        while start < len(content):
            end = min(start + maximum, len(content))
            if end < len(content):
                lower = start + min(target, maximum) // 2
                boundary = max(content.rfind(mark, lower, end) for mark in ("\n", "。", "；", ";", ". "))
                if boundary >= lower:
                    end = boundary + 1
            piece = content[start:end].strip()
            if piece:
                append_chunk(piece, heading, positions[start], positions[end - 1])
            if end == len(content):
                break
            start = max(start + 1, end - overlap)
    if not chunks:
        raise AppError("DOCUMENT_EMPTY", "文件没有有效正文。", 400)
    if len(chunks) > MAX_CHUNKS:
        raise AppError("DOCUMENT_LIMIT_EXCEEDED", "资料片段数量超过限制。", 400)
    for index, chunk in enumerate(chunks):
        chunk["previous_chunk_id"] = chunks[index - 1]["id"] if index else None
        chunk["next_chunk_id"] = chunks[index + 1]["id"] if index + 1 < len(chunks) else None
    return chunks


def chunk_pdf(document, target, maximum, overlap):
    """Keep PDF page locations separate from generated text line offsets."""
    chunks = []
    for block in document.blocks:
        if block.block_type == 'heading':
            continue
        pieces = chunk_text(block.text, block.block_type == 'table', target, maximum, overlap)
        for piece in pieces:
            piece.update(chunk_index=len(chunks), heading_path=block.heading_path,
                line_start=None, line_end=None, page_start=block.page_start, page_end=block.page_end)
            chunks.append(piece)
            if len(chunks) > MAX_CHUNKS:
                raise AppError('DOCUMENT_LIMIT_EXCEEDED', '资料片段数量超过限制。', 400)
    if not chunks:
        raise AppError('DOCUMENT_EMPTY', 'PDF 没有有效正文。', 400)
    for index, chunk in enumerate(chunks):
        chunk['previous_chunk_id'] = chunks[index - 1]['id'] if index else None
        chunk['next_chunk_id'] = chunks[index + 1]['id'] if index + 1 < len(chunks) else None
    return chunks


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
        config = {"parser": "text-v1", "cleaner": "lines-v1", "chunker": "sections-v1",
            "target_chars": self.settings.rag_chunk_target_chars, "max_chars": self.settings.rag_chunk_max_chars,
            "overlap_chars": self.settings.rag_chunk_overlap_chars, "embedding_profile": self.settings.embedding_profile,
            "title": meta.title, "source_url": meta.source_url, "extension": extension}
        if extension == '.pdf':
            config.update(self.pdf_parser.fingerprint, cleaner='pdf-blocks-v1', chunker='pdf-block-pages-v1')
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
