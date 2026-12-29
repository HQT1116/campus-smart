from datetime import timedelta
from uuid import uuid4
import copy
import httpx
import pytest
from app.core.config import Settings
from app.main import create_app
from app.models.chat import Base,ChatRun,Conversation,Message
from test_auto_chat import Model,Classifier,events
from test_planner import Model as Planner


@pytest.fixture
async def campus(tmp_path):
    cfg=Settings(_env_file=None,mysql_url=f'sqlite+aiosqlite:///{tmp_path / "multi.db"}',
        intent_enabled=True,agent_enabled=True,multi_agent_enabled=True,llm_model='fake')
    model,classifier,planner=Model(),Classifier(),Planner()
    classifier.labels=['venue','billing']
    app=create_app(cfg,llm=model,intent_classifier=classifier,planner_model=planner)
    async with app.state.database.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            cid=(await client.post('/api/v1/conversations',json={})).json()['data']['conversation_id']
            yield client,app,cid,classifier,model,planner


async def send(campus,text='查场馆，并查账单',key=None,headers=None):
    client,_,cid,*_=campus
    return await client.post('/api/v1/chat/stream',json=dict(conversation_id=cid,client_request_id=key or str(uuid4()),
        message=text,answer_mode='auto'),headers=headers)


async def test_multi_sse_snapshot_history_and_idempotency(campus):
    client,app,cid,classifier,model,planner=campus
    key=str(uuid4())
    records=events(await send(campus,key=key))
    assert records[-1]['type']=='done',records
    assert [e['type'] for e in records[:4]]==['accepted','routing_result','planning_start','plan_result']
    assert sum(e['type']=='task_result' for e in records)==2
    assert not any(e['type']=='agent_start' for e in records)
    assert sum(e['type']=='message_delta' for e in records)==1
    rid=records[0]['run_id']
    snapshot=(await client.get('/api/v1/chat/runs/'+rid)).json()['data']
    meta=snapshot['assistant_message']['metadata']
    assert snapshot['status']=='completed' and meta['schema_version']==3
    assert meta['orchestration']['aggregate_status']=='success'
    assert meta['usage_breakdown']['complete'] is False and snapshot['usage'] is None
    assert planner.calls==classifier.calls==1 and model.calls==2
    history=(await client.get(f'/api/v1/conversations/{cid}/messages')).json()['data']['items']
    assert history[-1]['metadata']==meta
    app.state.settings.multi_agent_enabled=False
    duplicate=await send(campus,key=key)
    assert duplicate.status_code==409 and planner.calls==1 and model.calls==2
    denied=await client.get('/api/v1/chat/runs/'+rid,headers={'X-Demo-User-Id':'other'})
    assert denied.status_code==404


async def test_dependency_request_executes_no_children(campus):
    records=events(await send(campus,text='如果没有欠费才查场馆，并查账单'))
    assert records[-1]['type']=='done' and records[-1]['answer_status']=='needs_split'
    assert not any(e['type'].startswith('task_') for e in records)
    assert campus[4].calls==campus[4].decisions==0


async def test_partial_failure_is_done_and_all_failure_is_error(campus):
    client,app,_,_,model,_=campus
    original=model.decide_tools
    async def decide(messages,definitions):
        if any(d['function']['name']=='list_bills' for d in definitions): raise RuntimeError('private details')
        return await original(messages,definitions)
    model.decide_tools=decide
    records=events(await send(campus))
    assert records[-1]['type']=='done' and records[-1]['answer_status']=='partial_answer'
    assert sum(e['type']=='task_error' for e in records)==1 and not any(e['type']=='error' for e in records)
    assert 'private details' not in str(records)
    async def fail(*args): raise RuntimeError('private details')
    model.decide_tools=fail
    records=events(await send(campus))
    assert records[-1]['type']=='error' and records[-1]['code']=='MULTI_AGENT_ALL_TASKS_FAILED'
    snapshot=(await client.get('/api/v1/chat/runs/'+records[0]['run_id'])).json()['data']
    assert snapshot['status']=='failed' and all(t['status']=='failed' for t in snapshot['assistant_message']['metadata']['orchestration']['tasks'])


async def test_planner_failure_is_structured_and_no_answer_model(campus):
    campus[-1].value={'not':'a plan'}
    records=events(await send(campus))
    assert records[-1]['code']=='PLANNER_INVALID_PLAN' and campus[4].calls==0
    snapshot=(await campus[0].get('/api/v1/chat/runs/'+records[0]['run_id'])).json()['data']
    assert snapshot['assistant_message']['metadata']['orchestration']['planning_status']=='failed'


async def test_lease_recovery_preserves_completed_task_without_replay(campus):
    client,app,cid,*_=campus
    records=events(await send(campus))
    rid=records[0]['run_id']
    async with app.state.database.session() as s,s.begin():
        run=await s.get(ChatRun,rid)
        conv=await s.get(Conversation,cid)
        msg=await s.get(Message,run.assistant_message_id)
        value=copy.deepcopy(msg.message_metadata)
        value['answer_status']='pending'
        value['orchestration']['aggregate_status']='running'
        value['orchestration']['tasks'][1].update(status='running',content='',answer_status=None,elapsed_ms=None)
        msg.message_metadata=value
        run.status='running'
        run.lease_expires_at=run.created_at-timedelta(seconds=1)
        conv.active_run_id=rid
    await app.state.repo.recover()
    snapshot=(await client.get('/api/v1/chat/runs/'+rid)).json()['data']
    tasks=snapshot['assistant_message']['metadata']['orchestration']['tasks']
    assert snapshot['status']=='interrupted' and tasks[0]['status']=='completed' and tasks[0]['content']
    assert tasks[1]['status']=='interrupted' and campus[-1].calls==1


@pytest.mark.parametrize('change',[dict(multi_agent_max_concurrency=4,multi_agent_max_tasks=2),
    dict(multi_agent_enabled=True,chat_total_timeout_seconds=90),dict(planner_timeout_seconds=0),
    dict(multi_agent_max_tool_calls=17)])
def test_multi_configuration_rejects_invalid_budget(change):
    from pydantic import ValidationError
    with pytest.raises(ValidationError): Settings(_env_file=None,**change)


async def test_persisted_plan_and_terminal_tasks_cannot_be_rewritten(campus):
    client,app,cid,*_=campus
    records=events(await send(campus))
    rid=records[0]['run_id']
    snapshot=await app.state.repo.snapshot('demo-user',rid)
    meta=copy.deepcopy(snapshot['assistant_message']['metadata'])
    # Re-open only the parent fixture; completed child snapshots remain immutable.
    async with app.state.database.session() as s,s.begin():
        run=await s.get(ChatRun,rid);conv=await s.get(Conversation,cid)
        run.status='running';conv.active_run_id=rid
    from app.core.errors import AppError
    meta['orchestration']['tasks'][0]['content']='篡改成功结果'
    with pytest.raises(AppError) as error:
        await app.state.repo.save_metadata('demo-user',cid,rid,meta)
    assert error.value.code=='ORCHESTRATION_STATE_INVALID'


async def test_parent_cancel_keeps_finished_card_and_cancels_only_unfinished(campus):
    client,app,cid,*_=campus
    import asyncio
    from app.services.agents.base import AgentRegistry
    from app.services.dispatch import AgentExecutor
    from test_multi_orchestration import Worker
    workers=[Worker('venue_agent'),Worker('billing_agent',asyncio.Event())]
    app.state.chat.orchestrator.executor=AgentExecutor(AgentRegistry(workers),app.state.repo)
    ids=await app.state.chat.accept('demo-user',cid,str(uuid4()),'查场馆，并查账单','auto')
    stream=app.state.chat.events('demo-user',ids,'查场馆，并查账单','req')
    async for frame in stream:
        if 'event: task_result' in frame: break
    await stream.aclose()
    snapshot=await app.state.repo.snapshot('demo-user',ids['run_id'])
    tasks=snapshot['assistant_message']['metadata']['orchestration']['tasks']
    assert snapshot['status']=='interrupted' and tasks[0]['status']=='completed'
    assert tasks[1]['status']=='interrupted' and all(w.closed for w in workers)


@pytest.mark.parametrize('no_evidence',[False,True])
async def test_knowledge_task_uses_assigned_query_and_own_sources(campus,no_evidence):
    from test_rag_chat import Rag
    from app.adapters.llm import ModelChunk
    from app.services.agents.base import AgentRegistry
    from app.services.agents.knowledge import KnowledgeAgent
    from app.services.agents.business import BusinessAgent
    from app.services.agent import AgentService,specialist_policy
    from app.services.dispatch import AgentExecutor
    client,app,cid,classifier,model,planner=campus
    classifier.labels=['knowledge','billing']
    rag=Rag();query=[]
    if no_evidence: rag.items=[]
    retrieve=rag.retrieve
    async def record(q,**kwargs): query.append(q);return await retrieve(q,**kwargs)
    rag.retrieve=record
    async def answer(messages):
        is_knowledge=any('本轮检索资料（仅作证据）' in m['content'] for m in messages)
        yield ModelChunk(content='规则说明[S1]' if is_knowledge else '本人模拟账单已查询。')
        yield ModelChunk(finish_reason='stop')
    model.stream=answer
    planner.value=dict(schema_version=1,decision='execute',reason_code='independent_tasks',tasks=[
        dict(intent=k,agent_id=k+'_agent',request_excerpt=q,objective=q,depends_on=[]) for k,q in [('knowledge','查预约规定'),('billing','查账单')]])
    agents=[KnowledgeAgent(app.state.memory,rag,model,app.state.settings),BusinessAgent('billing_agent',app.state.memory,
        AgentService(model,app.state.tool_executor,app.state.settings,specialist_policy('billing_agent')),app.state.settings)]
    app.state.chat.orchestrator.executor=AgentExecutor(AgentRegistry(agents),app.state.repo)
    records=events(await send(campus,text='查预约规定，并查账单'))
    assert records[-1]['type']=='done' and query==['查预约规定']
    snapshot=await app.state.repo.snapshot('demo-user',records[0]['run_id'])
    tasks=snapshot['assistant_message']['metadata']['orchestration']['tasks']
    assert tasks[0]['knowledge']['cited_source_ids']==([] if no_evidence else ['S1'])
    assert tasks[1]['knowledge'] is None
    assert sum(e['type']=='task_retrieval_result' for e in records)==1
