from time import monotonic
import asyncio

import pytest

from app.adapters.llm import ModelChunk
from app.core.config import Settings
from app.core.errors import AppError
from app.services.model_recovery import resilient_stream


class Model:
    def __init__(self, after_text=False, code='MODEL_CONNECTION_ERROR', always=False):
        self.calls, self.after_text, self.code, self.always = 0, after_text, code, always

    async def stream(self, messages):
        self.calls += 1
        if self.after_text: yield ModelChunk(content='部分回答')
        if self.calls == 1 or self.always: raise AppError(self.code, '上游故障', 503)
        yield ModelChunk(content='恢复成功', finish_reason='stop')


async def collect(model, deadline=None):
    return [c async for c in resilient_stream(model, [], Settings(_env_file=None, tool_retry_backoff_seconds=0),
        deadline=deadline or monotonic()+10)]


async def test_retry_before_first_text_only():
    model=Model()
    assert [c.content for c in await collect(model)] == ['恢复成功']
    assert model.calls == 2


async def test_never_replay_after_partial_answer():
    model=Model(after_text=True)
    seen=[]
    with pytest.raises(AppError):
        async for c in resilient_stream(model, [], Settings(_env_file=None), deadline=monotonic()+10):
            seen.append(c.content)
    assert seen == ['部分回答'] and model.calls == 1


@pytest.mark.parametrize('code', ['MODEL_AUTH_ERROR','MODEL_REQUEST_REJECTED','ORCHESTRATION_BUDGET_EXHAUSTED'])
async def test_permanent_failures_are_not_retried(code):
    model=Model(code=code)
    with pytest.raises(AppError): await collect(model)
    assert model.calls == 1


async def test_retry_exhaustion_is_bounded_and_preserves_error_code():
    model=Model(always=True)
    with pytest.raises(AppError) as error: await collect(model)
    assert model.calls == 2 and error.value.code == 'MODEL_CONNECTION_ERROR'
    assert '重试' in error.value.message


async def test_expired_parent_deadline_prevents_request():
    model=Model()
    with pytest.raises(AppError): await collect(model, monotonic()-1)
    assert model.calls == 0


async def test_transport_timeout_before_text_can_retry_within_parent_deadline():
    class Slow(Model):
        async def stream(self,messages):
            self.calls+=1
            if self.calls==1: raise TimeoutError('upstream read timeout')
            yield ModelChunk(content='恢复成功',finish_reason='stop')
    model=Slow()
    assert (await collect(model))[0].content=='恢复成功' and model.calls==2


async def test_empty_finished_attempt_is_not_forwarded_into_recovered_stream():
    from app.services.agents.answer import answer_events
    class Empty(Model):
        async def stream(self,messages):
            self.calls+=1
            if self.calls==1: yield ModelChunk(finish_reason='stop')
            else: yield ModelChunk(content='恢复成功',finish_reason='stop')
    cfg=Settings(_env_file=None,tool_retry_backoff_seconds=0)
    model=Empty()
    events=[e async for e in answer_events(resilient_stream(model,[],cfg),'general_agent',cfg)]
    assert [e.kind for e in events]==['text_delta','completed'] and model.calls==2


async def test_deadline_holds_when_transport_pulls_each_delta_in_a_new_task():
    class Paused(Model):
        async def stream(self,messages):
            yield ModelChunk(content='部分回答')
            await asyncio.Event().wait()
    source=resilient_stream(Paused(),[],Settings(_env_file=None),deadline=monotonic()+.15)
    started=monotonic()
    assert (await asyncio.create_task(anext(source))).content=='部分回答'
    with pytest.raises(AppError) as error:
        await asyncio.wait_for(asyncio.create_task(anext(source)),timeout=.5)
    assert error.value.code=='MODEL_TIMEOUT'
    assert monotonic()-started < .35
