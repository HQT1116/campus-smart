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
from app.services.retrieval import reciprocal_rank_fusion
from app.schemas.knowledge import QueryRewrite
from pydantic import ValidationError

log = logging.getLogger(__name__)


async def timed(timings, name, operation):
    started = monotonic()
    error_type = code = None
    try:
        return await operation
    except BaseException as error:
        error_type = type(error).__name__
        code = error.code if isinstance(error, AppError) else None
        raise
    finally:
        elapsed = round((monotonic() - started) * 1000)
        timings[name] = timings.get(name, 0) + elapsed
        log.info('retrieval_step step=%s elapsed_ms=%d status=%s error_type=%s error_code=%s',
                 name, elapsed, 'failed' if error_type else 'success', error_type, code)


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
    def __init__(self, repository, embedding, vector, settings, counter=None, *, lexical=None, reranker=None, rewriter=None):
        self.repository, self.embedding, self.vector, self.settings = repository, embedding, vector, settings
        self.counter = counter if counter is not None else Utf8TokenCounter()
        self.lexical, self.reranker, self.rewriter = lexical, reranker, rewriter

    async def retrieve(self, query, context_budget=None, *, history=None, document_id=None):
        started = monotonic()
        status = 'failed'
        timings, result = {}, {}
        try:
            async with asyncio.timeout(self.settings.rag_timeout_seconds):
                original, rewritten, degraded = query, query, []
                if not isinstance(query, str) or not query.strip() or len(query) > 16000:
                    raise AppError('RETRIEVAL_QUERY_INVALID', '检索问题不能为空或过长。', 400)
                if self.settings.rag_rewrite_enabled and history:
                    try:
                        if self.rewriter is None:
                            raise AppError('REWRITE_UNAVAILABLE', '问题改写未配置。', 503)
                        async with asyncio.timeout(self.settings.rag_rewrite_timeout_seconds):
                            rewrite = QueryRewrite.model_validate(await timed(timings, 'rewrite', self.rewriter.rewrite(query, history)))
                        rewritten = rewrite.rewritten_query
                        if rewrite.needs_clarification:
                            snapshot = await self.repository.snapshot()
                            status = 'no_evidence'
                            result = dict(status=status, revision=snapshot['revision'], knowledge_base_revision=snapshot['revision'],
                                sources=[], items=[], context='', degraded_steps=[], needs_clarification=True,
                                original_query=original, retrieval_query=rewritten, timings_ms=timings)
                            return result
                    except (AppError, TimeoutError, ValidationError):
                        degraded.append('rewrite_unavailable')
                        rewritten = original
                result = await self._retrieve(rewritten, context_budget, timings, document_id=document_id)
                result.update(original_query=original, retrieval_query=rewritten, needs_clarification=False,
                              timings_ms=timings)
                result['degraded_steps'] = degraded + result['degraded_steps']
                status = result['status']
                return result
        except TimeoutError:
            raise AppError('RAG_TIMEOUT', '资料检索超时，请稍后重试。', 503) from None
        finally:
            timings['total'] = round((monotonic() - started) * 1000)
            log.info('knowledge_retrieval status=%s elapsed_ms=%d revision=%s candidate_count=%d source_count=%d degraded_steps=%s',
                     status, timings['total'], result.get('revision'), len(result.get('items', [])),
                     len(result.get('sources', [])), result.get('degraded_steps', []))

    async def _retrieve(self, query, context_budget, timings, *, document_id=None):
        for attempt in range(2):
            snapshot = await self.repository.snapshot()
            if document_id is not None:
                version = await self.repository.published_version(document_id)
                snapshot = {**snapshot, 'version_ids':[v for v in snapshot['version_ids'] if v == version]}
            if snapshot['profile'] != self.settings.embedding_profile:
                raise AppError('EMBEDDING_PROFILE_MISMATCH', '向量配置与资料索引不一致，请离线重建。', 503)
            if self.settings.rag_max_cosine_distance is None:
                raise AppError('RAG_NOT_CONFIGURED', '资料检索距离门槛尚未配置。', 503)
            async def dense():
                if not snapshot['version_ids']:
                    return []
                vector = (await self.embedding.embed([query]))[0]
                hits = await self.vector.query(vector, snapshot['version_ids'], self.settings.rag_dense_top_n)
                return hits

            async def keyword():
                if self.lexical is None:
                    raise AppError('BM25_UNAVAILABLE', '关键词检索未配置。', 503)
                async with asyncio.timeout(self.settings.rag_bm25_timeout_seconds):
                    return await self.lexical.query(query, snapshot, self.settings.rag_bm25_top_n)

            degraded, errors = [], []
            if self.settings.rag_bm25_enabled:
                branches = await asyncio.gather(timed(timings, 'dense', dense()), timed(timings, 'bm25', keyword()), return_exceptions=True)
            else:
                branches = [await timed(timings, 'dense', dense()), []]
            for i, branch in enumerate(branches):
                if isinstance(branch, BaseException):
                    if isinstance(branch, asyncio.CancelledError):
                        raise branch
                    if isinstance(branch, AppError) and (branch.status < 500 or branch.code in ('KNOWLEDGE_INDEX_INCONSISTENT', 'EMBEDDING_PROFILE_MISMATCH')):
                        raise branch
                    if not isinstance(branch, (AppError, TimeoutError)):
                        raise branch
                    errors.append(branch if isinstance(branch, AppError) else AppError('BM25_TIMEOUT', '关键词检索超时。', 503))
                    degraded.append('dense_unavailable' if i == 0 else 'bm25_unavailable')
                    branches[i] = []
            hits, keyword_hits = branches
            for branch_no, branch in enumerate(branches):
                if not isinstance(branch, list) or len(branch) > 100:
                    raise AppError('KNOWLEDGE_INDEX_INCONSISTENT', '检索候选结构无效。', 503)
                fields = ('distance',) if branch_no == 0 else ('bm25_score', 'coverage')
                for hit in branch:
                    if (not isinstance(hit, dict) or any(not isinstance(hit.get(k), str) for k in ('id', 'version_id', 'content_hash'))
                        or any(type(hit.get(field)) not in (int, float) or not math.isfinite(hit[field]) for field in fields)):
                        raise AppError('KNOWLEDGE_INDEX_INCONSISTENT', '检索候选格式无效。', 503)
            rows = await self.repository.chunks(list(dict.fromkeys(hit['id'] for branch in branches for hit in branch)))
            rows_by_id = {row['id']: row for row in rows}
            # A concurrent publish/disable can make a hit disappear. Recheck revision before classifying corruption.
            current = await self.repository.snapshot()
            if current['revision'] != snapshot['revision'] or (document_id is None and current['version_ids'] != snapshot['version_ids']):
                if attempt == 0:
                    continue
                raise AppError('KNOWLEDGE_CHANGED', '资料在检索期间发生变化，请重新提问。', 409)
            if snapshot['version_ids'] and not hits and 'dense_unavailable' not in degraded:
                raise AppError('KNOWLEDGE_INDEX_INCONSISTENT', '已发布资料缺少可用索引，请重新构建。', 503)
            eligible, scores, ranked = set(), {}, [[], []]
            for branch_no, branch in enumerate([sorted(hits, key=lambda h: h['distance']), sorted(keyword_hits, key=lambda h: -h['bm25_score'])]):
                for hit in branch:
                    row = rows_by_id.get(hit['id'])
                    if (row is None or hit['version_id'] not in snapshot['version_ids'] or
                        row['version_id'] != hit['version_id'] or row['content_hash'] != hit['content_hash'] or
                        hashlib.sha256(row['content'].encode()).hexdigest() != row['content_hash']):
                        raise AppError('KNOWLEDGE_INDEX_INCONSISTENT', '资料索引与原文不一致，请重新构建索引。', 503)
                    field = 'distance' if branch_no == 0 else 'bm25_score'
                    if isinstance(hit[field], bool) or not math.isfinite(hit[field]):
                        raise AppError('KNOWLEDGE_INDEX_INCONSISTENT', '资料索引分数无效。', 503)
                    values = {field: hit[field]}
                    if branch_no:
                        coverage = hit.get('coverage', 0)
                        if not math.isfinite(coverage) or not 0 <= coverage <= 1:
                            raise AppError('KNOWLEDGE_INDEX_INCONSISTENT', '关键词覆盖率无效。', 503)
                        values['bm25_coverage'] = coverage
                        passes = hit[field] >= self.settings.rag_bm25_min_score and coverage >= self.settings.rag_bm25_min_coverage
                    else:
                        passes = 0 <= hit[field] <= self.settings.rag_max_cosine_distance
                    scores.setdefault(row['id'], {}).update(values)
                    ranked[branch_no].append(row['id'])
                    if passes:
                        eligible.add(row['id'])
            order = reciprocal_rank_fusion(ranked) if self.settings.rag_bm25_enabled else [dict(id=identity) for identity in ranked[0]]
            items, seen_hashes = [], set()
            for hit in order:
                row = rows_by_id[hit['id']]
                if row['id'] not in eligible or row['content_hash'] in seen_hashes:
                    continue
                seen_hashes.add(row['content_hash'])
                items.append({**verified_source(row), **scores[row['id']], **{k:v for k,v in hit.items() if k != 'id'}})
            if errors and not items:
                raise errors[0]
            if self.settings.rag_rerank_enabled and items:
                candidates = items[:self.settings.rag_rerank_top_n]
                try:
                    if self.reranker is None:
                        raise AppError('RERANK_UNAVAILABLE', '重排未配置。', 503)
                    async with asyncio.timeout(self.settings.rerank_timeout_seconds):
                        values = await timed(timings, 'rerank', self.reranker.rank(query, candidates))
                    if len(values) != len(candidates) or any(isinstance(s, bool) or not isinstance(s, (int, float)) or not math.isfinite(s) for s in values):
                        raise AppError('RERANK_RESPONSE_INVALID', '重排结果无效。', 503)
                    items = sorted([dict(row, rerank_score=score) for row, score in zip(candidates, values)],
                                   key=lambda row: -row['rerank_score'])
                except (AppError, TimeoutError):
                    timings.setdefault('rerank', 0)
                    degraded.append('rerank_unavailable')
                    items = candidates
            if self.settings.rag_neighbors_enabled and items:
                items = await timed(timings, 'neighbors', self._neighbors(items[:min(5, self.settings.rag_top_k)], snapshot))
            if self.settings.rag_neighbors_enabled or self.settings.rag_rerank_enabled:
                latest = await self.repository.snapshot()
                if latest['revision'] != snapshot['revision'] or (document_id is None and latest['version_ids'] != snapshot['version_ids']):
                    if attempt == 0:
                        continue
                    raise AppError('KNOWLEDGE_CHANGED', '资料在检索期间发生变化，请重新提问。', 409)
            # Preview fields are internal diagnostics. Chat passes all verified candidates to
            # the final assembler, which alone chooses top_k with the actual prompt costs.
            budget = min(self.settings.rag_context_max_tokens, context_budget) if context_budget is not None else self.settings.rag_context_max_tokens
            sources, blocks, selected = [], [], []
            for item in items:
                if item.get('neighbor_of') and item['neighbor_of'] not in {c['id'] for c in selected}:
                    continue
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
                if len(sources) >= (self.settings.rag_neighbor_max_chunks if self.settings.rag_neighbors_enabled else self.settings.rag_top_k):
                    break
            result = RetrievalResult(status='matched' if sources else 'no_evidence',
                knowledge_base_revision=snapshot['revision'], sources=sources, degraded_steps=degraded).model_dump()
            return {**result, 'revision': snapshot['revision'], 'items': items, 'context': '\n\n'.join(blocks),
                    'knowledge_base_id': self.settings.rag_knowledge_base_id}

    async def _neighbors(self, seeds, snapshot):
        ids = list(dict.fromkeys(identity for seed in seeds for identity in
                   (seed.get('previous_chunk_id'), seed.get('next_chunk_id')) if identity))
        rows = {row['id']: row for row in await self.repository.chunks(ids)}
        result, seen, hashes = list(seeds), {s['id'] for s in seeds}, {s['content_hash'] for s in seeds}
        for seed in seeds:
            for identity in (seed.get('previous_chunk_id'), seed.get('next_chunk_id')):
                row = rows.get(identity)
                if row is None or identity in seen:
                    continue
                if (row['version_id'] != seed['version_id'] or row['version_id'] not in snapshot['version_ids']
                    or row['document_id'] != seed['document_id'] or row.get('heading_path') != seed.get('heading_path')
                    or abs(row.get('chunk_index', -10) - seed.get('chunk_index', -20)) != 1):
                    continue
                row = verified_source(row)
                if row['content_hash'] in hashes:
                    continue
                result.append(dict(row, neighbor_of=seed['id']))
                seen.add(identity)
                hashes.add(row['content_hash'])
                if len(result) >= self.settings.rag_neighbor_max_chunks:
                    return result[:self.settings.rag_neighbor_max_chunks]
        return result[:self.settings.rag_neighbor_max_chunks]

    def validate_citations(self, text, sources):
        cited = list(dict.fromkeys(re.findall(r'\[(S[0-9]+)\]', text)))
        allowed = {source['source_id'] for source in sources}
        if not cited or any(id not in allowed for id in cited):
            raise AppError('RAG_CITATION_INVALID', '回答缺少有效的资料引用。', 503)
        return cited

    async def source(self, chunk_id):
        row = await self.repository.chunk(chunk_id)
        return verified_source(row)

    async def read(self, arguments):
        from app.schemas.knowledge_reading import KnowledgeReadArgs, KnowledgeReadResult
        from app.schemas.mcp import KnowledgeItem
        try:
            args = KnowledgeReadArgs.model_validate(arguments)
        except ValidationError:
            raise AppError('TOOL_ARGUMENTS_INVALID', '文档阅读参数无效。', 400) from None
        async with asyncio.timeout(self.settings.rag_timeout_seconds):
            snapshot = await self.repository.snapshot()
            anchor = verified_source(await self.repository.chunk(args.anchor_chunk_id))
            if anchor['version_id'] not in snapshot['version_ids']:
                raise AppError('KNOWLEDGE_NOT_FOUND', '文档版本已更新或停用，请重新检索。', 404)
            options = {}
            if args.mode == 'section': options['heading_path'] = anchor.get('heading_path', [])
            if args.mode == 'neighbors': options['around'] = anchor['chunk_index']
            rows, total = await self.repository.document_chunks(anchor['version_id'],
                offset=0 if args.mode == 'outline' else args.offset,
                limit=10000 if args.mode == 'outline' else args.limit, **options)
            items, outline, used = [], [], 0
            if args.mode == 'outline':
                seen = set()
                for row in rows:
                    key = tuple(row.get('heading_path', []))
                    if key in seen: continue
                    seen.add(key)
                    outline.append(dict(heading_path=list(key), anchor_chunk_id=row['id'], chunk_index=row['chunk_index']))
                total = len(outline)
                outline = outline[args.offset:args.offset + min(args.limit, 200)]
                next_offset = args.offset + len(outline)
                truncated = next_offset < total
            else:
                truncated = False
                for row in rows:
                    row = verified_source(row)
                    cost = self.counter.count_text(json.dumps(row, ensure_ascii=False))
                    if used + cost > min(args.context_budget, 24000):
                        truncated = True
                        break
                    items.append({k:v for k,v in row.items() if k in KnowledgeItem.model_fields})
                    used += cost
                next_offset = args.offset + len(items)
            latest = await self.repository.snapshot()
            if latest['revision'] != snapshot['revision'] or anchor['version_id'] not in latest['version_ids']:
                raise AppError('KNOWLEDGE_CHANGED', '阅读期间文档已更新，请重新检索。', 409)
            return KnowledgeReadResult(document_id=anchor['document_id'], version_id=anchor['version_id'],
                knowledge_base_revision=snapshot['revision'], items=items, outline=outline, total=total,
                next_offset=min(next_offset, total), has_more=next_offset < total, truncated=truncated).model_dump()
