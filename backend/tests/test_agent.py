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
