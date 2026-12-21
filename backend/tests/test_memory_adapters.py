import json
import httpx
import pytest
from app.adapters.llm import OpenAIModel
from app.adapters.memory_extraction import MemoryExtractionModel
from app.adapters.memory_recall import MemoryRecallModel
from app.schemas.memory import WorkingMessage,RecallRequest
from app.services.run_budget import current_budget,RunBudgetState
from time import monotonic
from test_memory_repository import memory_settings
from test_llm import completion
from app.core.errors import AppError


async def test_real_structured_transport_empty_preferences_and_model_continue():
    requests=[]
    def handler(request):
        body=json.loads(request.content);requests.append(body)
        result=dict(summary='历史事项尚未执行。',source_message_ids=['1','2','3','4','5']) if '压缩私人历史' in body['messages'][0]['content'] else dict(kind='continue')
        return httpx.Response(200,json=completion(json.dumps(result,ensure_ascii=False),'stop'))
    cfg=memory_settings()
    model=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    token=current_budget.set(RunBudgetState(12,8,monotonic()+60))
    try:
        messages=[WorkingMessage(id=str(i),run_id='r',seq=i,role='user' if i%2 else 'assistant',content='资料',source_time='2026-12-17T00:00:00Z') for i in range(1,6)]
        result=await MemoryExtractionModel(model,cfg).extract(messages,tuple(str(i) for i in range(1,6)),{'answer_length':'concise'})
        assert result.summary=='历史事项尚未执行。'
        assert 'existing_preferences' not in requests[0]['messages'][1]['content']
        decision=await MemoryRecallModel(model,cfg).decide(RecallRequest(agent_id='planner',message='当前问题',history=[],observations=[],remaining_searches=2))
        assert decision.kind=='continue'
        assert current_budget.get().llm_calls==2
        assert 'existing_preferences' not in requests[-1]['messages'][1]['content']
    finally:
        current_budget.reset(token);await model.close()


async def test_extraction_tells_model_actual_utf8_limit_and_exact_source_constraints():
    requests=[]
    def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200,json=completion(json.dumps(dict(summary='简短摘要。',source_message_ids=['1','2','3','4','5'])),'stop'))
    cfg=memory_settings(memory_episode_max_tokens=256)
    model=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    try:
        messages=[WorkingMessage(id=str(i),run_id='r',seq=i,role='user',content='资料',source_time='2026-12-17T00:00:00Z') for i in range(1,6)]
        result=await MemoryExtractionModel(model,cfg).extract(messages,('1','2','3','4','5'),{})
        assert result.summary=='简短摘要。'
        prompt=requests[0]['messages'][0]['content']
        schema=json.loads(prompt.split('JSON Schema: ',1)[1])
        assert schema['properties']['summary']['maxLength']==256
        assert '256' in schema['properties']['summary']['description']
        assert 'UTF-8' in prompt and '256' in prompt.split('JSON Schema: ',1)[0]
        source=schema['properties']['source_message_ids']
        assert source['minItems']==source['maxItems']==5
        assert source['items']['enum']==['1','2','3','4','5']
    finally:
        await model.close()


async def test_extraction_transport_input_limit_stops_before_provider_request():
    requests=[]
    def handler(request):
        requests.append(request)
        raise AssertionError('Over-budget extraction must not call provider')
    cfg=memory_settings(runtime_input_max_tokens=4096)
    model=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    try:
        messages=[WorkingMessage(id=str(i),run_id='r',seq=i,role='user',content='x'*900,source_time='2026-12-17T00:00:00Z') for i in range(1,6)]
        with pytest.raises(AppError) as caught:
            await MemoryExtractionModel(model,cfg).extract(messages,('1','2','3','4','5'),{})
        assert caught.value.code=='MEMORY_COMPACTION_INPUT_LIMIT' and not requests
    finally:
        await model.close()


@pytest.mark.parametrize('content,finish,expected', [
    ('{"summary":','length','MEMORY_EXTRACTION_OUTPUT_TRUNCATED'),
    ('{}','tool_calls','MEMORY_EXTRACTION_OUTPUT_INCOMPLETE'),
    ('```json\n{}\n```','stop','MEMORY_EXTRACTION_JSON_INVALID'),
    ('{"summary":"private-content","summary":"duplicate"}','stop','MEMORY_EXTRACTION_JSON_INVALID'),
    ('{"summary":"private-content","source_message_ids":null}','stop','MEMORY_EXTRACTION_SCHEMA_INVALID'),
    ('x'*25000,'stop','MEMORY_EXTRACTION_OUTPUT_LIMIT'),
], ids=['truncated','incomplete','code_fence','duplicate_key','schema','response_size'])
async def test_extraction_failure_identifies_safe_reason_without_model_content(content,finish,expected):
    requests=[]
    def handler(request):
        requests.append(request)
        return httpx.Response(200,json=completion(content,finish))
    cfg=memory_settings()
    model=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    try:
        with pytest.raises(AppError) as caught:
            await MemoryExtractionModel(model,cfg).extract([],('1','2','3','4','5'),{})
        assert caught.value.code==expected
        assert 'private-content' not in str(caught.value) and 'private-content' not in str(caught.value.details)
        assert len(requests)==1
    finally:
        await model.close()


@pytest.mark.parametrize('overrides', [{}, {'runtime_input_max_tokens':4096},
    {'llm_context_window':6144,'chat_output_max_tokens':512,'memory_recall_max_output_tokens':1800}])
async def test_recall_prunes_old_history_before_provider_and_preserves_request(overrides):
    from app.adapters.tokens import Utf8TokenCounter
    from app.schemas.memory import MemorySearchResult
    cfg=memory_settings(**overrides)
    history=[dict(role='user',content='最早资料'+'x'*9000),dict(role='assistant',content='最近资料')]
    req=RecallRequest(agent_id='planner',message='当前问题',history=history,
        observations=[MemorySearchResult(status='empty')],remaining_searches=1,execution_state={'phase':'review'})
    requests=[]
    def handler(request):
        body=json.loads(request.content);requests.append(body)
        size=Utf8TokenCounter().count_messages(body['messages'])
        assert size<=min(cfg.input_budget,cfg.runtime_input_max_tokens,
            cfg.llm_context_window-cfg.memory_recall_max_output_tokens-cfg.chat_token_reserve)
        return httpx.Response(200,json=completion('{"kind":"continue"}','stop'))
    transport=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    try:
        result=await MemoryRecallModel(transport,cfg).decide(req)
        sent=json.loads(requests[0]['messages'][1]['content'])
        assert result.kind=='continue'
        assert sent['message']=='当前问题' and sent['history']==[{'role':'assistant','content':'最近资料'}]
        assert sent['observations']==[{'status':'empty','mode':'semantic','items':[],'degraded_code':None}]
        assert sent['execution_state']=={'phase':'review'}
        assert req.history==history and len(req.history)==2
    finally: await transport.close()


async def test_recall_required_input_overflow_does_not_call_provider():
    requests=[]
    def handler(request):
        requests.append(request)
        return httpx.Response(200,json=completion('{"kind":"continue"}','stop'))
    cfg=memory_settings(runtime_input_max_tokens=4096)
    transport=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    try:
        req=RecallRequest(agent_id='planner',message='x'*5000,history=[],observations=[],remaining_searches=2)
        with pytest.raises(AppError) as error: await MemoryRecallModel(transport,cfg).decide(req)
        assert error.value.code=='MEMORY_RECALL_INPUT_LIMIT' and not requests
    finally: await transport.close()


async def test_recall_advertises_only_actions_with_remaining_allowance():
    class Transport:
        async def structured_json(self,messages,*args):
            schema=json.loads(messages[0]['content'].split('JSON Schema: ',1)[1])
            assert 'MemoryRetrievalArgs' in schema['$defs']
            assert 'MemorySearchArgs' not in schema['$defs']
            assert 'MemorySourceArgs' not in schema['$defs']
            assert {ref['$ref'] for ref in schema['oneOf']}=={'#/$defs/ContinueRecall','#/$defs/RetrieveRecall'}
            return RecallAdapter.validate_python({'kind':'continue'})
    from app.schemas.memory import RecallAdapter
    request=RecallRequest(agent_id='planner',message='总结所有提问类型',history=[],observations=[],
        remaining_searches=0,remaining_source_reads=0,remaining_history_queries=0,remaining_retrievals=4)
    await MemoryRecallModel(Transport(),memory_settings()).decide(request)


async def test_general_action_schema_only_advertises_available_capabilities():
    from app.adapters.agent_runtime import StructuredAgentModel
    from app.schemas.agent_runtime import AgentActionRequest,TaskAssignment
    class Transport:
        async def structured_json(self,messages,adapter,*args):
            schema=json.loads(messages[0]['content'].split('JSON Schema: ',1)[1])
            assert 'ToolAction' not in schema.get('$defs',{})
            assert 'RetrieveAction' not in schema.get('$defs',{})
            assert 'MemoryRetrieveAction' in schema['$defs']
            assert 'MemorySearchAction' not in schema['$defs'] and 'MemoryQueryHistoryAction' not in schema['$defs']
            return adapter.validate_python({'kind':'finish','proposed_outcome':'answered','answer':'ok'})
    assignment=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='general_agent',
        purpose='answer',objective='问题汇总',request_excerpt='问题汇总')
    request=AgentActionRequest(assignment=assignment,message='问题汇总',summary='',history=[],observations=[],
        allowed_tools=[],step_no=1,step_limit=4,memory_search_enabled=True)
    await StructuredAgentModel(Transport()).propose_action(request)


async def test_recall_keeps_history_pagination_metadata_when_body_exceeds_decision_budget():
    from app.schemas.memory import ChatHistoryArgs,ChatHistoryResult,HistoryMessage
    from app.adapters.tokens import Utf8TokenCounter
    cfg=memory_settings(runtime_input_max_tokens=4096)
    page=ChatHistoryResult(status='matched',query_id='query',filters=ChatHistoryArgs(),total_matches=2,
        has_more=True,next_cursor='next',messages=[HistoryMessage(id='m',run_id='r',conversation_id='c',seq=1,
            role='user',content='x'*7000,source_time='2026-12-01T00:00:00Z')])
    class Transport:
        async def structured_json(self,messages,adapter,*args):
            assert Utf8TokenCounter().count_messages(messages)<=4096
            sent=json.loads(messages[1]['content'])['observations'][0]
            assert sent['messages']==[] and not sent['complete']
            assert sent['next_cursor']=='next' and sent['total_matches']==2
            assert sent['degraded_code']=='MEMORY_HISTORY_CONTENT_OMITTED'
            return adapter.validate_python({'kind':'continue'})
    request=RecallRequest(agent_id='planner',message='列出问题',history=[],observations=[page],
        remaining_searches=0,remaining_source_reads=0,remaining_history_queries=3)
    await MemoryRecallModel(Transport(),cfg).decide(request)
    assert request.observations[0].messages[0].content=='x'*7000


async def test_unified_recall_fits_small_window_and_preserves_server_time():
    from app.schemas.memory import RecallAdapter
    from app.adapters.tokens import Utf8TokenCounter
    cfg=memory_settings(runtime_input_max_tokens=4096)
    class Transport:
        async def structured_json(self,messages,*args):
            assert Utf8TokenCounter().count_messages(messages)<=4096
            payload=json.loads(messages[1]['content'])
            assert payload['current_time']=='2026-12-21T17:00:00+08:00'
            assert payload['user_timezone']=='Asia/Shanghai'
            return RecallAdapter.validate_python({'kind':'continue'})
    request=RecallRequest(agent_id='planner',message='上周讨论过哪些问题',history=[],observations=[],remaining_searches=2,
        remaining_source_reads=2,remaining_retrievals=4,retrieval_protocol='unified',current_time='2026-12-21T17:00:00+08:00')
    await MemoryRecallModel(Transport(),cfg).decide(request)


def test_recall_default_output_budget_allows_multi_field_tool_arguments():
    assert memory_settings().memory_recall_max_output_tokens>=768


@pytest.mark.parametrize('content,finish,expected', [
    ('{"kind":','length','MEMORY_RECALL_OUTPUT_TRUNCATED'),
    ('{}','tool_calls','MEMORY_RECALL_OUTPUT_INCOMPLETE'),
    ('```json\n{}\n```','stop','MEMORY_RECALL_JSON_INVALID'),
    ('{"kind":"search","arguments":{"query":"private-content","user_id":"foreign"}}','stop','MEMORY_RECALL_SCHEMA_INVALID'),
])
async def test_recall_failure_retains_safe_reason(content,finish,expected):
    cfg=memory_settings()
    transport=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request:httpx.Response(200,json=completion(content,finish)))))
    try:
        req=RecallRequest(agent_id='planner',message='当前问题',history=[],observations=[],remaining_searches=2)
        with pytest.raises(AppError) as error: await MemoryRecallModel(transport,cfg).decide(req)
        assert error.value.code==expected
        assert 'private-content' not in str(error.value) and error.value.details is None
    finally: await transport.close()
async def test_profile_transport_supports_open_key_existing_state_and_25_sources():
    from app.adapters.profile_extraction import ProfileExtractionModel
    requests=[]
    def handler(request):
        body=json.loads(request.content);requests.append(body)
        return httpx.Response(200,json=completion(json.dumps({'preferences':[dict(preference_key='learning_style',
            value='先举例',basis='explicit',confidence=.95,source_message_ids=['1','25'])]},ensure_ascii=False),'stop'))
    cfg=memory_settings();model=OpenAIModel(cfg,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    token=current_budget.set(RunBudgetState(12,8,monotonic()+60))
    try:
        messages=[WorkingMessage(id=str(i),run_id='r',seq=i,role='user',content='资料',source_time='2026-12-21T00:00:00Z') for i in range(1,26)]
        result=await ProfileExtractionModel(model,cfg).extract(messages,tuple(m.id for m in messages),{'answer_length':'concise'})
        assert result.preferences[0].preference_key=='learning_style'
        assert result.preferences[0].source_message_ids==['1','25']
        payload=json.loads(requests[0]['messages'][1]['content'])
        assert len(payload['messages'])==25 and payload['existing_preferences']=={'answer_length':'concise'}
        assert current_budget.get().llm_calls==1
        schema=json.loads(requests[0]['messages'][0]['content'].split('JSON Schema: ',1)[1])
        assert len(schema['$defs']['PreferenceCandidate']['properties']['source_message_ids']['items']['enum'])==25
    finally: current_budget.reset(token);await model.close()
