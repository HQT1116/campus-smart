"""Real SDK, domain handlers and SQL in mixed academic/business chat runs."""
import json
from contextlib import AsyncExitStack
from uuid import uuid4
import httpx
import pytest
from app.core.config import Settings
from app.core.errors import AppError
from app.main import create_app
from app.models.chat import Base
from mcp_helpers import TicketRedis,server_lifespan
from test_auto_chat import Model as ChatModel,events
from test_papers import ATOM
from test_paper_service import Cache

QUESTION='预览 other 类型 20.25 元、2099-12-31 到期的账单，并检索 retrieval 论文'


class Classifier:
    async def classify_intent(self,messages):
        return dict(scores=dict(general=.01,knowledge=.01,venue=.01,billing=.99,academic=.99),needs_clarification=False)


class Model(ChatModel):
    async def decide_tools(self,messages,definitions):
        if any(m['role']=='tool' for m in messages): return {'calls':[]}
        return {'calls':[dict(id='preview',name='preview_bill',arguments=dict(bill_type='other',amount=20.25,due_date='2099-12-31'))]}

    async def academic_action(self,request):
        if not request.observations:return dict(kind='academic_tool',name='search_papers',arguments={'query':'retrieval'})
        source=request.observations[0].source_ids[0]
        return dict(kind='finish',answer_status='answered',answer='依据摘要，论文使用检索 ['+source+']。',cited_source_ids=[source])

    async def propose_action(self,request):
        if not request.observations:return dict(kind='tool',name='preview_bill',arguments=request.assignment.resolved_inputs)
        return dict(kind='finish',proposed_outcome='pending_confirmation',answer='已保存模拟账单预览，等待确认。',
            selected_output_ids=['o1'],claim_evidence=[],unresolved_items=[])

    async def plan_tasks(self,request):
        return dict(raw_json=json.dumps(dict(schema_version=1,decision='execute',reason_code='independent_tasks',tasks=[
            dict(intent=intent,agent_id=intent+'_agent',request_excerpt=QUESTION if intent=='billing' else '检索 retrieval 论文',objective='预览账单' if intent=='billing' else '检索论文',depends_on=[])
            for intent in ('billing','academic')])))

    async def decide_loop(self,request):
        state=request.state;first=not state.rounds
        assessments=[]
        for goal in state.goals:
            tasks=[t for t in state.tasks if goal.goal_id in t.assignment.goal_ids]
            completed=[t for t in tasks if t.status=='completed']
            assessments.append(dict(goal_id=goal.goal_id,status='pending' if first else
                'awaiting_confirmation' if goal.intent=='billing' else 'satisfied' if completed else 'unable_to_complete',
                supporting_task_ids=[t.assignment.task_id for t in tasks],
                evidence_refs=[e for t in completed for e in t.report.evidence_refs]))
        bindings=[dict(kind='literal',target_field=k,value=v,source_ref=dict(kind='message_excerpt',excerpt=QUESTION))
            for k,v in dict(bill_type='other',amount=20.25,due_date='2099-12-31').items()]
        return dict(decision='continue' if first else 'awaiting_confirmation',reason_code='initial_plan' if first else 'user_confirmation_required',
            proposed_goals=[dict(goal_id=g.goal_id,intent=g.intent,request_excerpt=QUESTION,objective=QUESTION,
                completion_criteria=[dict(kind='preview_ready' if g.intent=='billing' else 'evidence_available',
                    output_type='business_preview' if g.intent=='billing' else 'paper_evidence')]) for g in state.goals] if first else [],
            goal_assessments=assessments,next_tasks=[dict(goal_ids=[g.goal_id],agent_id=g.intent+'_agent',
                purpose='prepare_bill' if g.intent=='billing' else 'research_papers',objective='预览账单' if g.intent=='billing' else '检索论文',request_excerpt=QUESTION if g.intent=='billing' else '检索 retrieval 论文',
                search_query='retrieval' if g.intent=='academic' else None,input_bindings=bindings if g.intent=='billing' else [])
                for g in state.goals] if first else [])

    async def compose_answer(self,request): raise AppError('MODEL_UNAVAILABLE','fake',503)


@pytest.mark.parametrize('loop',[False,True])
@pytest.mark.parametrize('upstream_failed',[False,True])
async def test_mixed_academic_business_protocol_audit_and_get_recovery(tmp_path,monkeypatch,loop,upstream_failed):
    from app.adapters.mcp_context import McpInvocationStore
    from app.adapters.mcp_client import McpClientAdapter
    from app.adapters.arxiv import ArxivProvider
    from app.mcp_servers.academic import create_server as academic_server
    from app.mcp_servers.billing import create_server as billing_server
    from app.services.papers import PaperService
    from app.services.tool_gateway import ToolGateway
    settings=Settings(_env_file=None,mysql_url=f'sqlite+aiosqlite:///{tmp_path / "mixed.db"}',
        intent_enabled=True,agent_enabled=True,multi_agent_enabled=True,planner_loop_enabled=loop,
        chat_total_timeout_seconds=300,run_lease_seconds=330,llm_model='fake',tool_timeout_seconds=10,
        mcp_billing_service_token='billing-test',mcp_academic_service_token='academic-test').model_copy(
            update={'mcp_enabled':True,'academic_enabled':True})
    store=McpInvocationStore(TicketRedis());servers={}; upstream=[]
    async def router(scope,receive,send):await servers[scope['server'][1]](scope,receive,send)
    def build(cfg,audit):return ToolGateway(McpClientAdapter(cfg,transport=httpx.ASGITransport(app=router)),store,audit,cfg)
    monkeypatch.setattr('app.bootstrap.mcp.build_gateway',build)
    model=Model();app=create_app(settings,llm=model,intent_classifier=Classifier(),action_model=model,planner_model=model,planner_loop_model=model)
    async with app.state.database.engine.begin() as connection:await connection.run_sync(Base.metadata.create_all)
    async def handler(request):
        upstream.append(1)
        return httpx.Response(503) if upstream_failed else httpx.Response(200,content=ATOM)
    provider=ArxivProvider(transport=httpx.MockTransport(handler))
    servers[8104]=academic_server(settings,store,PaperService(provider,Cache(),settings))
    servers[8102]=billing_server(settings,store,app.state.tool_repo,app.state.business,app.state.workflow)
    async with AsyncExitStack() as stack:
        for server in servers.values():await stack.enter_async_context(server_lifespan(server))
        await stack.enter_async_context(app.router.lifespan_context(app))
        client=await stack.enter_async_context(httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test'))
        cid=(await client.post('/api/v1/conversations',json={})).json()['data']['conversation_id']
        rows=events(await client.post('/api/v1/chat/stream',json=dict(conversation_id=cid,client_request_id=str(uuid4()),message=QUESTION,answer_mode='auto')))
        (tmp_path/'events.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
        assert rows[-1]['type']=='done',json.dumps([r for r in rows if r['type']=='error'],ensure_ascii=True)
        metadata=rows[-1]['metadata'];state=metadata['state']
        assert metadata['execution_kind']==('planner_loop' if loop else 'independent_parallel')
        assert len(state['final_answer']['preview_ids'] if loop else state['preview_ids'])==1
        tasks=state['tasks'] if loop else state['orchestration']['tasks']
        assert len([t for t in tasks if t['status']=='failed'])==int(upstream_failed),[r for r in rows if r['type'] in ('error','task_error')]
        if loop and not upstream_failed:assert any(e['kind']=='paper' and e['paper']['version']==3 for e in state['evidence'])
        if not loop and upstream_failed:assert state['orchestration']['aggregate_status']=='partial_success'
        before=len(upstream);settings.academic_enabled=False
        snapshot=(await client.get('/api/v1/chat/runs/'+rows[0]['run_id'])).json()['data']
        history=(await client.get('/api/v1/conversations/'+cid+'/messages')).json()['data']['items']
        assert snapshot['assistant_message']['metadata']==history[-1]['metadata']==metadata
        assert len(upstream)==before==(2 if upstream_failed else 1)
        audit=snapshot['assistant_message']['tool_calls']
        assert len(audit)==2 and {t['tool_name'] for t in audit}=={'preview_bill','search_papers'}
        assert all(t['status']!='running' and t['task_id'] for t in audit)
        assert (await client.get('/api/v1/bills')).json()['data']==[]
        assert (await client.get('/api/v1/chat/runs/'+rows[0]['run_id'],headers={'X-Demo-User-Id':'other'})).status_code==404
    await provider.close()
