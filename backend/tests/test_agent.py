import asyncio
import json

import pytest

from app.adapters.llm import ModelChunk
from app.core.config import Settings
from app.core.errors import AppError


class Model:
    def __init__(self, decisions):
        self.decisions, self.inputs, self.answers = decisions, [], []

    async def decide_tools(self, messages, definitions):
        self.inputs.append(json.loads(json.dumps(messages)))
        return self.decisions.pop(0)

    async def stream(self, messages):
        self.answers.append(messages)
        yield ModelChunk(content='这是模拟查询结果。')
        yield ModelChunk(finish_reason='stop')


class Executor:
    def __init__(self):
        self.calls = []
    def definitions(self):
        return []
    async def execute(self, context, request, emit):
        self.calls.append((context, request))
        return {'simulated':True, 'items':[]}


def setup(decisions, **settings):
    from app.schemas.tools import ToolDecision
    from app.services.agent import AgentService
    model, executor = Model([ToolDecision.model_validate(d) for d in decisions]), Executor()
    cfg = Settings(_env_file=None, **settings)
    return AgentService(model, executor, cfg), model, executor


async def collect(agent):
    async def emit(kind, payload):
        pass
    return [c async for c in agent.stream('alice', {'conversation_id':'cid','run_id':'rid'},
        [{'role':'system','content':'query'},{'role':'user','content':'场馆'}], emit)]


def request(identity='c1'):
    return {'id':identity, 'name':'list_venues','arguments':{}}


async def test_agent_feeds_correlated_tool_result_to_model_and_streams_answer():
    agent, model, executor = setup([{'calls':[request()]}, {'calls':[]}])
    chunks = await collect(agent)
    assert chunks[0].content == '这是模拟查询结果。'
    assert executor.calls[0][0].user_id == 'alice'
    assert model.inputs[1][-1]['role'] == 'tool' and model.inputs[1][-1]['tool_call_id'] == 'c1'
    assert json.loads(model.inputs[1][-1]['content'])['simulated'] is True
    assert model.answers[0][-2]['tool_call_id'] == 'c1'


@pytest.mark.parametrize('decisions,settings,code,count', [
    ([{'calls':[request()]}], {'agent_max_steps':1}, 'AGENT_STEP_LIMIT', 0),
    ([{'calls':[request(),request('c2')]}], {'agent_max_tool_calls':1}, 'AGENT_TOOL_LIMIT', 0),
    ([{'calls':[request()]},{'calls':[request()]}], {}, 'MODEL_TOOL_RESPONSE_INVALID', 1)])
async def test_agent_stops_before_exceeding_step_call_or_duplicate_id_boundaries(decisions,settings,code,count):
    agent, model, executor = setup(decisions, **settings)
    with pytest.raises(AppError) as error:
        await collect(agent)
    assert error.value.code == code and len(executor.calls) == count
    assert model.answers == []


async def test_agent_total_timeout_covers_decision_and_final_stream():
    agent, model, _ = setup([{'calls':[]}], agent_timeout_seconds=0.02)
    async def slow(messages):
        await asyncio.sleep(1)
        yield ModelChunk(content='late')
    model.stream = slow
    with pytest.raises(AppError) as error:
        await collect(agent)
    assert error.value.code == 'AGENT_TIMEOUT'


async def test_full_schema_and_tool_results_count_toward_input_budget():
    agent, model, executor = setup([{'calls':[]}], chat_input_token_budget=256)
    executor.definitions = lambda: [{'description':'x'*1000}]
    with pytest.raises(AppError) as error:
        await collect(agent)
    assert error.value.code == 'AGENT_CONTEXT_LIMIT' and not model.inputs


async def test_agent_deadline_survives_chat_consuming_each_chunk_in_separate_task():
    agent, model, _ = setup([{'calls':[]}], agent_timeout_seconds=0.03)
    async def slow_after_text(messages):
        yield ModelChunk(content='开始查询')
        await asyncio.sleep(0.1)
        yield ModelChunk(finish_reason='stop')
    model.stream = slow_after_text
    async def emit(kind, payload):
        pass
    source = agent.stream('alice', {'conversation_id':'cid','run_id':'rid'},
        [{'role':'system','content':'query'},{'role':'user','content':'场馆'}], emit)
    try:
        assert (await asyncio.create_task(anext(source))).content == '开始查询'
        with pytest.raises(AppError) as error:
            await asyncio.create_task(anext(source))
        assert error.value.code == 'AGENT_TIMEOUT'
    finally:
        await source.aclose()


@pytest.mark.parametrize('pieces', [
    ['<｜DSML｜ calls><｜DSML｜ invoke name="list_bills">'],
    ['请核对预览。<', '｜D', 'SM', 'L｜ calls>'],
])
async def test_final_answer_rejects_internal_tool_markup_across_delta_boundaries(pieces):
    agent, model, executor = setup([{'calls':[]}])
    async def malformed(messages):
        for text in pieces:
            yield ModelChunk(content=text)
        yield ModelChunk(finish_reason='stop')
    model.stream = malformed
    received = []
    async def emit(kind, payload):
        pass
    with pytest.raises(AppError) as caught:
        async for item in agent.stream('alice', {'conversation_id':'cid','run_id':'rid'},
            [{'role':'system','content':'query'},{'role':'user','content':'确认'}], emit):
            received.append(item.content)
    assert caught.value.code == 'MODEL_TOOL_RESPONSE_INVALID'
    assert 'DSML' not in ''.join(received) and '<' not in ''.join(received)
    assert executor.calls == []


async def test_final_answer_preserves_literal_marker_prefix_and_terminal_usage():
    agent, model, _ = setup([{'calls':[]}])
    async def literal(messages):
        yield ModelChunk(content='模拟数据：1 <')
        yield ModelChunk(content=' 2，文本 <｜D')
        yield ModelChunk(finish_reason='stop', usage={'total_tokens':12})
    model.stream = literal
    chunks = await collect(agent)
    assert ''.join(c.content for c in chunks) == '模拟数据：1 < 2，文本 <｜D'
    assert chunks[-1].finish_reason == 'stop' and chunks[-1].usage == {'total_tokens':12}


async def run_messages(agent, messages, **options):
    async def emit(kind, payload):
        pass
    return [chunk async for chunk in agent.stream('alice',
        {'conversation_id':'cid','run_id':'rid'}, messages, emit, **options)]


def request_bytes(messages, definitions):
    return len(json.dumps({'messages':messages, 'tools':definitions}, ensure_ascii=False).encode('utf-8'))


@pytest.mark.parametrize('policy', ['legacy_v1', 'three_level_v1'])
async def test_agent_fits_real_tool_schema_by_dropping_old_history_on_request_copy(policy):
    from app.schemas.orchestration import PreparedMemory
    from app.services.memory import MemoryService
    from app.services.run_budget import current_prepared_memory
    from app.services.tools import ToolExecutor
    agent, model, executor = setup([{'calls':[]}])
    executor.definitions = ToolExecutor(None, None, agent.settings).definitions
    rows = tuple(row for i in range(4) for row in (
        ('user', f'早期问题{i}'+'x'*160, i*2+1, f'old{i}'),
        ('assistant', f'历史回答{i}'+'答'*380, i*2+2, f'old{i}')))
    prepared = PreparedMemory(3, '', rows, memory_policy=policy)
    memory = MemoryService(None, None, None, agent.settings)
    current = '现在查一下场馆'
    messages = await memory.build('alice', 'cid', current, 'rid', tools=True, prepared=prepared)
    original = json.loads(json.dumps(messages))
    assert memory.counter.count_messages(messages) <= agent.settings.input_budget
    assert request_bytes(messages, executor.definitions()) > agent.settings.input_budget
    token = current_prepared_memory.set(('alice', 'cid', 'rid', prepared))
    try:
        chunks = await run_messages(agent, messages)
    finally:
        current_prepared_memory.reset(token)
    assert chunks[0].content == '这是模拟查询结果。'
    sent = model.inputs[0]
    assert request_bytes(sent, executor.definitions()) <= agent.settings.input_budget
    assert sent[-1] == {'role':'user', 'content':current}
    assert rows[0][1] not in [m['content'] for m in sent]
    assert rows[-1][1] in [m['content'] for m in sent]
    if policy == 'legacy_v1':
        assert [m['role'] for m in sent[1:-1]] == ['user', 'assistant']*((len(sent)-2)//2)
    assert messages == original and prepared.rows == rows


async def test_growing_tool_result_drops_history_but_keeps_current_question_and_correlated_evidence():
    from app.services.tools import ToolExecutor
    agent, model, executor = setup([{'calls':[request()]}, {'calls':[]}])
    executor.definitions = ToolExecutor(None, None, agent.settings).definitions
    result = {'simulated':True, 'items':[{'name':'完整工具证据'+'x'*1900}]}
    async def execute(context, call, emit):
        executor.calls.append(call)
        return result
    executor.execute = execute
    messages = [{'role':'system','content':'query'},
        {'role':'user','content':'旧问题'+'u'*700}, {'role':'assistant','content':'旧回答'+'a'*700},
        {'role':'user','content':'近期问题'+'u'*700}, {'role':'assistant','content':'近期回答'+'a'*700},
        {'role':'user','content':'本轮查询场馆'}]
    await run_messages(agent, messages)
    assert len(model.inputs[0]) == len(messages)
    assert len(model.inputs[1]) < len(messages)+2
    for sent, definitions in [(model.inputs[1], executor.definitions()), (model.answers[0], [])]:
        assert request_bytes(sent, definitions) <= agent.settings.input_budget
        assert sum(m.get('content')=='本轮查询场馆' for m in sent) == 1
        calls = next(m for m in sent if m.get('tool_calls'))
        evidence = next(m for m in sent if m['role']=='tool')
        assert calls['tool_calls'][0]['id'] == evidence['tool_call_id'] == 'c1'
        assert json.loads(evidence['content']) == result
    assert len(executor.calls) == 1


async def test_required_oversized_preview_result_fails_without_reexecuting_or_discarding_preview():
    agent, model, executor = setup([{'calls':[{'id':'p1','name':'preview_bill','arguments':{}}]}, {'calls':[]}])
    result = {'status':'pending_confirmation','preview_id':'saved-preview','snapshot':'x'*9000}
    async def execute(context, call, emit):
        executor.calls.append(call)
        return result
    executor.execute = execute
    results = []
    with pytest.raises(AppError) as caught:
        await run_messages(agent, [{'role':'system','content':'query'},{'role':'user','content':'准备账单预览'}], results=results)
    assert caught.value.code == 'AGENT_CONTEXT_LIMIT'
    assert results == [result] and len(executor.calls) == len(model.inputs) == 1
    assert not model.answers


async def test_final_revalidated_recall_counts_json_bytes_and_keeps_complete_tool_result():
    from app.services.memory import MemoryService
    from app.services.run_budget import current_memory_context
    agent, model, executor = setup([{'calls':[request()]}, {'calls':[]}])
    class RefreshedMemory:
        async def refresh_recall_messages(self, context, consumer, messages):
            extra = {'role':'user', 'content':'主动检索的私人历史资料（'+ '"'*4000}
            candidate = messages[:-1]+[extra, messages[-1]]
            assert MemoryService(None, None, None, agent.settings).counter.count_messages(candidate) <= agent.settings.input_budget
            assert request_bytes(candidate, []) > agent.settings.input_budget
            return candidate
    agent.memory = RefreshedMemory()
    token = current_memory_context.set(object())
    try:
        await collect(agent)
    finally:
        current_memory_context.reset(token)
    sent = model.answers[0]
    assert request_bytes(sent, []) <= agent.settings.input_budget
    assert not any(m.get('content','').startswith('主动检索的私人历史资料（') for m in sent)
    assert any(m['role']=='tool' and m['tool_call_id']=='c1' for m in sent)
    assert '工具调用阶段已经结束' in sent[-1]['content']


async def test_recall_block_does_not_consume_tool_decision_budget():
    agent, model, _ = setup([{'calls':[]}])
    recall = {'role':'user','content':'主动检索的私人历史资料（'+'背景'*1500}
    await run_messages(agent, [{'role':'system','content':'query'},recall,{'role':'user','content':'场馆'}])
    assert not any(m.get('content','').startswith('主动检索的私人历史资料（') for m in model.inputs[0])


async def test_current_input_with_recall_prefix_cannot_be_dropped_to_fit_budget():
    agent, model, _ = setup([{'calls':[]}])
    current = '主动检索的私人历史资料（'+'本轮输入'*900
    with pytest.raises(AppError) as caught:
        await run_messages(agent, [{'role':'system','content':'query'},{'role':'user','content':current}])
    assert caught.value.code == 'AGENT_CONTEXT_LIMIT' and not model.inputs


async def test_current_question_survives_final_recall_refresh_even_if_it_uses_background_prefix():
    from app.services.run_budget import current_memory_context
    agent, model, _ = setup([{'calls':[]}])
    current = '主动检索的私人历史资料（这是用户本轮原文，请解释这句话'
    class RefreshedMemory:
        async def refresh_recall_messages(self, context, consumer, messages):
            return [m for m in messages if not m.get('content', '').startswith('主动检索的私人历史资料（')]
    agent.memory = RefreshedMemory()
    token = current_memory_context.set(object())
    try:
        await run_messages(agent, [{'role':'system','content':'query'},{'role':'user','content':current}])
    finally:
        current_memory_context.reset(token)
    assert sum(m.get('content')==current for m in model.answers[0]) == 1
    assert '工具调用阶段已经结束' in model.answers[0][-1]['content']


async def test_specialist_preserves_task_scope_and_newest_assistant_with_single_message_pruning():
    from app.schemas.orchestration import PreparedMemory, TaskExecutionContext, TaskSpec, task_scope
    from app.services.agent import specialist_policy
    from app.services.memory import MemoryService
    from app.services.tools import ToolExecutor
    from app.services.orchestration import ToolBudget
    agent, model, executor = setup([{'calls':[]}])
    agent.policy = specialist_policy('venue_agent')
    executor.definitions = ToolExecutor(None, None, agent.settings).definitions
    rows = (('assistant','上次剩余回答'+'x'*4200,6,'old'),
            ('user','最近的场馆问题'+'x'*1300,7,'recent'),
            ('assistant','最近的场馆回答'+'x'*100,8,'recent'))
    prepared = PreparedMemory(3, '', rows, memory_policy='three_level_v1')
    task = TaskSpec(task_id='t1',ordinal=1,intent='venue',agent_id='venue_agent',
        request_excerpt='只查场馆',objective='查询场馆，不处理账单')
    task_context = TaskExecutionContext(task, prepared, ToolBudget(4))
    messages = await MemoryService(None, None, None, agent.settings).build(
        'alice','cid','只查场馆','rid',tools=True,prepared=prepared,task=task)
    await run_messages(agent, messages, task_context=task_context)
    assert task_scope(task) in model.inputs[0][0]['content']
    assert '你只负责场馆查询和预约预览' in model.inputs[0][0]['content']
    assert rows[-1][1] in [m['content'] for m in model.inputs[0]]
    assert rows[0][1] not in [m['content'] for m in model.inputs[0]]
    assert prepared.rows == rows
