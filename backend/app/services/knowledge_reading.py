"""Bounded search/read loop shared by every public-knowledge consumer."""
import asyncio
import json
import logging
import re
from dataclasses import replace
from time import monotonic

from app.core.errors import AppError
from app.schemas.knowledge import KnowledgeSource
from app.schemas.knowledge_reading import KnowledgeReadingDecision, KnowledgeReadResult
from app.services.rag import verified_source
from app.services.run_budget import current_budget
from app.services.tool_recovery import retry_read

log = logging.getLogger(__name__)


class KnowledgeReadingService:
    def __init__(self, backend, model, settings):
        self.backend, self.model, self.settings = backend, model, settings
        if getattr(backend, 'gateway', None) is not None:
            self.gateway = backend.gateway

    def __getattr__(self, name):
        return getattr(self.backend, name)

    async def retrieve(self, query, context_budget=None, *, history=None, gateway_context=None, document_id=None):
        options = {}
        if history is not None: options['history'] = history
        if gateway_context is not None: options['gateway_context'] = gateway_context
        if document_id is not None: options['document_id'] = document_id
        if context_budget is not None: options['context_budget'] = context_budget
        initial = await self.backend.retrieve(query, **options)
        if not initial.get('items') or not hasattr(self.backend, 'read'):
            return initial
        budget = current_budget.get()
        deadline = min(monotonic() + self.settings.knowledge_read_timeout_seconds,
                       gateway_context.deadline if gateway_context else budget.deadline if budget else float('inf'))
        # Save time for the answer and persistence.
        if deadline - monotonic() <= 1:
            return {**initial, 'reading_scope':'仅检索片段，剩余时间不足以扩展阅读。'}
        seen = {item['id']: verified_source(item) for item in initial['items']}
        anchors = set(seen)
        target = initial['items'][0]['document_id']
        full = bool(re.search(r'全文|整篇|整个文档|整份|所有方案|全部方案|完整内容', query))
        page, observations, operations = None, [], set()
        scope = '当前检索及扩展阅读片段，未覆盖全文。'
        completed_document = False
        continuous_offset = 0
        for step in range(self.settings.knowledge_read_max_steps):
            if deadline - monotonic() <= 1: break
            try:
                decision = None
                if self.model is not None and hasattr(self.model, 'decide_knowledge_reading'):
                    try:
                        payload = dict(question=query[:1000], history=[dict(role=r.get('role'),content=r.get('content','')[:500]) for r in (history or [])[-4:]],
                            documents=[dict(chunk_id=r['id'], document_id=r['document_id'],
                                title=r['title'], heading_path=r.get('heading_path', []), content=r['content'][:600])
                                for r in list(seen.values())[:10]], observations=observations[-3:],
                            remaining_steps=self.settings.knowledge_read_max_steps-step)
                        async with asyncio.timeout(min(2., max(.01, deadline-monotonic()-1))):
                            decision = KnowledgeReadingDecision.model_validate(await self.model.decide_knowledge_reading(payload))
                    except Exception:
                        pass
                if decision is None:
                    if page and page['has_more'] and not page['truncated']:
                        decision = KnowledgeReadingDecision(action='document' if full else 'section',
                            anchor_chunk_id=initial['items'][0]['id'], offset=page['next_offset'])
                    elif step == 0:
                        decision = KnowledgeReadingDecision(action='document' if full else 'section',
                            anchor_chunk_id=initial['items'][0]['id'])
                    else: break
                if decision.action == 'finish': break
                key = json.dumps([target, initial['items'][0]['version_id'], decision.model_dump()], sort_keys=True)
                if key in operations: break
                operations.add(key)
                if decision.action == 'search':
                    remote = dict(options)
                    remote['document_id'] = target
                    if gateway_context: remote['gateway_context'] = replace(gateway_context, action_reserved=False)
                    async def operation():
                        return await self.backend.retrieve(decision.query, **remote)
                    response = await self._execute(operation, key, deadline, budget, gateway_context)
                    if response.get('revision') != initial.get('revision'):
                        raise AppError('KNOWLEDGE_CHANGED', '补查期间资料已更新。', 409)
                    rows = response.get('items', [])
                    page = None
                    observations.append(dict(action='search', returned=len(rows)))
                else:
                    if decision.anchor_chunk_id not in anchors:
                        raise AppError('KNOWLEDGE_READ_INVALID', '补查锚点未在本轮观察中出现。', 400)
                    args = dict(anchor_chunk_id=decision.anchor_chunk_id, mode=decision.action,
                        offset=decision.offset, limit=5, context_budget=self.settings.knowledge_read_context_tokens)
                    async def operation():
                        return await self.backend.read(args, **({'gateway_context':replace(gateway_context, action_reserved=False)} if gateway_context else {}))
                    response = await self._execute(operation, key, deadline, budget, gateway_context)
                    page = KnowledgeReadResult.model_validate(response).model_dump()
                    if page['knowledge_base_revision'] != initial.get('revision'):
                        raise AppError('KNOWLEDGE_CHANGED', '阅读期间资料已更新。', 409)
                    if page['document_id'] != target or page['version_id'] != initial['items'][0]['version_id']:
                        raise AppError('KNOWLEDGE_READ_INVALID', '阅读结果文档或版本不一致。', 503)
                    rows = page['items']
                    anchors.update(entry['anchor_chunk_id'] for entry in page['outline'])
                    observations.append(dict(action=decision.action, anchor_chunk_id=decision.anchor_chunk_id,
                        offset=decision.offset, next_offset=page['next_offset'], total=page['total'],
                        has_more=page['has_more'], truncated=page['truncated'], outline=page['outline']))
                    if decision.action == 'document' and decision.offset == continuous_offset and not page['truncated']:
                        continuous_offset = page['next_offset']
                        completed_document = not page['has_more'] and continuous_offset == page['total']
                for item in rows:
                    item = verified_source(item)
                    if item['document_id'] != target or item['version_id'] != initial['items'][0]['version_id']:
                        raise AppError('KNOWLEDGE_READ_INVALID', '补查文档或版本不一致。', 503)
                    if item['id'] in seen and seen[item['id']]['content_hash'] != item['content_hash']:
                        raise AppError('KNOWLEDGE_READ_INVALID', '同一原文块的内容核验不一致。', 503)
                    seen[item['id']] = item
                    anchors.add(item['id'])
                if len(seen) > 10:
                    scope = '阅读证据超过本轮容量，仅返回部分原文；未完成全文覆盖。'
                    completed_document = False
                    break
                if full and completed_document: break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                completed_document = False
                if isinstance(exc, AppError) and (exc.status in (401,403) or exc.code in (
                        'KNOWLEDGE_CHANGED', 'KNOWLEDGE_NOT_FOUND', 'TOOL_TASK_INVALID',
                        'TOOL_AUDIT_UNAVAILABLE','RUN_EXPIRED')):
                    raise
                log.info('knowledge_read_optional_failed action=%s error_type=%s',
                    decision.action if decision else 'decision',type(exc).__name__)
                scope = '扩展阅读未完成，回答仅依据已成功读取的片段。'
                break
        def position(item):
            return (item['document_id'], item.get('chunk_index') if item.get('chunk_index') is not None else item.get('page_start') or item.get('line_start') or 0, item['id'])
        # Keep the original matches even when a long section exceeds capacity.
        selected = list(dict.fromkeys([r['id'] for r in initial['items']] + list(seen)))[:10]
        items = sorted([dict(seen[key]) for key in selected], key=position)
        for item in items: item.pop('neighbor_of', None)
        def source_rows(rows):
            return [KnowledgeSource(source_id=f'S{index+1}', chunk_id=item['id'],
                **{k:item.get(k) for k in ('document_id','version_id','version','title','heading_path',
                    'line_start','line_end','page_start','page_end','content_hash','source_url') if k in item},
                excerpt=item['content'][:240]).model_dump() for index,item in enumerate(rows)]
        sources = source_rows(items)
        seed_ids = {r['id'] for r in initial['items']}
        # ReAct observations have a 12 KiB envelope; leave room for IDs and state.
        while items and len(json.dumps(dict(items=items,sources=sources),ensure_ascii=False).encode()) > 9000:
            victim = next((i for i in reversed(range(len(items))) if items[i]['id'] not in seed_ids), len(items)-1)
            items.pop(victim)
            sources = source_rows(items)
            completed_document = False
            scope = '阅读证据因运行容量裁剪；未完成全文覆盖，仅依据实际保留原文回答。'
        if completed_document: scope = '已连续读取目标文档全部原文块；最终回答仍须以实际保留的证据为准。'
        return {**initial, 'items':items, 'sources':sources, 'status':'matched' if sources else 'no_evidence',
                'reading_scope':scope}

    async def _execute(self, operation, key, deadline, budget, gateway_context):
        async with asyncio.timeout(max(.01, deadline-monotonic()-1)):
            if gateway_context: return await operation()
            if budget:
                await budget.reserve_action()
                await budget.reserve_read(key)
            result, _ = await retry_read(operation, deadline=deadline-1, max_attempts=2,
                backoff_seconds=self.settings.tool_retry_backoff_seconds,
                before_retry=(lambda:budget.reserve_read(key)) if budget else None)
            if budget: await budget.finish_read(key, True)
            return result
