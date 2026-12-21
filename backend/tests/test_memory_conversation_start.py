"""Conversation chronology must not be inferred from semantic rank."""
import json
from time import monotonic
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.errors import AppError
from app.models.chat import Message
from app.models.memory import MemoryRecord, MemoryAccessAudit
from app.schemas.memory import MemorySearchArgs, MemorySourceArgs
from app.schemas.orchestration import PreparedMemory
from app.services.memory_compaction import MemoryCompactionService
from app.services.memory_management import MemoryManagementService
from app.services.memory_search import MemorySearchService, RecallController
from app.services.run_budget import RunBudgetState, current_budget
from test_memory_repository import memory_db, seed
from test_memory_compaction import Extraction, Embedding, Vector


@pytest.fixture
async def chronology(memory_db):
    cfg, db, chat, repo = memory_db
    context = await seed(chat, 10)
    # Deliberately misleading semantic rank: a later episode ranks first.
    class LaterFirst(Vector):
        async def query(self, *args):
            return list(reversed(await super().query(*args)))
    embedding, vector = Embedding(), LaterFirst()
    service = MemoryCompactionService(repo, Extraction(), embedding, vector, cfg)
    assert (await service.process_one(context)).status == 'committed'
    assert (await service.process_one(context)).status == 'committed'
    prepared = PreparedMemory(0, '', (), memory_policy='three_level_v1',
        working_archived_through_seq=10, user_memory_revision=await repo.revision('u'))
    search = MemorySearchService(repo, embedding, vector, cfg)
    token = current_budget.set(RunBudgetState(40, 16, monotonic()+120))
    try:
        yield cfg, db, chat, repo, context, prepared, search, embedding, vector
    finally:
        current_budget.reset(token)


async def test_start_mode_finds_first_batch_instead_of_semantic_winner(chronology):
    cfg, db, chat, repo, ctx, prepared, search, embedding, vector = chronology
    semantic = await search.search(ctx, 'general_agent', MemorySearchArgs(query='第一个问题'), prepared)
    later = await search.read_source(ctx, 'general_agent', MemorySourceArgs(memory_id=semantic.items[0].memory_id), prepared, [semantic])
    assert later.source.messages[0].seq == 6
    assert later.source.conversation_start is False
    before = len(embedding.texts)
    async def forbidden(*args): raise AssertionError('chronology must not use vector similarity')
    vector.query = forbidden
    start = await search.search(ctx, 'general_agent', MemorySearchArgs(query='会话第一个问题', mode='conversation_start'), prepared)
    source = await search.read_source(ctx, 'general_agent', MemorySourceArgs(memory_id=start.items[0].memory_id), prepared, [start])
    assert start.mode == 'conversation_start' and len(start.items) == 1
    assert [m.seq for m in source.source.messages] == [1, 2, 3, 4, 5]
    assert source.source.messages[0].content == '问题0' and source.source.conversation_start
    assert source.source.source_conversation_id == ctx.conversation_id
    assert len(embedding.texts) == before and current_budget.get().action_calls == 4
    assert len(await repo.working_messages('u', ctx.conversation_id, 100)) == 10


@pytest.mark.parametrize('damage', ['deleted', 'expired', 'snapshot', 'source_hash', 'source_message', 'phase'])
async def test_start_never_substitutes_a_later_valid_batch_when_first_is_unavailable(chronology, damage):
    from datetime import timedelta
    from app.models.chat import utcnow
    from app.models.memory import MemoryCompaction
    cfg, db, chat, repo, ctx, prepared, search, embedding, vector = chronology
    async with db.session() as s, s.begin():
        task = await s.scalar(select(MemoryCompaction).where(MemoryCompaction.conversation_id == ctx.conversation_id, MemoryCompaction.expected_cursor == 0))
        first = await s.scalar(select(MemoryRecord).where(MemoryRecord.compaction_id == task.id))
        if damage == 'deleted': first.status = 'deleted'
        elif damage == 'expired': first.expires_at = utcnow()-timedelta(days=1)
        elif damage == 'snapshot': first.revision = prepared.user_memory_revision+1
        elif damage == 'source_hash': first.source_hash = 'invalid'
        elif damage == 'source_message': (await s.get(Message, first.source_message_ids[0])).content = 'changed'
        elif damage == 'phase': task.phase = 'blocked'
    result = await search.search(ctx, 'general_agent', MemorySearchArgs(query='第一个问题', mode='conversation_start'), prepared)
    assert result.status == 'empty' and result.items == []


async def test_start_is_current_conversation_only_and_authorizes_no_other_consumer(chronology):
    cfg, db, chat, repo, ctx, prepared, search, embedding, vector = chronology
    other = await seed(chat, 1)
    args = MemorySearchArgs(query='第一条', mode='conversation_start')
    assert (await search.search(other, 'other', args, prepared)).items == []
    start = await search.search(ctx, 'general_agent', args, prepared)
    denied = await search.read_source(ctx, 'other', MemorySourceArgs(memory_id=start.items[0].memory_id), prepared, [start])
    assert denied.source is None and denied.degraded_code == 'MEMORY_SOURCE_NOT_RECALLED'
    before = current_budget.get().action_calls
    with pytest.raises(AppError) as caught:
        await search.search(ctx.model_copy(update={'user_id': 'foreign'}), 'other', args, prepared)
    assert caught.value.status == 404 and current_budget.get().action_calls == before


async def test_start_revalidation_revokes_originals_and_never_relabels_later_page(chronology):
    cfg, db, chat, repo, ctx, prepared, search, embedding, vector = chronology
    start = await search.search(ctx, 'general_agent', MemorySearchArgs(query='第一个问题', mode='conversation_start'), prepared)
    source = await search.read_source(ctx, 'general_agent', MemorySourceArgs(memory_id=start.items[0].memory_id, offset=2), prepared, [start])
    assert source.source.offset == 2 and source.source.messages[0].seq == 3
    refreshed = await search.revalidate(ctx, [start, source], prepared)
    assert refreshed[0].mode == 'conversation_start' and refreshed[1].source.conversation_start
    await MemoryManagementService(repo, embedding, vector, cfg).delete('u', start.items[0].memory_id, 1, str(uuid4()))
    refreshed = await search.revalidate(ctx, [start, source], prepared)
    assert not refreshed[0].items and refreshed[1].source is None


@pytest.mark.parametrize('failure', ['database', 'audit'])
async def test_start_dependency_failure_is_safe_and_does_not_grant_source_access(chronology, monkeypatch, failure):
    cfg, db, chat, repo, ctx, prepared, search, embedding, vector = chronology
    async def unavailable(*args, **kwargs): raise RuntimeError('private payload')
    monkeypatch.setattr(repo, 'conversation_start_hit' if failure == 'database' else 'audit', unavailable)
    result = await search.search(ctx, 'general_agent', MemorySearchArgs(query='第一个问题', mode='conversation_start'), prepared)
    assert result.status == 'unavailable' and not result.items
    assert not current_budget.get().memory_recalled.get('general_agent')
    assert 'private payload' not in result.model_dump_json()


async def test_structured_model_selects_start_then_source_and_preserves_chronology(chronology):
    import httpx
    from app.adapters.llm import OpenAIModel
    from app.adapters.memory_recall import MemoryRecallModel
    from test_llm import completion
    cfg, db, chat, repo, ctx, prepared, search, embedding, vector = chronology
    requests = []
    def handler(request):
        body = json.loads(request.content)
        payload = json.loads(body['messages'][1]['content']); requests.append(payload)
        if len(requests) == 1:
            assert payload['working_archived_through_seq'] == 10
            result = {'kind': 'search', 'arguments': {'query': '第一个问题', 'mode': 'conversation_start'}}
        elif len(requests) == 2:
            assert payload['observations'][0]['mode'] == 'conversation_start'
            result = {'kind': 'read_source', 'arguments': {'memory_id': payload['observations'][0]['items'][0]['memory_id']}}
        else:
            source = payload['observations'][-1]['source']
            assert source['conversation_start'] and source['messages'][0]['seq'] == 1
            result = {'kind': 'continue'}
        return httpx.Response(200, json=completion(json.dumps(result), 'stop'))
    transport = OpenAIModel(cfg, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    try:
        result = await RecallController(MemoryRecallModel(transport, cfg), search, cfg).recall(ctx, 'general_agent', prepared)
        assert result[-1].source.messages[0].content == '问题0'
        assert len(requests) == 3
        async with db.session() as s:
            audits = (await s.scalars(select(MemoryAccessAudit).where(MemoryAccessAudit.action_kind == 'search'))).all()
            assert len(audits) == 1 and audits[0].query_digest and audits[0].result_count == 1
    finally:
        await transport.close()


async def test_start_chat_prompt_includes_greeting_and_first_question_and_restores_safe_activity(tmp_path):
    import httpx
    from app.adapters.llm import ModelChunk
    from app.main import create_app
    from test_memory_repository import memory_settings
    from test_migrations import migrate
    from test_auto_chat import Model, events
    url = f'sqlite+aiosqlite:///{tmp_path / "start-api.db"}'
    migrate(url, 'upgrade', 'head')
    cfg = memory_settings(mysql_url=url)
    class Recall:
        async def decide(self, request):
            if not request.observations:
                return {'kind': 'search', 'arguments': {'query': '当前会话第一个问题', 'mode': 'conversation_start'}}
            if not any(getattr(r, 'operation', None) == 'read_source' for r in request.observations):
                return {'kind': 'read_source', 'arguments': {'memory_id': request.observations[0].items[0].memory_id}}
            return {'kind': 'continue'}
    class AnswerModel(Model):
        async def stream(self, messages):
            self.calls += 1
            background = next(m['content'] for m in messages if m['content'].startswith('主动检索的私人历史资料（'))
            observations = json.loads(background.split('）：', 1)[1])
            source = next(r['source'] for r in observations if r.get('operation') == 'read_source')
            assert source['conversation_start'] and source['offset'] == 0
            users = [m for m in source['messages'] if m['role'] == 'user']
            assert [(m['seq'], m['content']) for m in users] == [(1, '你好'), (3, '教我用Python实现归并排序'), (5, '快速排序怎么写')]
            yield ModelChunk(content='你最先说的是“'+users[0]['content']+'”；第一个实质问题是“'+users[1]['content']+'”。')
            yield ModelChunk(finish_reason='stop')
    model, embedding, vector = AnswerModel(), Embedding(), Vector()
    app = create_app(cfg, llm=model, memory_extraction=Extraction(), memory_embedding=embedding, memory_vector=vector, memory_recall=Recall())
    async with app.router.lifespan_context(app):
        cid = (await app.state.repo.create('demo-user', '首问回归'))['conversation_id']
        for question in ['你好', '教我用Python实现归并排序', '快速排序怎么写']+[f'后来的问题{i}' for i in range(7)]:
            ids = await app.state.repo.accept('demo-user', cid, str(uuid4()), question)
            await app.state.repo.start('demo-user', cid, ids['run_id'])
            await app.state.repo.finish('demo-user', cid, ids['run_id'], '简短回答', 'completed')
        from app.schemas.agent import AgentContext
        ctx = AgentContext(user_id='demo-user', message='首问回归', deadline=monotonic()+120,
            **{k: ids[k] for k in ('conversation_id', 'run_id', 'user_message_id', 'assistant_message_id')})
        assert (await app.state.memory_compaction.process_one(ctx)).status == 'committed'
        assert (await app.state.memory_compaction.process_one(ctx)).status == 'committed'
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            records = events(await client.post('/api/v1/chat/stream', json={
                'conversation_id': cid, 'client_request_id': str(uuid4()), 'message': '还记得我问你的第一个问题吗'}))
            assert records[-1]['type'] == 'done', records
            answer = ''.join(r['content'] for r in records if r['type'] == 'message_delta')
            assert '最先说的是“你好”' in answer and '第一个实质问题是“教我用Python实现归并排序”' in answer
            activities = [r['memory_activity'] for r in records if r['type'] == 'memory_status']
            assert any(a['operation'] == 'read_source' and a['status'] == 'succeeded' for a in activities)
            assert '归并排序' not in json.dumps(activities, ensure_ascii=False)
            before = model.calls, len(embedding.texts)
            snapshot = (await client.get('/api/v1/chat/runs/'+records[0]['run_id'])).json()['data']
            assert any(a['operation'] == 'read_source' for a in snapshot['assistant_message']['memory_activity'])
            assert (model.calls, len(embedding.texts)) == before
