"""Unified model-generated retrieval: filtering, fusion and honest coverage."""
import json
from datetime import datetime,timedelta
from time import monotonic
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.models.chat import Message,ChatRun
from app.models.memory import MemoryCompaction
from app.repositories.memory import source_hash,working
from app.schemas.orchestration import PreparedMemory
from app.services.run_budget import RunBudgetState,current_budget
from test_memory_repository import memory_db,seed
from test_memory_compaction import Embedding,Vector,Extraction
from app.services.memory_scope import explicit_cross_conversation, enforce_scope


def args(**values):
    from app.schemas.memory_retrieval import MemoryRetrievalArgs
    return MemoryRetrievalArgs(**values)


def test_memory_scope_requires_explicit_cross_conversation_intent():
    assert not explicit_cross_conversation('总结当前问题')
    assert explicit_cross_conversation('检索其它会话里讨论过的排序问题')
    assert explicit_cross_conversation('search all conversations for the ranking issue')
    assert enforce_scope('all_conversations', '总结当前问题') == ('current_conversation', True)
    assert enforce_scope('all_conversations', '查看其它会话的记录') == ('all_conversations', False)


@pytest.fixture
async def unified(memory_db):
    from app.services.memory_search import MemorySearchService
    cfg,db,chat,repo=memory_db
    ctx=await seed(chat,8)
    base=datetime(2026,12,1)
    async with db.session() as s,s.begin():
        rows=(await s.scalars(select(Message).where(Message.conversation_id==ctx.conversation_id).order_by(Message.seq))).all()
        for row in rows:
            row.created_at=base+timedelta(hours=row.seq)
            row.content=(f'Python排序问题{row.seq}' if row.role=='user' else f'算法回答{row.seq}')
        task=await s.scalar(select(MemoryCompaction).where(MemoryCompaction.conversation_id==ctx.conversation_id))
        task.source_hash=source_hash([working(r) for r in rows[:5]])
    from app.services.memory_compaction import MemoryCompactionService
    embedding,vector=Embedding(),Vector()
    assert (await MemoryCompactionService(repo,Extraction(),embedding,vector,cfg).process_one(ctx)).status=='committed'
    other=await seed(chat,1)
    foreign=await seed(chat,1,user='foreign')
    prepared=PreparedMemory(0,'',(),memory_policy='three_level_v1',user_memory_revision=await repo.revision('u'))
    ids=await chat.accept('u',ctx.conversation_id,str(uuid4()),'当前问题')
    ctx=ctx.model_copy(update={k:ids[k] for k in ('run_id','user_message_id','assistant_message_id')})
    token=current_budget.set(RunBudgetState(40,16,monotonic()+120))
    try: yield cfg,db,chat,repo,ctx,other,prepared,MemorySearchService(repo,embedding,vector,cfg),embedding,vector
    finally: current_budget.reset(token)


@pytest.mark.parametrize('values',[
    {'mode':'semantic'},{'mode':'keyword'},{'mode':'time'},{'mode':'hybrid','query':'x'},
    {'mode':'list','query':'ignored'},{'mode':'list','keywords':['x']},
    {'mode':'keyword','keywords':[' ']},{'mode':'keyword','keywords':['x']*6},
    {'mode':'list','limit':51},{'mode':'list','targets':[]},
    {'mode':'list','targets':['episodic','episodic']},{'mode':'list','return_fields':['user_id']},
    {'mode':'list','start_time':'2026-12-01T00:00:00'},
    {'mode':'time','time_point':'2026-12-01T01:00:00Z','start_time':'2026-12-01T00:00:00Z'},
    {'mode':'list','user_id':'foreign'}])
def test_retrieval_rejects_ambiguous_ignored_unbounded_or_identity_fields(values):
    with pytest.raises(ValidationError): args(**values)


async def test_keyword_time_and_field_projection_are_model_parameters(unified):
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    before=len(embedding.texts)
    result=await search.retrieve(ctx,'general_agent',args(mode='keyword',targets=['chat_message'],
        keywords=['PYTHON','排序'],role='user',start_time='2026-12-01T11:00:00+08:00',
        end_time='2026-12-01T16:00:00+08:00',return_fields=['content','seq']),prepared)
    assert result.status=='matched' and result.total_matches==3 and result.complete
    assert [i.fields['seq'] for i in result.items]==[3,5,7]
    assert all(set(i.fields)=={'content','seq'} for i in result.items)
    assert len(embedding.texts)==before and current_budget.get().action_calls==1


async def test_list_pages_all_questions_and_binds_cursor_to_consumer(unified):
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    options=dict(mode='list',targets=['chat_message'],role='user',limit=3)
    first=await search.retrieve(ctx,'a',args(**options),prepared)
    denied=await search.retrieve(ctx,'b',args(**options,cursor=first.next_cursor),prepared)
    assert denied.status=='unavailable' and not denied.items
    second=await search.retrieve(ctx,'a',args(**options,cursor=first.next_cursor),prepared)
    last=await search.retrieve(ctx,'a',args(**options,cursor=second.next_cursor),prepared)
    assert [p.offset for p in (first,second,last)]==[0,3,6]
    assert len({i.id for p in (first,second,last) for i in p.items})==8
    assert all(p.total_matches==8 and p.retrieval_id==first.retrieval_id for p in (first,second,last))
    assert first.partial and 'MORE_RESULTS' in first.notices and not last.complete and not last.has_more


async def test_all_conversations_is_forced_to_current_without_explicit_user_intent(unified):
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    result=await search.retrieve(ctx,'scope',args(mode='list',scope='all_conversations',
        targets=['chat_message'],limit=50,return_fields=['conversation_id','seq']),prepared)
    assert result.total_matches==16
    assert {item.fields['conversation_id'] for item in result.items}=={ctx.conversation_id}
    assert 'SCOPE_FORCED_CURRENT' in result.notices


async def test_all_conversations_is_allowed_when_user_explicitly_requests_other_chats(unified):
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    explicit=ctx.model_copy(update={'message':'检索其它会话中的聊天记录'})
    result=await search.retrieve(explicit,'scope',args(mode='list',scope='all_conversations',
        targets=['chat_message'],limit=50,return_fields=['conversation_id']),prepared)
    assert result.total_matches==18
    assert {item.fields['conversation_id'] for item in result.items}=={ctx.conversation_id,other.conversation_id}


async def test_time_point_expands_half_open_window_and_omission_is_explicit(unified):
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    page=await search.retrieve(ctx,'a',args(mode='time',targets=['chat_message'],time_point='2026-12-01T04:00:00Z',
        time_window_seconds=3600,return_fields=['seq']),prepared)
    assert [i.fields['seq'] for i in page.items]==[3,4]
    assert page.total_matches==2 and not page.complete and page.partial and 'FIELDS_OMITTED' in page.notices


async def test_semantic_uses_model_rewrite_and_reports_candidate_scope(unified):
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    result=await search.retrieve(ctx,'a',args(mode='semantic',query='之前的事',rewritten_query='校园场馆咨询',targets=['episodic']),prepared)
    assert result.items and embedding.texts[-1]=='校园场馆咨询'
    assert result.total_matches is None and result.candidate_count==1 and not result.complete
    assert 'CANDIDATE_SCOPE' in result.notices and result.partial


async def test_hybrid_fuses_deduplicates_and_filters_expanded_originals(unified):
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    result=await search.retrieve(ctx,'a',args(mode='hybrid',query='算法咨询',keywords=['Python'],
        targets=['chat_message'],role='user',start_time='2026-12-01T03:00:00Z',end_time='2026-12-01T08:00:00Z',
        return_fields=['content','seq','matched_by','score']),prepared)
    assert len(result.items)==3 and len({i.id for i in result.items})==3
    assert {i.fields['seq'] for i in result.items}=={3,5,7}
    assert result.items[0].fields['matched_by']==['semantic','keyword']
    assert result.items[0].fields['score']>result.items[-1].fields['score']
    assert 'EPISODE_SOURCE_SEMANTICS' in result.notices and result.total_matches is None


async def test_vector_failure_degrades_hybrid_but_not_sql_or_audit(unified,monkeypatch):
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    embedding.fail=True
    result=await search.retrieve(ctx,'a',args(mode='hybrid',query='排序',keywords=['Python'],targets=['chat_message']),prepared)
    assert result.items and 'VECTOR_UNAVAILABLE' in result.notices and result.partial
    assert 'external unavailable' not in result.model_dump_json()
    async def fail(*a,**k): raise RuntimeError('private payload')
    monkeypatch.setattr(repo,'audit',fail)
    unavailable=await search.retrieve(ctx,'a',args(mode='list',targets=['chat_message']),prepared)
    assert not unavailable.items and unavailable.status=='unavailable'
    assert 'private payload' not in unavailable.model_dump_json()


async def test_permissions_before_embedding_and_cached_body_is_revalidated(unified):
    from app.core.errors import AppError
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    before=len(embedding.texts)
    with pytest.raises(AppError) as caught:
        await search.retrieve(ctx.model_copy(update={'user_id':'foreign'}),'a',args(mode='semantic',query='x'),prepared)
    assert caught.value.status==404 and len(embedding.texts)==before
    result=await search.retrieve(ctx,'a',args(mode='list',targets=['chat_message'],role='user'),prepared)
    tampered=result.model_copy(update={'items':[result.items[0].model_copy(update={'fields':{'content':'injected'}})]})
    fresh=(await search.revalidate(ctx,[tampered],prepared))[0]
    assert fresh.items[0].fields['content']=='Python排序问题1'
    async with db.session() as s,s.begin(): (await s.get(Message,result.items[0].id)).status='failed'
    assert not (await search.revalidate(ctx,[result],prepared))[0].items


async def test_recall_and_react_accept_unified_model_generated_parameters(unified):
    from app.services.memory_search import RecallController
    from app.services.react_runtime import ReActRuntime
    from app.schemas.agent_runtime import TaskAssignment,TaskRunContext
    from test_react_runtime import Model,Audit
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    class Recall:
        async def decide(self,request):
            assert request.remaining_retrievals>0
            assert request.current_time==prepared.prepared_at and request.user_timezone=='Asia/Shanghai'
            return {'kind':'continue'} if request.observations else {'kind':'retrieve','arguments':{
                'mode':'keyword','keywords':['Python'],'targets':['chat_message'],'role':'user','limit':8}}
    result=await RecallController(Recall(),search,cfg).recall(ctx,'planner',prepared)
    assert result[0].total_matches==8 and result[0].complete
    model=Model([{'kind':'memory_retrieve','arguments':{'mode':'list','targets':['chat_message'],'role':'user'}},
        {'kind':'finish','proposed_outcome':'answered','answer':'问过排序问题。'}])
    assignment=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='general_agent',purpose='answer',objective='总结',request_excerpt='总结')
    audit=Audit();events=[]
    async def emit(kind,payload): events.append(payload)
    report=await ReActRuntime(model,None,None,audit,None,cfg,memory_search=search).run_task(assignment,TaskRunContext(ctx,prepared,current_budget.get()),emit)
    assert model.requests[1].memory_observations[0].total_matches==8
    assert model.requests[0].current_time==prepared.prepared_at
    assert audit.actions['1']['name']=='retrieve_memory' and report.outputs==[] and report.evidence_refs==[]
    assert 'Python排序' not in str(events)


async def test_unified_episodic_hit_can_authorize_same_consumer_source_read(unified):
    from app.schemas.memory import MemorySourceArgs
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    result=await search.retrieve(ctx,'a',args(mode='semantic',targets=['episodic'],query='校园咨询',return_fields=['content']),prepared)
    source=await search.read_source(ctx,'a',MemorySourceArgs(memory_id=result.items[0].id),prepared,[result])
    assert source.source and source.source.messages[0].seq==1
    denied=await search.read_source(ctx,'b',MemorySourceArgs(memory_id=result.items[0].id),prepared,[result])
    assert denied.source is None


async def test_unified_exhaustion_does_not_advertise_legacy_actions():
    from app.adapters.memory_recall import MemoryRecallModel
    from app.schemas.memory import RecallRequest
    from test_memory_repository import memory_settings
    class Transport:
        async def structured_json(self,messages,adapter,*a):
            schema=json.loads(messages[0]['content'].split('JSON Schema: ',1)[1])
            assert 'MemorySearchArgs' not in schema.get('$defs',{})
            assert 'ChatHistoryArgs' not in schema.get('$defs',{})
            return adapter.validate_python({'kind':'continue'})
    request=RecallRequest(agent_id='planner',message='x',history=[],observations=[],remaining_searches=2,
        remaining_history_queries=4,remaining_retrievals=0,retrieval_protocol='unified')
    await MemoryRecallModel(Transport(),memory_settings()).decide(request)


async def test_all_sources_and_cross_conversation_queries_only_return_owner(unified):
    from app.models.memory import MemoryRecord
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    async with db.session() as s,s.begin():
        episode=await s.scalar(select(MemoryRecord).where(MemoryRecord.user_id=='u'))
        episode.status='active'
    current=await search.retrieve(ctx,'a',args(mode='list',limit=50),prepared)
    assert current.total_matches==17 and {i.kind for i in current.items}=={'chat_message','episodic'}
    explicit=ctx.model_copy(update={'message':'检索其它会话里的聊天记录'})
    all_own=await search.retrieve(explicit,'a',args(mode='list',scope='all_conversations',targets=['chat_message'],limit=50,
        return_fields=['conversation_id','content']),prepared)
    assert all_own.total_matches==18
    assert {i.fields['conversation_id'] for i in all_own.items}=={ctx.conversation_id,other.conversation_id}


async def test_candidate_paging_never_reembeds_and_cursor_filters_cannot_change(unified):
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    options=dict(mode='hybrid',query='算法',keywords=['Python'],targets=['chat_message'],role='user',limit=3)
    first=await search.retrieve(ctx,'a',args(**options),prepared);before=len(embedding.texts)
    second=await search.retrieve(ctx,'a',args(**options,cursor=first.next_cursor),prepared)
    last=await search.retrieve(ctx,'a',args(**options,cursor=second.next_cursor),prepared)
    assert len(embedding.texts)==before and len({i.id for r in (first,second,last) for i in r.items})==8
    assert all(r.total_matches is None and not r.complete for r in (first,second,last))
    invalid=await search.retrieve(ctx,'b',args(**{**options,'keywords':['changed']},cursor=first.next_cursor),prepared)
    assert invalid.degraded_code=='MEMORY_RETRIEVAL_CURSOR_INVALID' and not invalid.items


async def test_exact_empty_time_and_literal_percent_underscore_match(unified):
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    async with db.session() as s,s.begin():
        row=await s.scalar(select(Message).where(Message.conversation_id==ctx.conversation_id,Message.seq==15))
        row.content='折扣100%_有效'
    result=await search.retrieve(ctx,'a',args(mode='keyword',keywords=['100%_'],targets=['chat_message']),prepared)
    assert result.total_matches==1 and result.complete and result.items[0].fields['content']=='折扣100%_有效'
    empty=await search.retrieve(ctx,'a',args(mode='time',end_time='2026-11-01T00:00:00Z'),prepared)
    assert empty.status=='empty' and empty.total_matches==0 and empty.complete


async def test_unicode_output_budget_fragments_only_oversized_single_message(unified):
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    async with db.session() as s,s.begin():
        row=await s.scalar(select(Message).where(Message.conversation_id==ctx.conversation_id,Message.seq==15))
        row.content='测试超长🙂'*2000
    search.settings=cfg.model_copy(update={'memory_retrieval_max_tokens':1500})
    result=await search.retrieve(ctx,'a',args(mode='list',targets=['chat_message'],order='desc',limit=1,role='user'),prepared)
    assert len(result.model_dump_json().encode())<=1500
    assert result.items[0].content_truncated and 'CONTENT_TRUNCATED' in result.notices
    assert result.items[0].fields['content'].startswith('测试超长') and not result.complete


async def test_parent_quota_is_atomic_and_cancellation_propagates(unified,monkeypatch):
    import asyncio
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    results=await asyncio.gather(*[search.retrieve(ctx,f'consumer{i%3}',args(mode='list',targets=['episodic']),prepared) for i in range(12)])
    assert sum(r.status=='matched' for r in results)==8
    assert sum(r.status=='limit_reached' for r in results)==4
    assert current_budget.get().action_calls==8
    assert current_budget.get().memory_retrieval_calls==8
    from app.services.memory_retrieval import MemoryRetrievalService
    async def cancel(*a,**k): raise asyncio.CancelledError
    monkeypatch.setattr(MemoryRetrievalService,'semantic',cancel)
    token=current_budget.set(RunBudgetState(40,16,monotonic()+120))
    try:
        with pytest.raises(asyncio.CancelledError):
            await search.retrieve(ctx,'cancel',args(mode='semantic',query='x'),prepared)
    finally: current_budget.reset(token)


async def test_sql_failure_is_not_misreported_as_vector_degradation(unified,monkeypatch):
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    async def fail(*a,**k): raise RuntimeError('private source body')
    monkeypatch.setattr(repo,'resolve_hits',fail)
    result=await search.retrieve(ctx,'a',args(mode='hybrid',query='排序',keywords=['Python']),prepared)
    assert result.status=='unavailable' and not result.items and 'VECTOR_UNAVAILABLE' not in result.notices
    assert 'private source body' not in result.model_dump_json()


async def test_real_structured_transport_generates_unified_parameters(unified):
    import httpx
    from app.adapters.llm import OpenAIModel
    from app.adapters.memory_recall import MemoryRecallModel
    from app.services.memory_search import RecallController
    from test_llm import completion
    cfg,db,chat,repo,ctx,other,prepared,search,embedding,vector=unified
    requests=[]
    def handler(request):
        payload=json.loads(request.content);data=json.loads(payload['messages'][1]['content']);requests.append(data)
        schema=json.loads(payload['messages'][0]['content'].split('JSON Schema: ',1)[1])
        assert 'MemoryRetrievalArgs' in schema['$defs'] and 'MemorySearchArgs' not in schema['$defs']
        if len(requests)==1:
            decision={'kind':'retrieve','arguments':{'mode':'keyword','keywords':['Python'],'targets':['chat_message'],
                'role':'user','start_time':'2026-12-01T03:00:00Z','end_time':'2026-12-01T08:00:00Z','return_fields':['content','seq']}}
        else:
            assert [i['fields']['seq'] for i in data['observations'][0]['items']]==[3,5,7]
            decision={'kind':'continue'}
        return httpx.Response(200,json=completion(json.dumps(decision),'stop'))
    transport=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    try:
        result=await RecallController(MemoryRecallModel(transport,cfg),search,cfg).recall(ctx,'planner',prepared)
        assert result[0].complete and len(requests)==2
    finally: await transport.close()


async def test_unified_long_chat_actual_prompt_and_get_restore(tmp_path):
    import httpx
    from app.adapters.llm import ModelChunk
    from app.main import create_app
    from app.schemas.agent import AgentContext
    from test_memory_repository import memory_settings
    from test_migrations import migrate
    from test_auto_chat import Model,events
    url=f'sqlite+aiosqlite:///{tmp_path / "unified-api.db"}'
    migrate(url,'upgrade','head');cfg=memory_settings(mysql_url=url)
    questions=['你好']+[f'问题{i}：'+['Python算法','预约场馆','查询账单'][i%3] for i in range(21)]
    class Recall:
        async def decide(self,request):
            options=dict(mode='list',targets=['chat_message'],role='user',limit=20,return_fields=['content','seq'])
            if not request.observations: return {'kind':'retrieve','arguments':options}
            page=request.observations[-1]
            if page.has_more: return {'kind':'retrieve','arguments':{**options,'cursor':page.next_cursor}}
            return {'kind':'continue'}
    class Answer(Model):
        async def stream(self,messages):
            self.calls+=1
            block=next(m['content'] for m in messages if m['content'].startswith('主动检索的私人历史资料（'))
            pages=json.loads(block.split('）：',1)[1])
            assert [i['fields']['content'] for p in pages for i in p['items']]==questions
            assert pages[0]['offset']==0 and pages[-1]['has_more'] is False
            assert all(p['retrieval_id']==pages[0]['retrieval_id'] and p['total_matches']==22 for p in pages)
            yield ModelChunk(content='此前有1条问候、21个问题，涉及算法、场馆和账单。')
            yield ModelChunk(finish_reason='stop')
    answer,embedding,vector=Answer(),Embedding(),Vector()
    app=create_app(cfg,llm=answer,memory_extraction=Extraction(),memory_embedding=embedding,memory_vector=vector,memory_recall=Recall())
    async with app.router.lifespan_context(app):
        cid=(await app.state.repo.create('demo-user','统一检索'))['conversation_id']
        for text in questions:
            ids=await app.state.repo.accept('demo-user',cid,str(uuid4()),text)
            await app.state.repo.start('demo-user',cid,ids['run_id'])
            await app.state.repo.finish('demo-user',cid,ids['run_id'],'回答','completed')
        ctx=AgentContext(user_id='demo-user',message='归档',deadline=monotonic()+120,
            **{k:ids[k] for k in ('conversation_id','run_id','user_message_id','assistant_message_id')})
        while (await app.state.memory_compaction.process_one(ctx)).status=='committed': pass
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            records=events(await client.post('/api/v1/chat/stream',json={'conversation_id':cid,'client_request_id':str(uuid4()),'message':'总结当前对话所有问题类型'}))
            assert records[-1]['type']=='done',records
            assert '21个问题' in ''.join(r['content'] for r in records if r['type']=='message_delta')
            activity=[r['memory_activity'] for r in records if r['type']=='memory_status' and r['memory_activity']['operation']=='retrieve']
            assert len(activity)==2 and 'Python' not in str(activity)
            before=answer.calls,len(embedding.texts)
            saved=(await client.get('/api/v1/chat/runs/'+records[0]['run_id'])).json()['data']['assistant_message']
            assert sum(a['operation']=='retrieve' for a in saved['memory_activity'])==2
            assert before==(answer.calls,len(embedding.texts))
