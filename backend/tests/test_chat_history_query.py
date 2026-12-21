"""Literal and chronological history queries must enumerate originals, not ANN hits."""
from datetime import datetime, timedelta
from time import monotonic
from uuid import uuid4
import json

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.models.chat import Message, ChatRun, Conversation
from app.models.memory import MemoryAccessAudit
from app.schemas.orchestration import PreparedMemory
from app.services.memory_search import MemorySearchService, RecallController
from app.services.run_budget import RunBudgetState, current_budget
from test_memory_repository import memory_db, seed


@pytest.fixture
async def history_case(memory_db):
    cfg, db, chat, repo = memory_db
    ctx = await seed(chat, 5)
    other = await seed(chat, 2)
    foreign = await seed(chat, 2, user='foreign')
    texts = ['Python归并排序怎么写', 'Python快速排序如何实现', '预约羽毛球场', '查询12月账单', '折扣100%_有效']
    base = datetime(2026, 12, 1)
    async with db.session() as s, s.begin():
        rows = (await s.scalars(select(Message).where(Message.conversation_id == ctx.conversation_id).order_by(Message.seq))).all()
        for row in rows:
            row.created_at = base+timedelta(days=(row.seq-1)//2, seconds=0 if row.role=='user' else 1)
            if row.role == 'user': row.content = texts[(row.seq-1)//2]
        (await s.get(Conversation, ctx.conversation_id)).working_archived_through_seq = 5
    prepared = PreparedMemory(0, '', (), memory_policy='three_level_v1', working_archived_through_seq=5)
    ids=await chat.accept('u',ctx.conversation_id,str(uuid4()),'本轮问题')
    ctx=ctx.model_copy(update={k:ids[k] for k in ('run_id','user_message_id','assistant_message_id')})
    # Never call paid/vector adapters for original history queries.
    search = MemorySearchService(repo, None, None, cfg)
    token = current_budget.set(RunBudgetState(40, 16, monotonic()+120))
    try:
        yield cfg, db, chat, repo, ctx, other, prepared, search, texts
    finally:
        current_budget.reset(token)


def args(**kwargs):
    from app.schemas.memory import ChatHistoryArgs
    return ChatHistoryArgs(**kwargs)


@pytest.mark.parametrize('options,want', [
    ({'keywords':['PYTHON','排序']}, [1,3]),
    ({'keywords':['Python','账单'], 'keyword_match':'any'}, [1,3,7]),
    ({'keywords':['100%_']}, [9]),
    ({'start_time':'2026-12-02T08:00:00+08:00','end_time':'2026-12-04T08:00:00+08:00'}, [3,5]),
    ({'role':'assistant','limit':3}, [2,4,6]),
    ({'order':'desc','limit':2}, [9,7]),
])
async def test_history_matches_literal_keywords_times_roles_and_order(history_case, options, want):
    cfg, db, chat, repo, ctx, other, prepared, search, texts = history_case
    result = await search.query_history(ctx, 'general_agent', args(**options), prepared)
    assert result.status == 'matched'
    assert [m.seq for m in result.messages] == want
    assert all(m.conversation_id == ctx.conversation_id for m in result.messages)
    assert result.total_matches == (5 if options.get('role')=='assistant' or options.get('order')=='desc' else len(want))
    assert all(not m.content_truncated for m in result.messages)
    assert current_budget.get().action_calls == 1


async def test_history_pages_every_user_message_once_including_archived_and_unarchived(history_case):
    cfg, db, chat, repo, ctx, other, prepared, search, texts = history_case
    first = await search.query_history(ctx, 'general_agent', args(limit=2), prepared)
    assert [m.seq for m in first.messages] == [1,3] and first.total_matches == 5
    assert first.has_more and not first.complete and first.offset == 0 and first.next_cursor
    second = await search.query_history(ctx, 'general_agent', args(limit=2, cursor=first.next_cursor), prepared)
    third = await search.query_history(ctx, 'general_agent', args(limit=2, cursor=second.next_cursor), prepared)
    assert [m.content for r in [first,second,third] for m in r.messages] == texts
    assert [r.offset for r in [first,second,third]] == [0,2,4]
    assert not third.has_more and not third.complete and third.next_cursor is None
    assert (await repo.chat.state('u',ctx.conversation_id))['working_archived_through_seq'] == 5
    async with db.session() as s:
        audits = (await s.scalars(select(MemoryAccessAudit))).all()
        assert len(audits)==3 and all(a.action_kind=='query_history' and a.query_digest for a in audits)
        assert 'Python' not in json.dumps([a.query_digest for a in audits])


async def test_history_scope_owner_current_run_and_failed_messages_are_excluded(history_case):
    cfg, db, chat, repo, ctx, other, prepared, search, texts = history_case
    current = ctx.model_copy(update={'run_id':ctx.run_id})
    await chat.start('u',ctx.conversation_id,ctx.run_id)
    await chat.finish('u',ctx.conversation_id,ctx.run_id,'本轮回答','completed')
    result = await search.query_history(current, 'general_agent', args(scope='all_conversations'), prepared)
    assert len(result.messages)==7 and result.total_matches==7
    assert {m.conversation_id for m in result.messages} == {ctx.conversation_id,other.conversation_id}
    assert all(m.content != '本轮问题' for m in result.messages)
    async with db.session() as s, s.begin():
        row=await s.scalar(select(Message).where(Message.conversation_id==ctx.conversation_id,Message.seq==3))
        (await s.get(ChatRun,row.run_id)).status='failed'
    result=await search.query_history(ctx,'general_agent',args(),prepared)
    assert [m.seq for m in result.messages]==[1,5,7,9]


async def test_cursor_is_bound_to_filters_consumer_and_run(history_case):
    cfg, db, chat, repo, ctx, other, prepared, search, texts = history_case
    first=await search.query_history(ctx,'a',args(limit=1),prepared)
    for consumer, context, options in [
        ('b',ctx,dict(limit=1)), ('a',other,dict(limit=1)), ('a',ctx,dict(limit=1,keywords=['Python']))]:
        denied=await search.query_history(context,consumer,args(cursor=first.next_cursor,**options),prepared)
        assert not denied.messages and denied.degraded_code=='MEMORY_HISTORY_CURSOR_INVALID'
    before=current_budget.get().action_calls
    from app.core.errors import AppError
    with pytest.raises(AppError) as caught:
        await search.query_history(ctx.model_copy(update={'user_id':'foreign'}),'a',args(),prepared)
    assert caught.value.status==404 and current_budget.get().action_calls==before


@pytest.mark.parametrize('options', [
    {'keywords':['']}, {'keywords':[' ']}, {'keywords':['x']*6}, {'limit':51}, {'user_id':'foreign'},
    {'conversation_id':'other'}, {'start_time':'2026-12-01'}, {'start_time':'2026-12-01T00:00:00'},
    {'start_time':'2026-12-02T00:00:00Z','end_time':'2026-12-01T00:00:00Z'}])
def test_history_args_reject_invalid_identity_unbounded_or_ambiguous_times(options):
    with pytest.raises(ValidationError): args(**options)


@pytest.mark.parametrize('failure',['database','audit'])
async def test_history_dependencies_never_return_unaudited_content(history_case,monkeypatch,failure):
    cfg, db, chat, repo, ctx, other, prepared, search, texts = history_case
    async def fail(*a,**k): raise RuntimeError('private payload')
    monkeypatch.setattr(repo,'history_page' if failure=='database' else 'audit',fail)
    result=await search.query_history(ctx,'a',args(),prepared)
    assert result.status=='unavailable' and not result.messages
    assert 'private payload' not in result.model_dump_json()


async def test_history_truncation_budget_quota_and_revalidation(history_case):
    cfg, db, chat, repo, ctx, other, prepared, search, texts = history_case
    search.settings=cfg.model_copy(update={'memory_history_max_tokens':1800})
    async with db.session() as s,s.begin():
        row=await s.scalar(select(Message).where(Message.conversation_id==ctx.conversation_id,Message.seq==1))
        row.content='超长中文🙂'*2000
    result=await search.query_history(ctx,'a',args(),prepared)
    assert result.messages[0].content_truncated and not result.complete and result.has_more
    assert len(result.model_dump_json().encode())<=1800
    tampered=result.model_copy(update={'messages':[result.messages[0].model_copy(update={'content':'injected'})]})
    refreshed=(await search.revalidate(ctx,[tampered],prepared))[0]
    assert refreshed.messages[0].content.startswith('超长中文') and 'injected' not in refreshed.model_dump_json()
    async with db.session() as s,s.begin():
        (await s.get(Message,result.messages[0].id)).status='failed'
    assert not (await search.revalidate(ctx,[result],prepared))[0].messages
    for i in range(3): await search.query_history(ctx,'a',args(),prepared)
    limited=await search.query_history(ctx,'a',args(),prepared)
    assert limited.status=='limit_reached' and current_budget.get().memory_history_calls==4


async def test_recall_controller_reads_multiple_pages_for_question_type_summary(history_case):
    cfg, db, chat, repo, ctx, other, prepared, search, texts = history_case
    class Model:
        def __init__(self): self.requests=[]
        async def decide(self,request):
            self.requests.append(request)
            if len(self.requests)==1: return {'kind':'query_history','arguments':{'role':'user','limit':2}}
            last=request.observations[-1]
            if last.has_more: return {'kind':'query_history','arguments':{'role':'user','limit':2,'cursor':last.next_cursor}}
            assert [m.content for r in request.observations for m in r.messages]==texts
            return {'kind':'continue'}
    model=Model()
    results=await RecallController(model,search,cfg).recall(ctx,'general_agent',prepared)
    assert len(results)==3 and len(model.requests)==4
    assert all(r.total_matches==5 for r in results)


async def test_react_queries_history_without_requiring_semantic_hit(history_case):
    from app.services.react_runtime import ReActRuntime
    from app.schemas.agent_runtime import TaskAssignment,TaskRunContext
    from test_react_runtime import Model,Audit
    cfg, db, chat, repo, ctx, other, prepared, search, texts = history_case
    model=Model([{'kind':'memory_query_history','arguments':{'keywords':['Python'],'role':'user'}},
        {'kind':'finish','proposed_outcome':'answered','answer':'问过Python排序实现。'}])
    audit=Audit();events=[]
    async def emit(kind,payload): events.append(payload)
    assignment=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='general_agent',purpose='answer',objective='总结问题类型',request_excerpt='总结问题类型')
    report=await ReActRuntime(model,None,None,audit,None,cfg,memory_search=search).run_task(assignment,TaskRunContext(ctx,prepared,current_budget.get()),emit)
    observed=model.requests[1].memory_observations[0]
    assert observed.total_matches==2 and observed.complete and observed.messages[0].content==texts[0]
    assert audit.actions['1']['name']=='query_chat_history' and audit.actions['1']['kind']=='tool'
    assert report.outputs==[] and report.evidence_refs==[] and 'Python归并排序' not in str(events)


async def test_history_moves_a_full_message_to_next_page_instead_of_fragmenting_it(history_case):
    cfg, db, chat, repo, ctx, other, prepared, search, texts = history_case
    search.settings=cfg.model_copy(update={'memory_history_max_tokens':1500})
    first=await search.query_history(ctx,'a',args(),prepared)
    assert first.has_more and all(not m.content_truncated for m in first.messages)
    second=await search.query_history(ctx,'a',args(cursor=first.next_cursor),prepared)
    assert all(not m.content_truncated for m in second.messages)
    assert [m.content for r in (first,second) for m in r.messages]==texts


async def test_history_global_quota_is_atomic_and_never_exceeds_parent_actions(history_case):
    import asyncio
    cfg, db, chat, repo, ctx, other, prepared, search, texts = history_case
    results=await asyncio.gather(*[search.query_history(ctx,f'agent{i%3}',args(),prepared) for i in range(12)])
    assert sum(r.status=='matched' for r in results)==8
    assert sum(r.status=='limit_reached' for r in results)==4
    assert current_budget.get().action_calls==current_budget.get().memory_history_calls==8


async def test_history_snapshot_excludes_late_completions_and_none_are_read_on_continue(history_case,monkeypatch):
    cfg, db, chat, repo, ctx, other, prepared, search, texts = history_case
    await chat.start('u',ctx.conversation_id,ctx.run_id)
    await chat.finish('u',ctx.conversation_id,ctx.run_id,'本轮回答','completed')
    late=await seed(chat,1,cid=ctx.conversation_id)
    async with db.session() as s,s.begin():
        run=await s.get(ChatRun,late.run_id)
        run.finished_at=datetime(2026,12,31)
        for row in (await s.scalars(select(Message).where(Message.run_id==late.run_id))).all():
            row.created_at=datetime(2026,12,1)
    assert (await search.query_history(ctx,'a',args(),prepared)).total_matches==5
    async def forbidden(*a,**kw): raise AssertionError('continue must not read history')
    monkeypatch.setattr(repo,'history_page',forbidden)
    class Model:
        async def decide(self,request): return {'kind':'continue'}
    assert await RecallController(Model(),search,cfg).recall(ctx,'b',prepared)==[]


async def test_history_timeout_is_safe_and_cancellation_propagates(history_case,monkeypatch):
    import asyncio
    cfg, db, chat, repo, ctx, other, prepared, search, texts = history_case
    async def timeout(*a,**kw): raise TimeoutError('private history')
    monkeypatch.setattr(repo,'history_page',timeout)
    result=await search.query_history(ctx,'a',args(),prepared)
    assert not result.messages and result.status=='unavailable' and 'private history' not in result.model_dump_json()
    async def cancel(*a,**kw): raise asyncio.CancelledError
    monkeypatch.setattr(repo,'history_page',cancel)
    with pytest.raises(asyncio.CancelledError): await search.query_history(ctx,'b',args(),prepared)


async def test_structured_recall_transport_selects_keyword_time_history_query(history_case):
    import httpx
    from app.adapters.llm import OpenAIModel
    from app.adapters.memory_recall import MemoryRecallModel
    from test_llm import completion
    cfg, db, chat, repo, ctx, other, prepared, search, texts = history_case
    requests=[]
    def handler(request):
        payload=json.loads(request.content)
        data=json.loads(payload['messages'][1]['content']);requests.append(data)
        if len(requests)==1:
            assert data['remaining_history_queries']==4
            result={'kind':'query_history','arguments':{'keywords':['PYTHON'],
                'start_time':'2026-12-01T00:00:00Z','end_time':'2026-12-03T00:00:00Z'}}
        else:
            result={'kind':'continue'}
            assert data['observations'][0]['complete']
            assert [m['content'] for m in data['observations'][0]['messages']]==texts[:2]
        return httpx.Response(200,json=completion(json.dumps(result),'stop'))
    transport=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    try:
        results=await RecallController(MemoryRecallModel(transport,cfg),search,cfg).recall(ctx,'planner',prepared)
        assert len(results)==1 and results[0].total_matches==2 and len(requests)==2
    finally: await transport.close()


async def test_long_chat_question_list_reaches_answer_and_restores_safe_query_activity(tmp_path):
    import httpx
    from app.adapters.llm import ModelChunk
    from app.main import create_app
    from app.schemas.agent import AgentContext
    from test_memory_repository import memory_settings
    from test_memory_compaction import Extraction,Embedding,Vector
    from test_migrations import migrate
    from test_auto_chat import Model,events
    url=f'sqlite+aiosqlite:///{tmp_path / "history-api.db"}'
    migrate(url,'upgrade','head')
    cfg=memory_settings(mysql_url=url)
    questions=['你好']+[f'{["排序算法","预约场馆","查询账单"][i%3]}的问题{i}？' for i in range(21)]
    class Recall:
        async def decide(self,request):
            if not request.observations: return {'kind':'query_history','arguments':{'role':'user'}}
            page=request.observations[-1]
            if page.has_more: return {'kind':'query_history','arguments':{'role':'user','cursor':page.next_cursor}}
            return {'kind':'continue'}
    class Answer(Model):
        async def stream(self,messages):
            self.calls+=1
            background=next(m['content'] for m in messages if m['content'].startswith('主动检索的私人历史资料（'))
            pages=json.loads(background.split('）：',1)[1])
            assert [m['content'] for p in pages for m in p['messages']]==questions
            assert pages[0]['offset']==0 and pages[-1]['has_more'] is False
            assert all(p['total_matches']==len(questions) for p in pages)
            assert all(not m['content_truncated'] for p in pages for m in p['messages'])
            assert messages[-1]['content']=='总结当前对话所有问题的类型，并列出我问过哪些问题'
            yield ModelChunk(content='已读取此前22条用户发言，其中1条是问候，21个问题涉及排序算法、场馆预约和账单查询。')
            yield ModelChunk(finish_reason='stop')
    model,embedding,vector=Answer(),Embedding(),Vector()
    app=create_app(cfg,llm=model,memory_extraction=Extraction(),memory_embedding=embedding,memory_vector=vector,memory_recall=Recall())
    async with app.router.lifespan_context(app):
        cid=(await app.state.repo.create('demo-user','通用问题汇总'))['conversation_id']
        for text in questions:
            ids=await app.state.repo.accept('demo-user',cid,str(uuid4()),text)
            await app.state.repo.start('demo-user',cid,ids['run_id'])
            await app.state.repo.finish('demo-user',cid,ids['run_id'],'简短回答','completed')
        ctx=AgentContext(user_id='demo-user',message='归档',deadline=monotonic()+120,
            **{k:ids[k] for k in ('conversation_id','run_id','user_message_id','assistant_message_id')})
        while (await app.state.memory_compaction.process_one(ctx)).status=='committed': pass
        assert (await app.state.repo.state('demo-user',cid))['working_archived_through_seq']>=30
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            records=events(await client.post('/api/v1/chat/stream',json={'conversation_id':cid,
                'client_request_id':str(uuid4()),'message':'总结当前对话所有问题的类型，并列出我问过哪些问题'}))
            assert records[-1]['type']=='done',records
            assert '21个问题' in ''.join(r['content'] for r in records if r['type']=='message_delta')
            activities=[r['memory_activity'] for r in records if r['type']=='memory_status']
            assert sum(a['operation']=='query_history' and a['status']=='succeeded' for a in activities)==2
            assert '排序算法' not in json.dumps(activities,ensure_ascii=False)
            before=model.calls,len(embedding.texts)
            snapshot=(await client.get('/api/v1/chat/runs/'+records[0]['run_id'])).json()['data']
            assert sum(a['operation']=='query_history' for a in snapshot['assistant_message']['memory_activity'])==2
            assert (model.calls,len(embedding.texts))==before
