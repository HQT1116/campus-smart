"""Original chat reads require a consumer's audited episodic search in this run."""
from time import monotonic
from uuid import uuid4
import pytest
from sqlalchemy import select
from pydantic import ValidationError
from app.core.errors import AppError
from app.models.chat import Message,Conversation
from app.models.memory import MemoryRecord,MemoryAccessAudit
from app.schemas.memory import MemorySearchArgs
from app.schemas.orchestration import PreparedMemory
from app.services.memory_compaction import MemoryCompactionService
from app.services.memory_search import MemorySearchService,RecallController
from app.services.memory_management import MemoryManagementService
from app.services.run_budget import RunBudgetState,current_budget
from test_memory_repository import memory_db,seed
from test_memory_compaction import Extraction,Embedding,Vector


@pytest.fixture
async def source_case(memory_db):
    cfg,db,chat,repo=memory_db
    old=await seed(chat)
    embedding,vector=Embedding(),Vector()
    assert (await MemoryCompactionService(repo,Extraction(),embedding,vector,cfg).process_one(old)).status=='committed'
    # Retrieval is deliberately from a different conversation.
    context=await seed(chat,1)
    prepared=PreparedMemory(0,'',(),memory_policy='three_level_v1',user_memory_revision=await repo.revision('u'))
    search=MemorySearchService(repo,embedding,vector,cfg)
    token=current_budget.set(RunBudgetState(40,16,monotonic()+120))
    try:
        matched=await search.search(context,'general_agent',MemorySearchArgs(query='之前的咨询'),prepared)
        yield cfg,db,chat,repo,context,prepared,search,matched,old,embedding
    finally: current_budget.reset(token)


async def test_read_source_returns_only_five_completed_originals_without_embedding_or_rehydration(source_case):
    from app.schemas.memory import MemorySourceArgs
    cfg,db,chat,repo,ctx,prepared,search,matched,old,embedding=source_case
    before=len(embedding.texts)
    result=await search.read_source(ctx,'general_agent',MemorySourceArgs(memory_id=matched.items[0].memory_id),prepared,[matched])
    assert result.status=='matched' and result.source.historical_only
    assert [m.content for m in result.source.messages]==['问题0','回答0','问题1','回答1','问题2']
    assert [m.role for m in result.source.messages]==['user','assistant','user','assistant','user']
    assert result.source.source_conversation_id==old.conversation_id
    assert result.source.next_offset is None and not any(m.content_truncated for m in result.source.messages)
    assert len(embedding.texts)==before and current_budget.get().action_calls==2
    assert len(await repo.working_messages('u',old.conversation_id,100))==11
    assert prepared.rows==()
    async with db.session() as s:
        audit=(await s.scalars(select(MemoryAccessAudit).where(MemoryAccessAudit.action_kind=='read_source'))).one()
        assert audit.result_count==5 and audit.query_digest and audit.status=='succeeded'
        assert '问题' not in str(audit.query_digest)


@pytest.mark.parametrize('args',[{'memory_id':''},{'memory_id':'m','offset':5},{'memory_id':'m','limit':6},
    {'memory_id':'m','user_id':'foreign'},{'memory_id':'m','conversation_id':'c'}])
def test_source_args_reject_unbounded_or_identity_arguments(args):
    from app.schemas.memory import MemorySourceArgs
    with pytest.raises(ValidationError): MemorySourceArgs.model_validate(args)


async def test_source_read_requires_own_consumer_hit_and_enforces_quota(source_case):
    from app.schemas.memory import MemorySourceArgs
    cfg,db,chat,repo,ctx,prepared,search,matched,old,embedding=source_case
    args=MemorySourceArgs(memory_id=matched.items[0].memory_id)
    denied=await search.read_source(ctx,'other_agent',args,prepared,[matched])
    assert denied.source is None and denied.degraded_code=='MEMORY_SOURCE_NOT_RECALLED'
    unknown=await search.read_source(ctx,'general_agent',MemorySourceArgs(memory_id=str(uuid4())),prepared,[matched])
    assert unknown.source is None and unknown.degraded_code=='MEMORY_SOURCE_NOT_RECALLED'
    assert (await search.read_source(ctx,'general_agent',args,prepared,[matched])).status=='matched'
    assert (await search.read_source(ctx,'general_agent',args,prepared,[matched])).status=='limit_reached'
    foreign=ctx.model_copy(update={'user_id':'foreign'})
    before=current_budget.get().action_calls
    with pytest.raises(AppError) as error: await search.read_source(foreign,'general_agent',args,prepared,[matched])
    assert error.value.status==404 and current_budget.get().action_calls==before


@pytest.mark.parametrize('damage',['deleted','expired','source_owner','source_content','not_archived','preference','snapshot'])
async def test_source_read_refuses_revoked_or_invalid_source(source_case,damage):
    from app.schemas.memory import MemorySourceArgs
    from app.models.chat import utcnow
    from datetime import timedelta
    cfg,db,chat,repo,ctx,prepared,search,matched,old,embedding=source_case
    hit=matched.items[0]
    async with db.session() as s,s.begin():
        record=await s.get(MemoryRecord,hit.memory_id)
        if damage=='deleted': record.status='deleted'
        if damage=='expired': record.expires_at=utcnow()-timedelta(days=1)
        if damage=='preference': record.kind='preference'
        if damage=='snapshot': record.revision=prepared.user_memory_revision+1
        if damage=='source_owner': (await s.get(Conversation,old.conversation_id)).user_id='foreign'
        if damage=='not_archived': (await s.get(Conversation,old.conversation_id)).working_archived_through_seq=0
        if damage=='source_content': (await s.get(Message,hit.source_message_ids[0])).content='changed'
    result=await search.read_source(ctx,'general_agent',MemorySourceArgs(memory_id=hit.memory_id),prepared,[matched])
    assert result.source is None and result.status in ('empty','unavailable')


async def test_source_revalidation_discards_cached_text_and_withdraws_after_delete(source_case):
    from app.schemas.memory import MemorySourceArgs
    cfg,db,chat,repo,ctx,prepared,search,matched,old,embedding=source_case
    result=await search.read_source(ctx,'general_agent',MemorySourceArgs(memory_id=matched.items[0].memory_id),prepared,[matched])
    message=result.source.messages[0].model_copy(update={'content':'injected cached text'})
    tampered=result.model_copy(update={'source':result.source.model_copy(update={'messages':[message]})})
    refreshed=(await search.revalidate(ctx,[tampered],prepared))[0]
    assert refreshed.source.messages[0].content=='问题0'
    await MemoryManagementService(repo,embedding,search.vector,cfg).delete('u',matched.items[0].memory_id,1,str(uuid4()))
    assert (await search.revalidate(ctx,[result],prepared))[0].source is None


async def test_source_paginates_and_marks_unicode_safe_bounded_fragments(source_case):
    from app.schemas.memory import MemorySourceArgs
    from app.repositories.memory import working,source_hash
    from app.models.memory import MemoryCompaction
    cfg,db,chat,repo,ctx,prepared,search,matched,old,embedding=source_case
    hit=matched.items[0]
    async with db.session() as s,s.begin():
        row=await s.get(Message,hit.source_message_ids[0]);row.content='中文原话'*1000
        await s.flush()
        rows=(await s.scalars(chat.completed_query(old.conversation_id,0).where(Message.id.in_(hit.source_message_ids)).order_by(Message.seq))).all()
        digest=source_hash(tuple(working(r) for r in rows))
        record=await s.get(MemoryRecord,hit.memory_id);record.source_hash=digest
        (await s.get(MemoryCompaction,record.compaction_id)).source_hash=digest
    first=await search.read_source(ctx,'general_agent',MemorySourceArgs(memory_id=hit.memory_id,limit=2),prepared,[matched])
    assert first.source.messages[0].content_truncated
    assert '�' not in first.source.messages[0].content
    assert len(first.model_dump_json().encode())<=cfg.memory_source_max_tokens
    assert first.source.next_offset==len(first.source.messages)
    second=await search.read_source(ctx,'general_agent',MemorySourceArgs(memory_id=hit.memory_id,offset=first.source.next_offset),prepared,[matched])
    assert second.source.messages[0].seq==first.source.messages[-1].seq+1


@pytest.mark.parametrize('failure',['audit','database'])
async def test_source_dependency_failure_never_delivers_unaudited_originals(source_case,monkeypatch,failure):
    from app.schemas.memory import MemorySourceArgs
    cfg,db,chat,repo,ctx,prepared,search,matched,old,embedding=source_case
    async def fail(*args,**kwargs): raise RuntimeError('private exception detail')
    monkeypatch.setattr(repo,'audit' if failure=='audit' else 'source_messages',fail)
    result=await search.read_source(ctx,'general_agent',MemorySourceArgs(memory_id=matched.items[0].memory_id),prepared,[matched])
    assert result.source is None and result.status=='unavailable'
    assert 'private exception detail' not in result.model_dump_json()


async def test_source_disabled_timeout_and_cancellation_preserve_private_boundary(source_case,monkeypatch):
    import asyncio
    from app.schemas.memory import MemorySourceArgs
    cfg,db,chat,repo,ctx,prepared,search,matched,old,embedding=source_case
    args=MemorySourceArgs(memory_id=matched.items[0].memory_id)
    search.settings=cfg.model_copy(update={'three_level_memory_enabled':False})
    assert (await search.read_source(ctx,'general_agent',args,prepared,[matched])).degraded_code=='MEMORY_DISABLED'
    assert current_budget.get().memory_source_calls==0
    search.settings=cfg.model_copy(update={'memory_source_timeout_seconds':.01})
    async def slow(*args): await asyncio.sleep(1)
    monkeypatch.setattr(repo,'source_messages',slow)
    result=await search.read_source(ctx,'general_agent',args,prepared,[matched])
    assert result.source is None and result.degraded_code=='MEMORY_SOURCE_UNAVAILABLE'
    async def cancelled(*args): raise asyncio.CancelledError()
    monkeypatch.setattr(repo,'source_messages',cancelled)
    with pytest.raises(asyncio.CancelledError): await search.read_source(ctx,'general_agent',args,prepared,[matched])


async def test_source_parent_quota_caps_different_consumers(source_case):
    from app.schemas.memory import MemorySourceArgs
    cfg,db,chat,repo,ctx,prepared,search,matched,old,embedding=source_case
    args=MemorySourceArgs(memory_id=matched.items[0].memory_id)
    for consumer in ['a','a','b','b']:
        # Missing search is still an attempted action and cannot evade the cap.
        assert (await search.read_source(ctx,consumer,args,prepared,[])).status=='empty'
    assert (await search.read_source(ctx,'c',args,prepared,[])).status=='limit_reached'
    assert current_budget.get().memory_source_calls==4 and current_budget.get().action_calls==5


async def test_controller_allows_read_after_final_search_and_accounts_parent_actions(source_case):
    cfg,db,chat,repo,ctx,prepared,search,matched,old,embedding=source_case
    # This call has one semantic search left; reading must remain possible after it.
    class Model:
        def __init__(self): self.requests=[]
        async def decide(self,request):
            self.requests.append(request)
            if len(self.requests)==1: return {'kind':'search','arguments':{'query':'之前的原话'}}
            if len(self.requests)==2:
                assert request.remaining_searches==0 and request.remaining_source_reads==2
                return {'kind':'read_source','arguments':{'memory_id':request.observations[0].items[0].memory_id}}
            assert request.observations[-1].source.messages[0].content=='问题0'
            return {'kind':'continue'}
    model=Model();before=current_budget.get().action_calls
    results=await RecallController(model,search,cfg).recall(ctx,'general_agent',prepared)
    assert results[-1].source.messages[0].content=='问题0'
    assert len(model.requests)==3 and current_budget.get().action_calls==before+2


async def test_react_reads_sources_after_search_with_safe_step_and_no_business_evidence(source_case):
    from app.services.react_runtime import ReActRuntime
    from app.schemas.agent_runtime import TaskAssignment,TaskRunContext
    from test_react_runtime import Model,Audit
    cfg,db,chat,repo,ctx,prepared,search,matched,old,embedding=source_case
    model=Model([dict(kind='memory_search',arguments={'query':'以前的原话'}),
        dict(kind='memory_read_source',arguments={'memory_id':matched.items[0].memory_id}),
        dict(kind='finish',proposed_outcome='answered',answer='你当时问了问题0。')])
    audit=Audit();runtime=ReActRuntime(model,None,None,audit,None,cfg,memory_search=search)
    task=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='general_agent',purpose='answer',objective='核对原话',request_excerpt='核对原话')
    events=[]
    async def emit(kind,payload): events.append(payload)
    report=await runtime.run_task(task,TaskRunContext(ctx,prepared,current_budget.get()),emit)
    assert model.requests[2].memory_observations[-1].source.messages[0].content=='问题0'
    assert report.outputs==[] and report.evidence_refs==[]
    assert audit.actions['2']['kind']=='tool' and audit.actions['2']['name']=='read_memory_source'
    assert '问题0' not in str(events)


async def test_recall_structured_http_and_planner_contract_carry_source_observation(source_case):
    import json,httpx
    from app.adapters.llm import OpenAIModel
    from app.adapters.memory_recall import MemoryRecallModel
    from app.schemas.orchestration import PlannerRequest
    from test_llm import completion
    cfg,db,chat,repo,ctx,prepared,search,matched,old,embedding=source_case
    requests=[]
    def handler(request):
        payload=json.loads(json.loads(request.content)['messages'][1]['content']);requests.append(payload)
        if len(requests)==1: result={'kind':'search','arguments':{'query':'过去的原话'}}
        elif len(requests)==2: result={'kind':'read_source','arguments':{'memory_id':payload['observations'][0]['items'][0]['memory_id']}}
        else: result={'kind':'continue'}
        return httpx.Response(200,json=completion(json.dumps(result),'stop'))
    transport=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    try:
        observations=await RecallController(MemoryRecallModel(transport,cfg),search,cfg).recall(ctx,'planner',prepared)
        request=PlannerRequest(message='核对原话',target_agents=['general_agent','venue_agent'],history=[],summary='',
            current_time='2026-12-20T00:00:00Z',memory_observations=observations)
        assert request.memory_observations[-1].source.messages[0].content=='问题0'
        assert not requests[0]['observations'] and requests[1]['observations'][0]['items']
        assert requests[2]['observations'][-1]['source']['messages'][0]['content']=='问题0'
    finally: await transport.close()


async def test_latest_source_observation_replaces_optional_history_at_answer_boundary(source_case):
    from app.services.memory import MemoryService
    from app.schemas.memory import MemorySourceArgs
    cfg,db,chat,repo,ctx,prepared,search,matched,old,embedding=source_case
    source=await search.read_source(ctx,'general_agent',MemorySourceArgs(memory_id=matched.items[0].memory_id),prepared,[matched])
    memory=MemoryService(chat,None,None,cfg)
    rows=(('user','旧问题'+'x'*6500,6,'old'),('assistant','较近回答',7,'old'))
    prepared=PreparedMemory(0,'',rows,memory_policy='three_level_v1')
    messages=await memory.build('u',ctx.conversation_id,'当前问题',ctx.run_id,prepared=prepared)
    attached=memory.attach_recall(messages,[matched,source],history=prepared.rows)
    assert memory.counter.count_messages(attached)<=cfg.input_budget
    assert rows[0][1] not in [m['content'] for m in attached]
    assert attached[-1]['content']=='当前问题'
    assert any('read_source' in m['content'] and '问题0' in m['content'] for m in attached)
    assert rows==prepared.rows


async def test_chat_stream_delivers_source_only_after_model_read_and_restores_safe_activity(tmp_path):
    import json,httpx
    from app.main import create_app
    from test_memory_repository import memory_settings
    from test_migrations import migrate
    from test_auto_chat import Model,events
    url=f'sqlite+aiosqlite:///{tmp_path / "source-api.db"}'
    migrate(url,'upgrade','head')
    cfg=memory_settings(mysql_url=url)
    class Recall:
        async def decide(self,request):
            if not request.observations: return dict(kind='search',arguments={'query':'我当时怎么说的？'})
            if not any(getattr(r,'operation',None)=='read_source' for r in request.observations):
                return dict(kind='read_source',arguments={'memory_id':request.observations[0].items[0].memory_id})
            return dict(kind='continue')
    model=Model();prompts=[];stream=model.stream
    async def capture(messages):
        prompts.append(messages)
        async for chunk in stream(messages): yield chunk
    model.stream=capture
    embedding,vector=Embedding(),Vector()
    app=create_app(cfg,llm=model,memory_extraction=Extraction(),memory_embedding=embedding,memory_vector=vector,memory_recall=Recall())
    async with app.router.lifespan_context(app):
        old=await seed(app.state.repo,user='demo-user')
        assert (await app.state.memory_compaction.process_one(old)).status=='committed'
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            cid=(await client.post('/api/v1/conversations',json={})).json()['data']['conversation_id']
            response=await client.post('/api/v1/chat/stream',json=dict(conversation_id=cid,client_request_id=str(uuid4()),message='我当时具体怎么说的？'))
            records=events(response)
            assert records[-1]['type']=='done',records
            block=next(m['content'] for m in prompts[-1] if '主动检索的私人历史资料' in m['content'])
            assert '问题0' in block and 'read_source' in block
            assert sum(m['content']=='我当时具体怎么说的？' for m in prompts[-1])==1
            activity=next(r['memory_activity'] for r in records if r['type']=='memory_status' and r['memory_activity']['operation']=='read_source')
            assert activity['status']=='succeeded' and activity['result_count']==5
            assert '问题0' not in json.dumps(activity,ensure_ascii=False)
            before=len(embedding.texts)
            snapshot=(await client.get('/api/v1/chat/runs/'+records[0]['run_id'])).json()['data']
            history=(await client.get('/api/v1/conversations/'+cid+'/messages')).json()['data']
            assert any(a['operation']=='read_source' for a in snapshot['assistant_message']['memory_activity'])
            assert any(a['operation']=='read_source' for m in history['items'] for a in m.get('memory_activity',[]))
            assert len(embedding.texts)==before


async def test_m1_planner_keeps_source_read_when_optional_history_exceeds_budget(source_case):
    from app.services.planner import PlannerService
    from app.schemas.memory import MemorySourceArgs
    from test_planner import Model,route,context
    cfg,db,chat,repo,ctx,prepared,search,matched,old,embedding=source_case
    source=await search.read_source(ctx,'general_agent',MemorySourceArgs(memory_id=matched.items[0].memory_id),prepared,[matched])
    class Memory:
        async def recall(self,*args): return [matched,source]
    class PlannerModel(Model):
        async def plan_tasks(self,request):
            assert request.history==[]
            assert request.memory_observations[-1].source.messages[0].content=='问题0'
            return await super().plan_tasks(request)
    service=PlannerService(PlannerModel(),cfg);service.memory=Memory()
    snapshot=PreparedMemory(0,'',(('user','x'*5900,6,'old'),),memory_policy='three_level_v1')
    result=await service.plan(context(),route(),snapshot)
    assert result.decision=='execute' and len(snapshot.rows)==1


async def test_structured_react_model_prunes_history_preserving_latest_source_and_schema(source_case):
    import json,httpx
    from app.adapters.agent_runtime import StructuredAgentModel
    from app.adapters.llm import OpenAIModel
    from app.schemas.agent_runtime import AgentActionRequest,TaskAssignment
    from app.schemas.memory import MemorySourceArgs
    from test_llm import completion
    cfg,db,chat,repo,ctx,prepared,search,matched,old,embedding=source_case
    source=await search.read_source(ctx,'general_agent',MemorySourceArgs(memory_id=matched.items[0].memory_id),prepared,[matched])
    cfg=cfg.model_copy(update={'runtime_input_max_tokens':8000})
    seen=[]
    def handler(request):
        payload=json.loads(json.loads(request.content)['messages'][1]['content'])['request'];seen.append(payload)
        assert payload['history']==[] and payload['message']=='核对原话'
        assert payload['memory_observations'][-1]['source']['messages'][0]['content']=='问题0'
        return httpx.Response(200,json=completion(json.dumps(dict(kind='finish',proposed_outcome='answered',answer='ok')),'stop'))
    transport=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assignment=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='general_agent',purpose='answer',objective='核对',request_excerpt='核对')
    request=AgentActionRequest(assignment=assignment,message='核对原话',summary='',history=[dict(role='user',content='x'*10000)],observations=[],
        allowed_tools=[],step_no=3,step_limit=4,memory_observations=[matched,source],memory_search_enabled=True)
    try:
        result=await StructuredAgentModel(transport).propose_action(request)
        assert result.kind=='finish' and len(request.history)==1 and len(seen)==1
    finally: await transport.close()


async def test_business_final_answer_retains_source_read_before_optional_old_history(source_case):
    import json
    from app.schemas.memory import MemorySourceArgs
    from test_agent import setup,request_bytes
    cfg,db,chat,repo,ctx,prepared,search,matched,old,embedding=source_case
    source=await search.read_source(ctx,'general_agent',MemorySourceArgs(memory_id=matched.items[0].memory_id),prepared,[matched])
    agent,model,_=setup([])
    history=dict(role='user',content='旧业务对话'+'x'*7000)
    current=dict(role='user',content='核对当时原话')
    recalled=dict(role='user',content='主动检索的私人历史资料（'+json.dumps(source.model_dump(),ensure_ascii=False))
    messages=[dict(role='system',content='规则'),history,current,recalled,dict(role='system',content='只回答，不调用工具')]
    assert request_bytes(messages,[])>agent.settings.input_budget
    chunks=[chunk async for chunk in agent._answer(messages,[[history]],current)]
    assert chunks
    assert recalled in model.answers[0] and history not in model.answers[0]
    assert current in model.answers[0] and request_bytes(model.answers[0],[])<=agent.settings.input_budget
