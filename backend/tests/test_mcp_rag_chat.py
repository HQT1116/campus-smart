"""Official MCP retrieval through every chat path and SQL recovery."""
from contextlib import AsyncExitStack
import json
from uuid import uuid4
import httpx
import pytest
from app.adapters.llm import ModelChunk
from app.core.config import Settings
from app.core.errors import AppError
from app.main import create_app
from app.models.chat import Base
from mcp_helpers import TicketRedis,server_lifespan
from test_auto_chat import events
from test_academic_mixed import Model as BusinessModel,QUESTION
from test_mcp_knowledge import Rag


class Model(BusinessModel):
    async def stream(self,messages):
        yield ModelChunk(content='已保存模拟账单预览，等待确认。' if any(m['role']=='tool' for m in messages) else '每天可以预约一次。[S1]')
        yield ModelChunk(finish_reason='stop')

    async def plan_tasks(self,request):
        return dict(raw_json=json.dumps(dict(schema_version=1,decision='execute',reason_code='independent_tasks',tasks=[
            dict(intent=intent,agent_id=intent+'_agent',request_excerpt=QUESTION if intent=='billing' else '查询预约规则',
                objective='预览账单' if intent=='billing' else '查询预约规则',depends_on=[]) for intent in ('knowledge','billing')])))

    async def propose_action(self,request):
        if request.assignment.agent_id!='knowledge_agent': return await super().propose_action(request)
        if not request.observations: return dict(kind='retrieve',query='预约规则')
        refs=request.observations[-1].evidence_refs
        return dict(kind='finish',proposed_outcome='answered' if refs else 'insufficient_evidence',
            answer=f'每天可以预约一次。[{refs[0].upper()}]' if refs else '现有资料不足。',selected_output_ids=['o1'] if refs else [],
            claim_evidence=[dict(text='每天可以预约一次',evidence_refs=refs)] if refs else [],
            unresolved_items=[] if refs else [dict(code='evidence_gap',goal_id=request.assignment.goal_ids[0],message='资料不足')])

    async def decide_loop(self,request):
        first=not request.state.rounds
        goals=request.state.goals;tasks=request.state.tasks
        return dict(decision='continue' if first else 'awaiting_confirmation',
            reason_code='initial_plan' if first else 'user_confirmation_required',
            proposed_goals=[dict(goal_id=g.goal_id,intent=g.intent,request_excerpt='查询',objective='查询',
                completion_criteria=[dict(kind='preview_ready' if g.intent=='billing' else 'evidence_available',
                    output_type='business_preview' if g.intent=='billing' else 'knowledge_evidence')]) for g in goals] if first else [],
            goal_assessments=[dict(goal_id=g.goal_id,status='pending' if first else 'awaiting_confirmation' if g.intent=='billing' else
                'satisfied' if any(t.report and t.report.outcome=='answered' for t in tasks if g.goal_id in t.assignment.goal_ids) else 'unable_to_complete',
                supporting_task_ids=[t.assignment.task_id for t in tasks if g.goal_id in t.assignment.goal_ids],
                evidence_refs=[e for t in tasks if g.goal_id in t.assignment.goal_ids and t.report for e in t.report.evidence_refs]) for g in goals],
            next_tasks=[dict(goal_ids=[g.goal_id],agent_id=g.intent+'_agent',purpose='prepare_bill' if g.intent=='billing' else 'retrieve_evidence',
                objective='预览账单' if g.intent=='billing' else '查询预约规则',request_excerpt=QUESTION if g.intent=='billing' else '查询预约规则',
                search_query='预约规则' if g.intent=='knowledge' else None,
                input_bindings=[dict(kind='literal',target_field=k,value=v,source_ref=dict(kind='message_excerpt',excerpt=QUESTION))
                    for k,v in dict(bill_type='other',amount=20.25,due_date='2099-12-31').items()] if g.intent=='billing' else []) for g in goals] if first else [])


@pytest.mark.parametrize('path',['explicit','single','m1','m2a'])
@pytest.mark.parametrize('outcome',['matched','empty','failed','review_failed'])
async def test_mcp_retrieval_sse_history_and_partial_failure(tmp_path,monkeypatch,path,outcome):
    if outcome=='review_failed' and path!='m2a':
        pytest.skip('review only applies to planner loop')
    from app.adapters.mcp_context import McpInvocationStore
    from app.adapters.mcp_client import McpClientAdapter
    from app.services.tool_gateway import ToolGateway
    from app.mcp_servers.knowledge import create_server
    from app.mcp_servers.billing import create_server as billing_server
    multi=path in ('m1','m2a')
    class Classifier:
        async def classify_intent(self,messages):
            return dict(scores=dict(general=.01,knowledge=.99,venue=.01,billing=.99 if multi else .01,academic=.01),needs_clarification=False)
    class DomainRag(Rag):
        async def retrieve(self,*args,**kwargs):
            result=await super().retrieve(*args,**kwargs)
            if outcome=='failed': raise AppError('EMBEDDING_TIMEOUT','测试上游超时',503)
            if outcome=='empty': result.update(items=[],sources=[],status='no_evidence')
            return result
    cfg=Settings(_env_file=None,mysql_url=f'sqlite+aiosqlite:///{tmp_path / "rag.db"}',
        intent_enabled=True,agent_enabled=True,multi_agent_enabled=multi,planner_loop_enabled=path=='m2a',
        chat_total_timeout_seconds=300,run_lease_seconds=330,
        llm_model='fake',mcp_knowledge_service_token='knowledge-test',mcp_billing_service_token='billing-test',
        rag_rewrite_enabled=True).model_copy(update={'mcp_enabled':True,'academic_enabled':True,'rag_enabled':True})
    store=McpInvocationStore(TicketRedis());servers={}
    async def router(scope,receive,send): await servers[scope['server'][1]](scope,receive,send)
    def build(settings,audit): return ToolGateway(McpClientAdapter(settings,transport=httpx.ASGITransport(app=router)),store,audit,settings)
    monkeypatch.setattr('app.bootstrap.mcp.build_gateway',build)
    model=Model()
    reviews=[]
    if outcome=='review_failed':
        original=model.decide_loop
        async def failed_review(request):
            if request.state.tasks:
                reviews.append(1)
                raise TimeoutError()
            return await original(request)
        model.decide_loop=failed_review
    app=create_app(cfg,llm=model,intent_classifier=Classifier(),action_model=model,planner_model=model,planner_loop_model=model)
    async with app.state.database.engine.begin() as connection: await connection.run_sync(Base.metadata.create_all)
    rag=DomainRag()
    servers[8103]=create_server(cfg,store,app.state.tool_repo,rag)
    servers[8102]=billing_server(cfg,store,app.state.tool_repo,app.state.business,app.state.workflow)
    async with AsyncExitStack() as stack:
        for server in servers.values(): await stack.enter_async_context(server_lifespan(server))
        await stack.enter_async_context(app.router.lifespan_context(app))
        client=await stack.enter_async_context(httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test'))
        cid=(await client.post('/api/v1/conversations',json={})).json()['data']['conversation_id']
        rows=events(await client.post('/api/v1/chat/stream',json=dict(conversation_id=cid,client_request_id=str(uuid4()),
            message=QUESTION+'，并查询预约规则' if multi else '查询预约规则',answer_mode='knowledge' if path=='explicit' else 'auto')))
        expected_attempts=2 if outcome=='failed' else 1
        assert len(rag.calls)==expected_attempts,rows
        assert rows[-1]['type']=='done',[r for r in rows if r['type'] in ('error','task_error')]
        if not multi and outcome=='failed':
            assert '无法检索' in ''.join(r.get('content','') for r in rows if r['type']=='message_delta')
        snapshot=(await client.get('/api/v1/chat/runs/'+rows[0]['run_id'])).json()['data']
        history=(await client.get('/api/v1/conversations/'+cid+'/messages')).json()['data']['items']
        assert snapshot['assistant_message']['metadata']==history[-1]['metadata']
        assert len(rag.calls)==expected_attempts
        if multi:
            state=snapshot['assistant_message']['metadata']['state']
            assert len(state['final_answer']['preview_ids'] if path=='m2a' else state['preview_ids'])==1
            tasks=state['tasks'] if path=='m2a' else state['orchestration']['tasks']
            knowledge_task=next(t for t in tasks if (t['assignment']['agent_id'] if path=='m2a' else t['agent_id'])=='knowledge_agent')
            report=knowledge_task['report'] if path=='m2a' else knowledge_task
            assert report['outcome' if path=='m2a' else 'answer_status']==('answered' if outcome in ('matched','review_failed') else 'insufficient_evidence')
            if outcome=='review_failed':
                assert len(reviews)==2 and state['termination']['error']['code']=='PLANNER_REVIEW_TIMEOUT'
                assert '复评' in state['final_answer']['content'] and '每天可以预约一次' in state['final_answer']['content']
                assert state['goals'][0]['assessment']['status']=='satisfied'
        if outcome=='empty': assert '每天可以预约一次' not in snapshot['assistant_message']['content']
        assert (await client.get('/api/v1/bills')).json()['data']==[]
        assert (await client.get('/api/v1/chat/runs/'+rows[0]['run_id'],headers={'X-Demo-User-Id':'other'})).status_code==404
