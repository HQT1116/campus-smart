from time import monotonic
from types import SimpleNamespace
import pytest
from app.core.errors import AppError
from app.schemas.agent import AgentContext
from app.schemas.agent_runtime import TaskAssignment, TaskRunContext
from app.schemas.orchestration import PreparedMemory
from app.services.run_budget import RunBudgetState
from app.services.react_runtime import ReActRuntime


class Model:
    def __init__(self, actions): self.actions=list(actions); self.requests=[]
    async def propose_action(self, request):
        self.requests.append(request)
        return self.actions.pop(0)


class Audit:
    def __init__(self): self.actions={}
    async def start(self,ctx,tid,step,summary):
        self.actions[str(step)]=summary
        return str(step),dict(step_no=step,action_kind=summary['kind'],action_name=summary['name'],status='running',elapsed_ms=0,error_code=None)
    async def finish(self,ctx,identity,status,code,elapsed):
        summary=self.actions[identity]
        return dict(step_no=int(identity),action_kind=summary['kind'],action_name=summary['name'],status=status,elapsed_ms=elapsed,error_code=code)


def context():
    agent=AgentContext(user_id='owner',conversation_id='c',run_id='r',user_message_id='u',assistant_message_id='a',
                       message='解释一下并发',deadline=monotonic()+60)
    return TaskRunContext(agent,PreparedMemory(0,'',()),RunBudgetState(40,16,agent.deadline))


async def test_general_can_finish_without_tools():
    from app.core.config import Settings
    model=Model([dict(kind='finish',proposed_outcome='answered',answer='并发允许任务交错推进。',selected_output_ids=[],claim_evidence=[],unresolved_items=[])])
    runtime=ReActRuntime(model,None,None,Audit(),None,Settings(_env_file=None))
    task=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='general_agent',purpose='answer',
                        objective='解释并发',request_excerpt='解释一下并发')
    events=[]
    async def emit(kind,payload): events.append(kind)
    report=await runtime.run_task(task,context(),emit)
    assert report.execution_status=='completed' and report.outcome=='answered'
    assert events==['agent_step_start','agent_step_result']


async def test_wrong_specialist_tool_never_reaches_gateway():
    from app.core.config import Settings
    model=Model([dict(kind='tool',name='list_bills',arguments={})])
    runtime=ReActRuntime(model,None,None,Audit(),None,Settings(_env_file=None))
    task=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='general_agent',purpose='answer',objective='解释',request_excerpt='解释')
    async def emit(*args): pass
    with pytest.raises(AppError) as error: await runtime.run_task(task,context(),emit)
    assert error.value.code=='TOOL_NOT_ALLOWED'


async def test_budget_is_shared_and_never_refunded():
    budget=RunBudgetState(1,1,monotonic()+10)
    await budget.reserve_llm()
    with pytest.raises(AppError): await budget.reserve_llm()
    await budget.reserve_action()
    with pytest.raises(AppError): await budget.reserve_action()


async def test_successful_read_cannot_be_replayed_as_retry():
    budget=RunBudgetState(40,16,monotonic()+10)
    await budget.reserve_read('query')
    await budget.finish_read('query',True)
    with pytest.raises(AppError): await budget.reserve_read('query')


async def test_worker_requests_preserve_slots_for_planner_review_and_compose():
    budget=RunBudgetState(4,16,monotonic()+10)
    budget.worker_reserve=2
    from app.services.run_budget import worker_request
    token=worker_request.set(True)
    try:
        await budget.reserve_llm(); await budget.reserve_llm()
        with pytest.raises(AppError): await budget.reserve_llm()
    finally: worker_request.reset(token)
    await budget.reserve_llm(); await budget.reserve_llm()


async def test_retrieval_full_observation_precedes_next_decision_and_stable_evidence():
    from app.core.config import Settings
    source=dict(source_id='S1',document_id='doc',version_id='version',version=1,chunk_id='chunk',title='预约规则',heading_path=[],
        line_start=1,line_end=2,page_start=None,page_end=None,content_hash='a'*64,excerpt='摘要',source_url=None)
    class Rag:
        def __init__(self): self.calls=[]
        async def retrieve(self,query,**kwargs):
            self.calls.append(query)
            return dict(sources=[source],items=[dict(id='chunk',content='完整的规则正文：每人每日限预约一次。')],degraded_steps=[])
    model=Model([dict(kind='retrieve',query='预约规则'),dict(kind='retrieve',query='每日次数'),
        dict(kind='finish',proposed_outcome='answered',answer='每天一次[E1]',selected_output_ids=['o1'],claim_evidence=[dict(text='每天一次',evidence_refs=['e1'])])])
    rag=Rag();runtime=ReActRuntime(model,None,rag,Audit(),None,Settings(_env_file=None))
    task=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='knowledge_agent',purpose='retrieve_evidence',search_query='预约规则',objective='检索规则',request_excerpt='预约规则')
    async def emit(*args): pass
    report=await runtime.run_task(task,context(),emit)
    assert model.requests[1].observations[0].data.content['e1'].startswith('完整的规则正文')
    assert report.evidence_refs==['e1'] and len(runtime.evidence.entries)==1
    assert len(rag.calls)==2 and report.outcome=='answered'


async def test_last_decision_must_finish_without_retrieval():
    from app.core.config import Settings
    runtime=ReActRuntime(Model([dict(kind='retrieve',query='预约')]),None,None,Audit(),None,Settings(_env_file=None,react_max_steps=1))
    task=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='knowledge_agent',purpose='retrieve_evidence',search_query='预约',objective='检索',request_excerpt='预约')
    async def emit(*args): pytest.fail('No step or action starts after limit')
    with pytest.raises(AppError) as error: await runtime.run_task(task,context(),emit)
    assert error.value.code=='AGENT_STEP_LIMIT'


async def test_retrieval_failure_is_returned_to_agent_as_structured_observation():
    from app.core.config import Settings
    class BrokenRag:
        async def retrieve(self, query, **kwargs):
            raise AppError('RAG_TIMEOUT', '资料检索超时。', 503)
    model=Model([
        dict(kind='retrieve',query='预约规则'),
        dict(kind='finish',proposed_outcome='insufficient_evidence',answer='资料检索暂时失败。',selected_output_ids=[],
             claim_evidence=[],unresolved_items=[dict(code='evidence_gap',goal_id='g1',message='资料服务暂时不可用。')]),
    ])
    runtime=ReActRuntime(model,None,BrokenRag(),Audit(),None,Settings(_env_file=None))
    task=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='knowledge_agent',purpose='retrieve_evidence',
                        search_query='预约规则',objective='检索规则',request_excerpt='预约规则')
    async def emit(*args): pass
    report=await runtime.run_task(task,context(),emit)
    failed=model.requests[1].observations[0]
    assert failed.status=='failed' and failed.error.code=='RAG_TIMEOUT'
    assert failed.error.recoverability=='retryable_read'
    assert report.outcome=='insufficient_evidence' and '暂时失败' in report.answer


async def test_local_retrieval_retries_transient_failure_before_returning_observation():
    from app.core.config import Settings
    source=dict(source_id='S1',document_id='doc',version_id='version',version=1,chunk_id='chunk',title='预约规则',heading_path=[],
        line_start=1,line_end=2,page_start=None,page_end=None,content_hash='a'*64,excerpt='摘要',source_url=None)
    class FlakyRag:
        def __init__(self): self.calls=0
        async def retrieve(self,query,**kwargs):
            self.calls+=1
            if self.calls==1: raise AppError('RAG_TIMEOUT','资料检索超时。',503)
            return dict(sources=[source],items=[dict(id='chunk',content='完整规则')],degraded_steps=[])
    model=Model([dict(kind='retrieve',query='预约规则'),
        dict(kind='finish',proposed_outcome='answered',answer='规则见[E1]',selected_output_ids=['o1'],
             claim_evidence=[dict(text='规则',evidence_refs=['e1'])],unresolved_items=[])])
    run_context=context()
    rag=FlakyRag();runtime=ReActRuntime(model,None,rag,Audit(),None,Settings(_env_file=None,tool_retry_backoff_seconds=0))
    task=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='knowledge_agent',purpose='retrieve_evidence',
                        search_query='预约规则',objective='检索规则',request_excerpt='预约规则')
    async def emit(*args): pass
    report=await runtime.run_task(task,run_context,emit)
    read_key='owner|c|retrieve|预约规则'
    assert rag.calls==2 and report.outcome=='answered'
    assert len(run_context.budget.read_attempts)==1 and next(iter(run_context.budget.read_attempts.values()))==2


async def test_preview_validation_failure_returns_to_agent_without_replaying_write():
    from app.core.config import Settings
    from app.core.errors import AppError

    class FailingTools:
        gateway = None
        calls = 0

        async def execute(self, *args, **kwargs):
            self.calls += 1
            raise AppError('VALIDATION_ERROR', '业务参数无效。', 400)

    model=Model([
        dict(kind='tool',name='preview_bill',arguments={'bill_type':'utilities','amount':12.34,'due_date':'2099-12-31'}),
        dict(kind='finish',proposed_outcome='needs_clarification',answer='账单参数需要调整。',selected_output_ids=[],
             claim_evidence=[],unresolved_items=[dict(code='missing_input',goal_id='g1',missing_fields=['amount'],message='请重新确认账单参数。')]),
    ])
    tools=FailingTools()
    runtime=ReActRuntime(model,tools,None,Audit(),None,Settings(_env_file=None,agent_enabled=True))
    task=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='billing_agent',purpose='prepare_bill',
                        resolved_inputs={'bill_type':'utilities','amount':12.34,'due_date':'2099-12-31'},objective='准备账单',request_excerpt='准备账单')
    async def emit(*args): pass
    report=await runtime.run_task(task,context(),emit)
    failed=model.requests[1].observations[0]
    assert tools.calls==1 and failed.error.code=='VALIDATION_ERROR'
    assert failed.error.recoverability=='invalid_input' and report.outcome=='needs_clarification'


async def test_preview_dependency_failure_returns_to_agent_without_replaying_write():
    from app.core.config import Settings
    from app.core.errors import AppError

    class FailingTools:
        gateway = None
        calls = 0

        async def execute(self, *args, **kwargs):
            self.calls += 1
            raise AppError('TOOL_DEPENDENCY_ERROR', '工具依赖暂时不可用。', 503)

    model=Model([
        dict(kind='tool',name='preview_bill',arguments={'bill_type':'utilities','amount':12.34,'due_date':'2099-12-31'}),
        dict(kind='finish',proposed_outcome='needs_clarification',answer='预览服务暂时不可用。',selected_output_ids=[],
             claim_evidence=[],unresolved_items=[dict(code='missing_input',goal_id='g1',missing_fields=['amount'],message='请稍后重试。')]),
    ])
    tools=FailingTools()
    runtime=ReActRuntime(model,tools,None,Audit(),None,Settings(_env_file=None,agent_enabled=True))
    task=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='billing_agent',purpose='prepare_bill',
                        resolved_inputs={'bill_type':'utilities','amount':12.34,'due_date':'2099-12-31'},objective='准备账单',request_excerpt='准备账单')
    async def emit(*args): pass
    report=await runtime.run_task(task,context(),emit)
    failed=model.requests[1].observations[0]
    assert tools.calls==1 and failed.error.code=='TOOL_DEPENDENCY_ERROR'
    assert failed.error.recoverability=='non_retryable' and report.outcome=='needs_clarification'
