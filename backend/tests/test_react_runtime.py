from time import monotonic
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
