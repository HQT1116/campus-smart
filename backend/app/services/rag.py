"""Fixed, bounded retrieval over published versions; SQL remains the source of truth."""
import asyncio
import hashlib
import json
import logging
import math
import re
from time import monotonic
from urllib.parse import urlsplit

from app.adapters.tokens import Utf8TokenCounter
from app.core.errors import AppError
from app.schemas.knowledge import KnowledgeSource, RetrievalResult

log = logging.getLogger(__name__)


def safe_source_url(value):
    if not value:
        return None
    try:
        parsed = urlsplit(value)
        return value if parsed.scheme in ('https', 'http') and parsed.hostname and not parsed.username and not parsed.password else None
    except ValueError:
        return None


def verified_source(row):
    if hashlib.sha256(row['content'].encode()).hexdigest() != row['content_hash']:
        raise AppError('KNOWLEDGE_INDEX_INCONSISTENT', '资料原文核验失败。', 503)
    return {**row, 'source_url': safe_source_url(row.get('source_url'))}


class RagService:
    def __init__(self, repository, embedding, vector, settings, counter=None):
        self.repository, self.embedding, self.vector, self.settings = repository, embedding, vector, settings
        self.counter = counter if counter is not None else Utf8TokenCounter()

    async def retrieve(self, query, context_budget=None):
        started = monotonic()
        status = 'failed'
        try:
            async with asyncio.timeout(self.settings.rag_timeout_seconds):
                result = await self._retrieve(query, context_budget)
                status = result['status']
                return result
        except TimeoutError:
            raise AppError('RAG_TIMEOUT', '资料检索超时，请稍后重试。', 503) from None
        finally:
            log.info('knowledge_retrieval status=%s elapsed_ms=%d', status, (monotonic() - started) * 1000)

    async def _retrieve(self, query, context_budget):
        for attempt in range(2):
            snapshot = await self.repository.snapshot()
            if snapshot['profile'] != self.settings.embedding_profile:
                raise AppError('EMBEDDING_PROFILE_MISMATCH', '向量配置与资料索引不一致，请离线重建。', 503)
            if self.settings.rag_max_cosine_distance is None:
                raise AppError('RAG_NOT_CONFIGURED', '资料检索距离门槛尚未配置。', 503)
            hits = []
            if snapshot['version_ids']:
                vector = (await self.embedding.embed([query]))[0]
                hits = await self.vector.query(vector, snapshot['version_ids'], self.settings.rag_dense_top_n)
            rows = await self.repository.chunks([hit['id'] for hit in hits])
            rows_by_id = {row['id']: row for row in rows}
            # A concurrent publish/disable can make a hit disappear. Recheck revision before classifying corruption.
            current = await self.repository.snapshot()
            if current['revision'] != snapshot['revision'] or current['version_ids'] != snapshot['version_ids']:
                if attempt == 0:
                    continue
                raise AppError('KNOWLEDGE_CHANGED', '资料在检索期间发生变化，请重新提问。', 409)
            if snapshot['version_ids'] and not hits:
                raise AppError('KNOWLEDGE_INDEX_INCONSISTENT','已发布资料缺少可用索引，请重新构建。',503)
            items, seen_ids, seen_hashes = [], set(), set()
            for hit in sorted(hits, key=lambda value: value['distance']):
                row = rows_by_id.get(hit['id'])
                if (row is None or hit['version_id'] not in snapshot['version_ids'] or
                    row['version_id'] != hit['version_id'] or row['content_hash'] != hit['content_hash'] or
                    hashlib.sha256(row['content'].encode()).hexdigest() != row['content_hash'] or
                    not math.isfinite(hit['distance'])):
                    raise AppError('KNOWLEDGE_INDEX_INCONSISTENT', '资料索引与原文不一致，请重新构建索引。', 503)
                if hit['distance'] > self.settings.rag_max_cosine_distance:
                    continue
                if row['id'] in seen_ids or row['content_hash'] in seen_hashes:
                    continue
                seen_ids.add(row['id'])
                seen_hashes.add(row['content_hash'])
                items.append({**row, 'source_url': safe_source_url(row.get('source_url')), 'distance': hit['distance']})
            # Preview fields are internal diagnostics. Chat passes all verified candidates to
            # the final assembler, which alone chooses top_k with the actual prompt costs.
            budget = min(self.settings.rag_context_max_tokens, context_budget) if context_budget is not None else self.settings.rag_context_max_tokens
            sources, blocks, selected = [], [], []
            for item in items:
                label = f'S{len(sources) + 1}'
                block = f'[{label}] ' + json.dumps({'title': item['title'], 'heading_path': item.get('heading_path', []),
                    'content': item['content']}, ensure_ascii=False)
                trial = '\n\n'.join(blocks + [block])
                if self.counter.count_text(trial) > budget:
                    continue
                source = KnowledgeSource(source_id=label, document_id=item['document_id'], version_id=item['version_id'],
                    version=item['version'], chunk_id=item['id'], title=item['title'], heading_path=item.get('heading_path') or [],
                    line_start=item.get('line_start'), line_end=item.get('line_end'), page_start=item.get('page_start'),
                    page_end=item.get('page_end'), content_hash=item['content_hash'], excerpt=item['content'][:240],
                    source_url=item['source_url'])
                blocks.append(block)
                sources.append(source)
                selected.append(item)
                if len(sources) >= self.settings.rag_top_k:
                    break
            result = RetrievalResult(status='matched' if sources else 'no_evidence',
                knowledge_base_revision=snapshot['revision'], sources=sources).model_dump()
            return {**result, 'revision': snapshot['revision'], 'items': items, 'context': '\n\n'.join(blocks),
                    'knowledge_base_id': self.settings.rag_knowledge_base_id}

    def validate_citations(self, text, sources):
        cited = list(dict.fromkeys(re.findall(r'\[(S[0-9]+)\]', text)))
        allowed = {source['source_id'] for source in sources}
        if not cited or any(id not in allowed for id in cited):
            raise AppError('RAG_CITATION_INVALID', '回答缺少有效的资料引用。', 503)
        return cited

    async def source(self, chunk_id):
        row = await self.repository.chunk(chunk_id)
        return verified_source(row)
