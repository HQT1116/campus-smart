"""Real model HTTP adapter, orchestration, SQL tools and ASGI SSE; no network."""
import json
import asyncio
from uuid import uuid4
import httpx
import pytest
from app.adapters.llm import OpenAIModel
from app.core.config import Settings
from app.main import create_app
from test_migrations import migrate
from test_llm import completion
from test_auto_chat import events


@pytest.fixture
async def loop_campus(tmp_path):
    url=f'sqlite+aiosqlite:///{tmp_path / "loop.db"}'
    migrate(url,'upgrade','head')
    cfg=Settings(_env_file=None,mysql_url=url,intent_enabled=True,multi_agent_enabled=True,agent_enabled=True,
        planner_loop_enabled=True,chat_total_timeout_seconds=300,run_lease_seconds=330,
        llm_base_url='https://model.invalid/v1',llm_api_key='fake',llm_model='test')
    state={'decide':0,'compose':0,'actions':[],'bad_compose':False,'fail_billing':False,'fail_preview_answer':False}
    question='查询 gym-a 2099-12-20 18:00-19:00 是否可用，如果可用则预览预约，并查我的账单'
    def handler(request):
        body=json.loads(request.content)
        system=body['messages'][0]['content']
        if 'JSON Schema:' not in system:
            value=dict(scores=dict(general=.01,knowledge=.01,venue=.95,billing=.95),needs_clarification=False)
        else:
            payload=json.loads(body['messages'][1]['content'])['request']
            if '现在根据冻结' in system:
                state['compose']+=1
                if state['bad_compose']: return httpx.Response(503,json={'error':{'message':'hidden'}})
                m=payload['state']
                value=dict(sections=[dict(goal_ids=[g['goal_id']],text='请核对模拟查询结果与待确认预览。',
                    task_refs=[t['assignment']['task_id'] for t in m['tasks'] if g['goal_id'] in t['assignment']['goal_ids'] and t['status']=='completed'],
                    evidence_refs=[e['evidence_id'] for e in m['evidence'] if any(t['assignment']['task_id']==e['task_id'] and t['status']=='completed' and g['goal_id'] in t['assignment']['goal_ids'] for t in m['tasks'])]) for g in m['goals']],user_requests=[])
            elif '你负责规划' in system:
                state['decide']+=1
                m=payload['state']
                stage=state['decide']
                assessments=[]
                for g in m['goals']:
                    reports=[t for t in m['tasks'] if t['report'] and g['goal_id'] in t['assignment']['goal_ids']]
                    status='pending' if stage==1 or (stage==2 and g['goal_id']=='g1') else 'awaiting_confirmation' if g['goal_id']=='g1' else 'satisfied'
                    if state['fail_billing'] and g['goal_id']=='g2' and stage>1: status='unable_to_complete'
                    assessments.append(dict(goal_id=g['goal_id'],status=status,supporting_task_ids=[t['assignment']['task_id'] for t in reports],
                        evidence_refs=[e for t in reports if t['status']=='completed' for e in t['report']['evidence_refs']],unresolved_item_refs=[]))
                tasks=[]
                if stage==1:
                    bindings=[dict(kind='literal',target_field=k,value=v,source_ref=dict(kind='message_excerpt',excerpt=question)) for k,v in
                        dict(venue_id='gym-a',date='2099-12-20',start_time='18:00',end_time='19:00').items()]
                    tasks=[dict(goal_ids=['g1'],agent_id='venue_agent',purpose='query_availability',objective='查询可用性',request_excerpt=question,input_bindings=bindings),
                           dict(goal_ids=['g2'],agent_id='billing_agent',purpose='query_bills',objective='查询账单',request_excerpt='查我的账单')]
                elif stage==2:
                    bindings=[dict(kind='output_ref',source_task_id='t1',output_id='o1',source_field=f,target_field=f) for f in ('venue_id','date','start_time','end_time')]
                    tasks=[dict(goal_ids=['g1'],agent_id='venue_agent',purpose='prepare_reservation',objective='准备预约预览',request_excerpt='如果可用则预览预约',
                        input_bindings=bindings,execution_condition=dict(kind='availability_is_true',source_task_id='t1',output_id='o1'))]
                value=dict(decision='continue' if tasks else 'awaiting_confirmation',reason_code='initial_plan' if stage==1 else 'dependent_task_ready' if tasks else 'user_confirmation_required',
                    proposed_goals=[dict(goal_id='g1',intent='venue',objective='按条件预览预约',request_excerpt=question,completion_criteria=[dict(kind='preview_ready',output_type='business_preview')]),
                        dict(goal_id='g2',intent='billing',objective='查询账单',request_excerpt='查我的账单',completion_criteria=[dict(kind='query_result_available',output_type='bill_summary')])] if stage==1 else [],
                    goal_assessments=assessments,next_tasks=tasks)
            else:
                task=payload['assignment']
                state['actions'].append((task['task_id'],payload['step_no']))
                if state['fail_preview_answer'] and task['purpose']=='prepare_reservation' and payload['observations']:
                    return httpx.Response(503,json={'error':{'message':'hidden'}})
                if state['fail_billing'] and task['agent_id']=='billing_agent': return httpx.Response(503,json={'error':{'message':'hidden'}})
                if not payload['observations']:
                    name={'query_availability':'check_availability','query_bills':'list_bills','prepare_reservation':'preview_reservation'}[task['purpose']]
                    fields=('venue_id','date') if name=='check_availability' else ('venue_id','date','start_time','end_time') if name=='preview_reservation' else ()
                    value=dict(kind='tool',name=name,arguments={f:task['resolved_inputs'][f] for f in fields})
                else:
                    observation=payload['observations'][-1]
                    refs=observation['evidence_refs']
                    value=dict(kind='finish',proposed_outcome='pending_confirmation' if task['purpose']=='prepare_reservation' else 'answered',
                        answer='模拟查询处理完成。'+''.join('[E'+e[1:]+']' for e in refs),
                        selected_output_ids=[o['output_id'] for o in observation['data']['outputs']],
                        claim_evidence=[dict(text='模拟查询结果',evidence_refs=refs)],unresolved_items=[])
        return httpx.Response(200,json=completion(json.dumps(value,ensure_ascii=False),'stop'))
    model=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    app=create_app(cfg,llm=model)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            cid=(await client.post('/api/v1/conversations',json={})).json()['data']['conversation_id']
            yield client,app,cid,state,question


@pytest.mark.parametrize('bad_compose',[False,True])
async def test_two_batches_real_tools_planner_merge_and_snapshot(loop_campus,bad_compose):
    client,app,cid,state,question=loop_campus
    state['bad_compose']=bad_compose
    records=events(await client.post('/api/v1/chat/stream',json=dict(conversation_id=cid,client_request_id=str(uuid4()),message=question,answer_mode='auto')))
    assert records[-1]['type']=='done',json.dumps([r for r in records if r['type'] in ('error','task_error')],ensure_ascii=True)
    metadata=records[-1]['metadata']
    assert metadata['schema_version']==4 and len(metadata['rounds'])==2
    assert metadata['termination']['resolved'] is False
    assert metadata['final_answer']['composition_status']==('deterministic_fallback' if bad_compose else 'model_generated')
    assert state['decide']==3 and state['compose']==1
    snapshot=(await client.get('/api/v1/chat/runs/'+records[0]['run_id'])).json()['data']
    assert snapshot['assistant_message']['metadata']==metadata
    assert len(snapshot['assistant_message']['tool_calls'])==3
    assert all(t['step_no']==1 for t in snapshot['assistant_message']['tool_calls'])
    assert len((await client.get('/api/v1/business/previews',params={'conversation_id':cid})).json()['data'])==1
    assert (await client.get('/api/v1/reservations')).json()['data']==[]
    assert (await client.get('/api/v1/bills')).json()['data']==[]
    before=(state['decide'],len(state['actions']))
    await client.get('/api/v1/chat/runs/'+records[0]['run_id'])
    assert before==(state['decide'],len(state['actions']))


async def test_review_timeout_after_preview_returns_saved_results_without_tool_replay(loop_campus):
    client,app,cid,state,question=loop_campus
    planner=app.state.chat.planner_loop.planner
    original=planner.model.decide_loop
    attempts=[]
    async def timeout_after_preview(request):
        if any(task.report and task.report.preview_ids for task in request.state.tasks):
            attempts.append(1)
            raise TimeoutError()
        return await original(request)
    planner.model.decide_loop=timeout_after_preview
    rows=events(await client.post('/api/v1/chat/stream',json=dict(conversation_id=cid,client_request_id=str(uuid4()),message=question,answer_mode='auto')))
    assert rows[-1]['type']=='done',[row for row in rows if row['type']=='error']
    final=rows[-1]['metadata']
    assert final['termination']['error']['code']=='PLANNER_REVIEW_TIMEOUT'
    assert final['final_answer']['composition_status']=='deterministic_fallback' and '复评' in final['final_answer']['content']
    assert len(attempts)==2 and state['compose']==0 and len(final['final_answer']['preview_ids'])==1
    snapshot=(await client.get('/api/v1/chat/runs/'+rows[0]['run_id'])).json()['data']
    assert snapshot['assistant_message']['metadata']==final
    assert len(snapshot['assistant_message']['tool_calls'])==3
    assert len((await client.get('/api/v1/business/previews',params={'conversation_id':cid})).json()['data'])==1
    assert (await client.get('/api/v1/reservations')).json()['data']==[]


@pytest.mark.parametrize('failure',['fail_billing','fail_preview_answer'])
async def test_partial_failure_keeps_successes_and_real_preview(loop_campus,failure):
    client,app,cid,state,question=loop_campus
    state[failure]=True
    records=events(await client.post('/api/v1/chat/stream',json=dict(conversation_id=cid,client_request_id=str(uuid4()),message=question,answer_mode='auto')))
    assert records[-1]['type']=='done',records[-1]
    m=records[-1]['metadata']
    assert any(t['status']=='failed' for t in m['tasks'])
    assert any(t['status']=='completed' for t in m['tasks'])
    assert len(m['final_answer']['preview_ids'])==1
    assert '未完成' in m['final_answer']['content'] or failure=='fail_preview_answer'
    assert (await client.get('/api/v1/reservations')).json()['data']==[]
    snapshot=(await client.get('/api/v1/chat/runs/'+records[0]['run_id'])).json()['data']
    assert snapshot['assistant_message']['metadata']==m


async def test_unknown_prepare_response_recovers_atomically_correlated_preview(loop_campus):
    client,app,cid,state,question=loop_campus
    original=app.state.workflow.prepare
    calls=[]
    async def lost_response(*args,**kwargs):
        calls.append(1)
        await original(*args,**kwargs)
        raise RuntimeError('response lost after commit')
    app.state.workflow.prepare=lost_response
    records=events(await client.post('/api/v1/chat/stream',json=dict(conversation_id=cid,client_request_id=str(uuid4()),message=question,answer_mode='auto')))
    assert records[-1]['type']=='done',records[-1]
    m=records[-1]['metadata']
    assert len(calls)==1 and len(m['final_answer']['preview_ids'])==1
    assert m['tasks'][-1]['status']=='failed'
    assert len((await client.get('/api/v1/business/previews',params={'conversation_id':cid})).json()['data'])==1
    assert (await client.get('/api/v1/reservations')).json()['data']==[]


async def test_false_availability_condition_skips_preview_without_starting_child(loop_campus):
    client,app,cid,state,question=loop_campus
    original=app.state.business.adapter.availability
    async def unavailable(*args):
        result=await original(*args)
        for slot in result['slots']: slot['available']=False
        return result
    app.state.business.adapter.availability=unavailable
    records=events(await client.post('/api/v1/chat/stream',json=dict(conversation_id=cid,client_request_id=str(uuid4()),message=question,answer_mode='auto')))
    assert records[-1]['type']=='done',records[-1]
    m=records[-1]['metadata']
    assert m['goals'][0]['assessment']['status']=='condition_not_met'
    assert len(m['tasks'])==2 and len(m['rounds'])==1
    assert m['termination']['resolved'] is True
    assert not (await client.get('/api/v1/business/previews',params={'conversation_id':cid})).json()['data']


async def test_disconnect_after_preview_retains_results_and_settles_steps_without_replay(loop_campus):
    client,app,cid,state,question=loop_campus
    model=app.state.chat.planner_loop.runtime.model
    original=model.propose_action
    entered,stopped=asyncio.Event(),asyncio.Event()
    async def blocked(request):
        if request.assignment.purpose=='prepare_reservation' and request.observations:
            entered.set()
            try: await asyncio.Event().wait()
            finally: stopped.set()
        return await original(request)
    model.propose_action=blocked
    ids=await app.state.chat.accept('demo-user',cid,str(uuid4()),question,'auto')
    stream=app.state.chat.events('demo-user',ids,question,'cancel-test')
    async def consume_until_preview():
        async for frame in stream:
            if entered.is_set(): return
    await asyncio.wait_for(consume_until_preview(),10)
    await asyncio.wait_for(stream.aclose(),10)
    assert stopped.is_set()
    snapshot=await app.state.repo.snapshot('demo-user',ids['run_id'])
    assert snapshot['status']=='interrupted'
    m=snapshot['assistant_message']['metadata']
    assert [t['status'] for t in m['tasks']]==['completed','completed','interrupted']
    assert len(m['tasks'][-1]['report']['preview_ids'])==1
    assert all(s['status']!='running' for t in m['tasks'] for s in t['steps'])
    before=(state['decide'],len(state['actions']))
    await client.get('/api/v1/chat/runs/'+ids['run_id'])
    assert before==(state['decide'],len(state['actions']))
