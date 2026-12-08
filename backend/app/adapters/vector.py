"""Replaceable local index. Chroma remains optional until first index operation."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import logging
import math
from numbers import Real

from app.core.errors import AppError

log = logging.getLogger(__name__)


class ChromaVectorStore:
    def __init__(self, settings, client=None):
        self.settings = settings
        self.client = client
        self.collection = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='knowledge-index')
        self.slots = asyncio.Semaphore(4)
        self.closed = False

    def _get_collection(self, create=False):
        if self.collection is None:
            if self.client is None:
                import chromadb
                self.client = chromadb.PersistentClient(path=str(self.settings.chroma_persist_dir))
            kb_hash = hashlib.sha256(self.settings.rag_knowledge_base_id.encode()).hexdigest()[:12]
            name=f'kb-{kb_hash}-{self.settings.embedding_profile[:32]}'
            if create:
                self.collection = self.client.get_or_create_collection(name=name, embedding_function=None,
                    configuration={'hnsw': {'space': 'cosine'}},
                    metadata={'knowledge_base_id': self.settings.rag_knowledge_base_id,
                              'embedding_profile': self.settings.embedding_profile})
            else:
                self.collection = self.client.get_collection(name=name, embedding_function=None)
            metadata = self.collection.metadata
            config = self.collection.configuration
            if (not metadata or metadata.get('embedding_profile') != self.settings.embedding_profile
                or metadata.get('knowledge_base_id') != self.settings.rag_knowledge_base_id
                or config.get('hnsw',{}).get('space') != 'cosine'):
                self.collection = None
                raise AppError('EMBEDDING_PROFILE_MISMATCH','资料索引配置不兼容，请重新构建。',503)
        return self.collection

    async def _call(self, fn):
        if self.closed:
            raise AppError('VECTOR_STORE_UNAVAILABLE', '资料索引已关闭。', 503)
        await self.slots.acquire()
        loop = asyncio.get_running_loop()
        future = loop.run_in_executor(self.executor, fn)
        future.add_done_callback(lambda _: self.slots.release())
        try:
            return await asyncio.shield(future)
        except AppError:
            raise
        except Exception as exc:
            # Surface the underlying dependency failure for local diagnosis without leaking content or secrets.
            cause = exc.__cause__ or exc.__context__
            log.warning('vector_store_call_failed error_type=%s error_message=%s cause_type=%s cause_message=%s',
                        type(exc).__name__, str(exc)[:300],
                        type(cause).__name__ if cause is not None else None,
                        str(cause)[:300] if cause is not None else None)
            raise AppError('VECTOR_STORE_UNAVAILABLE', '资料索引暂时不可用。', 503) from None

    def _valid_vector(self, vector):
        return (len(vector) == self.settings.embedding_dimensions and
                all(isinstance(v, Real) and not isinstance(v, bool) and math.isfinite(v) for v in vector) and any(v != 0 for v in vector))

    async def upsert(self, chunks, vectors):
        if len(chunks) != len(vectors) or any(not self._valid_vector(v) for v in vectors):
            raise AppError('KNOWLEDGE_INDEX_INCONSISTENT', '待写入的资料向量无效。', 503)
        if not chunks:
            return
        metadatas = [{'knowledge_base_id': self.settings.rag_knowledge_base_id,
            'embedding_profile': self.settings.embedding_profile, 'document_id': c['document_id'],
            'version_id': c['version_id'], 'chunk_id': c['id'], 'content_hash': c['content_hash'],
            'chunk_index': c.get('chunk_index', i)} for i, c in enumerate(chunks)]
        await self._call(lambda: self._get_collection(create=True).upsert(ids=[c['id'] for c in chunks],
            embeddings=vectors, metadatas=metadatas))

    def _where(self, version_condition):
        return {'$and': [{'knowledge_base_id': self.settings.rag_knowledge_base_id},
                         {'version_id': version_condition},
                         {'embedding_profile': self.settings.embedding_profile}]}

    async def query(self, vector, version_ids, top_n):
        if not version_ids:
            return []
        if not self._valid_vector(vector) or not 1 <= top_n <= 100:
            raise AppError('KNOWLEDGE_INDEX_INCONSISTENT', '资料检索参数无效。', 503)
        raw = await self._call(lambda: self._get_collection().query(query_embeddings=[vector],
            n_results=top_n, where=self._where({'$in': list(version_ids)}), include=['metadatas', 'distances']))
        try:
            ids, distances, metas = raw['ids'][0], raw['distances'][0], raw['metadatas'][0]
            if not len(ids) == len(distances) == len(metas):
                raise ValueError()
            result = []
            for id, distance, metadata in zip(ids, distances, metas):
                if (not math.isfinite(distance) or metadata['version_id'] not in version_ids or
                    metadata['embedding_profile'] != self.settings.embedding_profile or
                    metadata['knowledge_base_id'] != self.settings.rag_knowledge_base_id):
                    raise ValueError()
                result.append({'id': id, 'distance': distance, 'content_hash': metadata['content_hash'],
                               'version_id': metadata['version_id']})
            return result
        except (KeyError, TypeError, ValueError, IndexError):
            raise AppError('KNOWLEDGE_INDEX_INCONSISTENT', '资料索引返回了无效结果。', 503) from None

    async def verify(self, ids):
        if not ids:
            return True
        raw = await self._call(lambda: self._get_collection().get(ids=list(ids), include=['embeddings']))
        try:
            if set(raw['ids']) != set(ids) or len(raw['embeddings']) != len(ids):
                raise ValueError()
            if any(not self._valid_vector(list(vector)) for vector in raw['embeddings']):
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise AppError('KNOWLEDGE_INDEX_INCONSISTENT', '资料索引核验失败。', 503) from None
        return True

    async def delete_version(self, version_id):
        def delete():
            from chromadb.errors import NotFoundError
            try:
                self._get_collection().delete(where=self._where(version_id))
            except NotFoundError:
                # A failed import can leave no collection at all. Cleanup is still complete.
                self.collection = None
        await self._call(delete)

    async def close(self):
        self.closed = True
        self.executor.shutdown(wait=False, cancel_futures=True)
