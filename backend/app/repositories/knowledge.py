"""Short transactions serialize imports and publish only completely built versions."""
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.adapters.database import db_now
from app.core.errors import AppError
from app.models.knowledge import KnowledgeBase, KnowledgeDocument, KnowledgeVersion, KnowledgeChunk

IMPORTING = ("staging", "indexing")
PUBLISHED = ("ready", "retired")


def version_view(v, status=None):
    return {"document_id": v.document_id, "version_id": v.id, "version": v.version,
            "status": status or v.status, "chunk_count": v.chunk_count, "error_code": v.error_code}


def chunk_view(c, v, d):
    return {"id": c.id, "chunk_id": c.id, "document_id": d.id, "version_id": v.id,
            "version": v.version, "version_status": v.status, "knowledge_base_id": d.knowledge_base_id,
            "embedding_profile": v.embedding_profile, "content": c.content, "content_hash": c.content_hash,
            "title": v.title, "source_url": v.source_url, "heading_path": c.heading_path,
            "chunk_index": c.chunk_index, "line_start": c.line_start, "line_end": c.line_end,
            "page_start": c.page_start, "page_end": c.page_end,
            "previous_chunk_id": c.previous_chunk_id, "next_chunk_id": c.next_chunk_id}


class KnowledgeRepository:
    def __init__(self, database, settings):
        self.db, self.settings = database, settings
        self.base_id = settings.rag_knowledge_base_id

    async def _base(self, s, create=False):
        base = await s.scalar(select(KnowledgeBase).where(KnowledgeBase.id == self.base_id).with_for_update())
        if base is None and create:
            base = KnowledgeBase(id=self.base_id, embedding_profile=self.settings.embedding_profile)
            s.add(base)
            await s.flush()
        return base

    async def recover_expired(self):
        async with self.db.session() as s, s.begin():
            await self._base(s)
            now = await db_now(s)
            rows = (await s.scalars(select(KnowledgeVersion).join(KnowledgeDocument)
                .where(KnowledgeDocument.knowledge_base_id == self.base_id,
                       KnowledgeVersion.status.in_(IMPORTING), KnowledgeVersion.import_lease_expires_at <= now)
                .with_for_update())).all()
            for row in rows:
                row.status, row.error_code = "failed", "IMPORT_LEASE_EXPIRED"
            await s.flush()
            # Include previously failed versions: cleanup may have failed or the process
            # may have exited after committing the failed state. Deletion is idempotent.
            return list((await s.scalars(select(KnowledgeVersion.id).join(KnowledgeDocument)
                .where(KnowledgeDocument.knowledge_base_id == self.base_id,
                       KnowledgeVersion.status == "failed"))).all())

    async def begin_import(self, source_key, title, source_url, source_hash, pipeline, config):
        try:
            async with self.db.session() as s, s.begin():
                base = await self._base(s, create=True)
                if base.embedding_profile != self.settings.embedding_profile:
                    raise AppError("EMBEDDING_PROFILE_MISMATCH", "向量配置与知识库不一致，请离线重建。", 503)
                now = await db_now(s)
                doc = await s.scalar(select(KnowledgeDocument).where(
                    KnowledgeDocument.knowledge_base_id == self.base_id, KnowledgeDocument.source_key == source_key))
                if doc is None:
                    doc = KnowledgeDocument(id=str(uuid4()), knowledge_base_id=self.base_id,
                                            source_key=source_key, title=title, source_url=source_url)
                    s.add(doc)
                    await s.flush()
                rows = list((await s.scalars(select(KnowledgeVersion).where(
                    KnowledgeVersion.document_id == doc.id).order_by(KnowledgeVersion.version.desc()))).all())
                for row in rows:
                    if row.status in IMPORTING:
                        if row.import_lease_expires_at > now:
                            return version_view(row, "processing")
                        row.status, row.error_code = "failed", "IMPORT_LEASE_EXPIRED"
                active = next((r for r in rows if r.id == doc.active_version_id and r.status == "ready"), None)
                if active and doc.enabled and active.source_hash == source_hash and active.pipeline_fingerprint == pipeline:
                    return version_view(active, "unchanged")
                v = KnowledgeVersion(id=str(uuid4()), document_id=doc.id,
                    version=(rows[0].version + 1 if rows else 1), source_hash=source_hash,
                    pipeline_fingerprint=pipeline, embedding_profile=self.settings.embedding_profile,
                    title=title, source_url=source_url, config_snapshot=config,
                    import_lease_expires_at=now + timedelta(seconds=self.settings.rag_import_lease_seconds))
                s.add(v)
                await s.flush()
                return version_view(v)
        except IntegrityError as exc:
            # A competing first import can race creation of the base row. Never repeat the write.
            raise AppError("KNOWLEDGE_IMPORT_BUSY", "知识库正在执行其他导入，请查询状态后重试。", 409) from exc

    async def _live_version(self, s, version_id):
        await self._base(s)
        row = await s.get(KnowledgeVersion, version_id)
        now = await db_now(s)
        if row is None or row.status not in IMPORTING or row.import_lease_expires_at <= now:
            raise AppError("IMPORT_LEASE_EXPIRED", "导入已结束或租约过期，禁止继续发布。", 409)
        doc = await s.get(KnowledgeDocument, row.document_id)
        if doc.knowledge_base_id != self.base_id:
            raise AppError("KNOWLEDGE_NOT_FOUND", "资料不存在。", 404)
        return row, doc, now

    async def store_chunks(self, version_id, chunks):
        async with self.db.session() as s, s.begin():
            row, doc, now = await self._live_version(s, version_id)
            if row.status != "staging":
                raise AppError("KNOWLEDGE_IMPORT_BUSY", "导入版本已进入索引阶段。", 409)
            for chunk in chunks:
                s.add(KnowledgeChunk(version_id=version_id, **chunk))
            row.status, row.chunk_count = "indexing", len(chunks)

    async def version_chunks(self, version_id):
        async with self.db.session() as s:
            rows = (await s.execute(select(KnowledgeChunk, KnowledgeVersion, KnowledgeDocument)
                .join(KnowledgeVersion, KnowledgeChunk.version_id == KnowledgeVersion.id)
                .join(KnowledgeDocument, KnowledgeVersion.document_id == KnowledgeDocument.id)
                .where(KnowledgeVersion.id == version_id, KnowledgeDocument.knowledge_base_id == self.base_id)
                .order_by(KnowledgeChunk.chunk_index))).all()
            return [chunk_view(*row) for row in rows]

    async def publish(self, version_id):
        async with self.db.session() as s, s.begin():
            row, doc, now = await self._live_version(s, version_id)
            if row.status != "indexing" or not row.chunk_count:
                raise AppError("KNOWLEDGE_INDEX_INCONSISTENT", "资料索引尚未完成。", 503)
            active_count = await s.scalar(select(func.count()).select_from(KnowledgeDocument).where(
                KnowledgeDocument.knowledge_base_id == self.base_id, KnowledgeDocument.enabled.is_(True),
                KnowledgeDocument.active_version_id.is_not(None)))
            if (not doc.enabled or not doc.active_version_id) and active_count >= 100:
                raise AppError("KNOWLEDGE_DOCUMENT_LIMIT","公共知识库最多启用 100 份资料，请先停用旧资料。",409)
            base = await s.get(KnowledgeBase, self.base_id)
            if doc.active_version_id:
                old = await s.get(KnowledgeVersion, doc.active_version_id)
                old.status = "retired"
            row.status, row.published_at = "ready", now
            doc.active_version_id, doc.enabled, doc.updated_at = row.id, True, now
            doc.title, doc.source_url = row.title, row.source_url
            base.revision += 1
            return version_view(row)

    async def fail(self, version_id, code):
        async with self.db.session() as s, s.begin():
            await self._base(s)
            row = await s.get(KnowledgeVersion, version_id)
            if row and row.status in IMPORTING:
                row.status, row.error_code = "failed", code

    async def status(self, source_key):
        async with self.db.session() as s:
            rows = (await s.scalars(select(KnowledgeVersion).join(KnowledgeDocument).where(
                KnowledgeDocument.knowledge_base_id == self.base_id, KnowledgeDocument.source_key == source_key)
                .order_by(KnowledgeVersion.version.desc()))).all()
            return [version_view(v) for v in rows]

    async def disable(self, source_key):
        async with self.db.session() as s, s.begin():
            base = await self._base(s)
            doc = await s.scalar(select(KnowledgeDocument).where(
                KnowledgeDocument.knowledge_base_id == self.base_id, KnowledgeDocument.source_key == source_key))
            if doc is None:
                raise AppError("KNOWLEDGE_NOT_FOUND", "资料不存在。", 404)
            if doc.enabled:
                doc.enabled = False
                base.revision += 1
            return {"document_id": doc.id, "enabled": False}

    async def snapshot(self):
        async with self.db.session() as s, s.begin():
            base = await self._base(s)
            if base is None:
                return {"revision": 0, "version_ids": [], "profile": self.settings.embedding_profile,
                        "knowledge_base_id": self.base_id}
            versions = list((await s.scalars(select(KnowledgeVersion.id).join(KnowledgeDocument,
                KnowledgeDocument.active_version_id == KnowledgeVersion.id).where(
                KnowledgeDocument.knowledge_base_id == self.base_id, KnowledgeDocument.enabled.is_(True),
                KnowledgeVersion.status == "ready").order_by(KnowledgeDocument.id))).all())
            return {"revision": base.revision, "version_ids": versions, "profile": base.embedding_profile,
                    "knowledge_base_id": self.base_id}

    async def chunks(self, ids):
        if not ids:
            return []
        async with self.db.session() as s:
            rows = (await s.execute(select(KnowledgeChunk, KnowledgeVersion, KnowledgeDocument)
                .join(KnowledgeVersion, KnowledgeChunk.version_id == KnowledgeVersion.id)
                .join(KnowledgeDocument, KnowledgeVersion.document_id == KnowledgeDocument.id)
                .where(KnowledgeChunk.id.in_(ids), KnowledgeDocument.knowledge_base_id == self.base_id,
                       KnowledgeDocument.enabled.is_(True), KnowledgeVersion.status.in_(PUBLISHED)))).all()
            return [chunk_view(*row) for row in rows]

    async def active_chunks(self, version_ids, limit):
        if not version_ids:
            return []
        async with self.db.session() as s:
            rows = (await s.execute(select(KnowledgeChunk, KnowledgeVersion, KnowledgeDocument)
                .join(KnowledgeVersion, KnowledgeChunk.version_id == KnowledgeVersion.id)
                .join(KnowledgeDocument, KnowledgeVersion.document_id == KnowledgeDocument.id)
                .where(KnowledgeVersion.id.in_(version_ids), KnowledgeVersion.status == 'ready',
                       KnowledgeDocument.knowledge_base_id == self.base_id,
                       KnowledgeDocument.enabled.is_(True),
                       KnowledgeDocument.active_version_id == KnowledgeVersion.id)
                .order_by(KnowledgeVersion.id, KnowledgeChunk.chunk_index).limit(limit + 1))).all()
            if len(rows) > limit:
                raise AppError('BM25_CORPUS_LIMIT', '关键词索引超过本机容量限制。', 503)
            return [chunk_view(*row) for row in rows]

    async def chunk(self, chunk_id):
        rows = await self.chunks([chunk_id])
        if not rows:
            raise AppError("KNOWLEDGE_NOT_FOUND", "资料不存在或已停用。", 404)
        return rows[0]
