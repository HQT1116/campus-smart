import pytest
from app.core.errors import AppError
from app.schemas.orchestration import PreparedMemory,TaskExecutionContext,TaskSpec
from app.services.dispatch import AgentExecutor
from app.services.orchestration import ToolBudget
from test_specialist_contracts import setup


async def test_direct_executor_uses_task_context_without_rerouting():
    dispatcher,context,fake,repo=setup([])
    task=TaskExecutionContext(TaskSpec(task_id='t1',ordinal=1,intent='general',agent_id='general_agent',
        request_excerpt='hello',objective='回答问候'),PreparedMemory(0,'',()),ToolBudget(2))
    async def stream(ctx,*,task_context=None):
        assert ctx.message=='hello' and task_context is task
        yield {'kind':'text_delta','content':'完成'}
        yield {'kind':'completed','result':{'agent_id':'general_agent','answer_status':'answered'}}
    fake.stream=stream
    result=[e async for e in AgentExecutor(dispatcher.registry,repo).stream(context,'general_agent',task_context=task)]
    assert result[-1].result.answer_status=='answered'


async def test_task_output_limit_fails_without_publishing_completion():
    dispatcher,context,fake,repo=setup([])
    task=TaskExecutionContext(TaskSpec(task_id='t1',ordinal=1,intent='general',agent_id='general_agent',
        request_excerpt='hello',objective='回答'),PreparedMemory(0,'',()),ToolBudget(2))
    async def stream(ctx,**kwargs):
        yield {'kind':'text_delta','content':'中'*6000}
    fake.stream=stream
    with pytest.raises(AppError) as error:
        _=[e async for e in AgentExecutor(dispatcher.registry,repo).stream(context,'general_agent',task_context=task)]
    assert error.value.code=='TASK_RESULT_LIMIT'
