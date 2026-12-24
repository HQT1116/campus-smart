from time import monotonic
from types import SimpleNamespace
import pytest
from app.core.errors import AppError
from app.schemas.agent import AgentContext
from app.schemas.papers import PaperRecord


def paper(identity='2301.12345'):
    return PaperRecord(paper_id=identity,version=3,title='Retrieval',authors=['A'],abstract='Uses retrieval.',
        categories=['cs.CL'],published_at='2023-01-01T00:00:00Z',updated_at='2023-02-01T00:00:00Z',
        abs_url=f'https://arxiv.org/abs/{identity}v3',fetched_at='2026-12-21T00:00:00Z',
        abstract_complete=True,abstract_original_chars=15,authors_complete=True)


class Model:
    def __init__(self,actions): self.actions=iter(actions);self.requests=[]
    async def academic_action(self,request): self.requests.append(request);return next(self.actions)


class Gateway:
    def __init__(self): self.calls=[]
    async def invoke(self,call,request,emit,**kwargs):
        self.calls.append((call,request))
        await call.budget.reserve_action()
        return SimpleNamespace(data=dict(items=[paper().model_dump()],coverage='page',cache_status='miss'))


def context(message='Search retrieval papers'):
    return AgentContext(user_id='u',conversation_id='c',run_id='r',user_message_id='m1',assistant_message_id='m2',message=message,deadline=monotonic()+60)


async def test_search_then_finish_uses_observed_sources_and_parent_budget():
    from app.services.academic_runtime import AcademicRuntime
    from app.services.run_budget import RunBudgetState,current_budget
    model=Model([dict(kind='academic_tool',name='search_papers',arguments={'query':'retrieval'}),
        dict(kind='finish',answer_status='answered',answer='Uses retrieval [P1].',cited_source_ids=['P1'])])
    gateway=Gateway();budget=RunBudgetState(10,3,monotonic()+60);token=current_budget.set(budget)
    try:
        result=await AcademicRuntime(model,gateway).run(context(),lambda *args:noop())
    finally: current_budget.reset(token)
    assert result.academic.sources[0].version==3 and result.academic.cited_source_ids==['P1']
    assert result.academic.basis=='abstract' and budget.action_calls==1
    assert model.requests[1].observations[0].papers[0].abstract=='Uses retrieval.'


async def noop(): pass


@pytest.mark.parametrize('load_memory',[False,True])
async def test_working_history_and_summary_reach_model_but_stay_out_of_gateway(load_memory):
    import json
    from app.adapters.agent_runtime import StructuredAgentModel
    from app.services.academic_runtime import AcademicRuntime
    from app.schemas.orchestration import PreparedMemory
    prepared=PreparedMemory(7,'Earlier discussion of retrieval.',(
        ('user','Study dense retrieval.',1,'old'),('assistant','We can search abstracts.',2,'old')))
    class Memory:
        async def prepare(self,*args):return prepared
        async def recall(self,*args):return []
    actions=iter([dict(kind='academic_tool',name='search_papers',arguments={'query':'retrieval'}),
        dict(kind='finish',answer_status='answered',answer='Uses retrieval [P1]',cited_source_ids=['P1'])])
    seen=[]
    class Transport:
        async def structured_json(self,messages,adapter,*args):
            payload=json.loads(messages[1]['content'])['request'];seen.append(payload)
            assert payload.get('history')==[dict(role='user',content='Study dense retrieval.'),
                dict(role='assistant',content='We can search abstracts.')]
            assert payload.get('summary')=='Earlier discussion of retrieval.'
            assert payload['message']=='Find papers about that topic.'
            return adapter.validate_python(next(actions))
    gateway=Gateway()
    result=await AcademicRuntime(StructuredAgentModel(Transport()),gateway,memory=Memory() if load_memory else None).run(
        context('Find papers about that topic.'),lambda *args:noop(),prepared=None if load_memory else prepared)
    assert result.answer_status=='answered' and len(seen)==2
    call,request=gateway.calls[0]
    assert request.arguments==dict(query='retrieval',authors=[],categories=[],submitted_from=None,submitted_to=None,
        sort='relevance',limit=5,offset=0)
    assert 'history' not in vars(call) and 'summary' not in vars(call)
    assert prepared.rows[0][1]=='Study dense retrieval.'


async def test_paper_id_in_working_history_does_not_authorize_get():
    from app.services.academic_runtime import AcademicRuntime
    from app.schemas.orchestration import PreparedMemory
    model=Model([dict(kind='academic_tool',name='get_paper',arguments={'paper_id':'2301.12345','version':3})])
    gateway=Gateway()
    with pytest.raises(AppError) as caught:
        await AcademicRuntime(model,gateway).run(context('Read that paper.'),lambda *args:noop(),
            prepared=PreparedMemory(1,'',(('user','Read 2301.12345v3',1,'old'),)))
    assert model.requests[0].history[0].content=='Read 2301.12345v3'
    assert caught.value.code=='TASK_BINDING_INVALID' and not gateway.calls


async def test_academic_prompt_prunes_optional_background_without_recall():
    import json
    from app.adapters.agent_runtime import StructuredAgentModel
    from app.adapters.tokens import Utf8TokenCounter
    from app.core.config import Settings
    from app.schemas.academic_runtime import AcademicRequest
    class Transport:
        settings=Settings(_env_file=None,runtime_input_max_tokens=4096)
        async def structured_json(self,messages,adapter,*args):
            payload=json.loads(messages[1]['content'])['request']
            assert payload['history']==[] and payload['summary']==''
            assert payload['message']=='Current retrieval question'
            assert Utf8TokenCounter().count_messages(messages)<=4096
            return adapter.validate_python(dict(kind='finish',answer_status='needs_clarification',answer='Which topic?'))
    request=AcademicRequest(message='Current retrieval question',objective='Find papers',observations=[],step_no=1,
        finish_only=False,history=[dict(role='user',content='x'*20000)],summary='s'*20000)
    result=await StructuredAgentModel(Transport()).academic_action(request)
    assert result.answer_status=='needs_clarification'
    assert len(request.history)==1 and len(request.summary)==20000


async def test_configured_tool_limit_forces_finish_and_rejects_extra_call():
    from app.services.academic_runtime import AcademicRuntime
    from app.core.config import Settings
    search=dict(kind='academic_tool',name='search_papers',arguments={'query':'retrieval'})
    model=Model([search,search]); gateway=Gateway()
    with pytest.raises(AppError) as caught:
        await AcademicRuntime(model,gateway,settings=Settings(_env_file=None,academic_max_tool_calls=1)).run(context(),lambda *args:noop())
    assert caught.value.code=='AGENT_STEP_LIMIT'
    assert len(gateway.calls)==1 and model.requests[1].finish_only


@pytest.mark.parametrize('message,args',[
    ('Find papers category: cs.CL', {'query':'retrieval'}),
    ('Find papers author: Geoffrey Hinton', {'query':'retrieval'}),
    ('找2023年的检索论文', {'query':'retrieval'}),
])
async def test_explicit_filters_cannot_be_dropped(message,args):
    from app.services.academic_runtime import AcademicRuntime
    gateway=Gateway()
    with pytest.raises(AppError) as caught:
        await AcademicRuntime(Model([dict(kind='academic_tool',name='search_papers',arguments=args)]),gateway).run(context(message),lambda *args:noop())
    assert caught.value.code=='TASK_BINDING_INVALID' and not gateway.calls


async def test_m2a_finish_is_audited_after_observed_paper_step():
    from app.services.academic_runtime import AcademicRuntime
    from app.services.agent_results import EvidenceRegistry
    from app.schemas.agent_runtime_v5 import TaskAssignment
    from test_react_runtime import Audit
    audit=Audit();events=[]
    async def emit(kind,payload): events.append((kind,payload))
    model=Model([dict(kind='academic_tool',name='search_papers',arguments={'query':'retrieval'}),
        dict(kind='finish',answer_status='answered',answer='Retrieval [E1]',cited_source_ids=['E1'])])
    task=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='academic_agent',
        purpose='research_papers',objective='retrieval',request_excerpt='Search retrieval papers',search_query='retrieval')
    registry=EvidenceRegistry(version=5)
    await AcademicRuntime(model,Gateway(),audit).run(context(),emit,task=task,evidence=registry)
    assert audit.actions['2']['kind']=='finish'
    assert [p['step']['status'] for k,p in events if k=='agent_step_result']==['succeeded','succeeded']


async def test_private_recall_remains_local_and_cannot_supply_paper_identity():
    from app.services.academic_runtime import AcademicRuntime
    from app.schemas.orchestration import PreparedMemory
    from app.schemas.memory import MemorySearchResult
    class Memory:
        def __init__(self): self.calls=[]
        async def recall(self,ctx,consumer,prepared,state):
            self.calls.append(consumer)
            return [MemorySearchResult(status='empty')]
    memory=Memory();gateway=Gateway()
    model=Model([dict(kind='finish',answer_status='needs_clarification',answer='请补充论文主题。')])
    await AcademicRuntime(model,gateway,memory=memory).run(context(),lambda *args:noop(),prepared=PreparedMemory(0,'',()))
    assert memory.calls==['academic_agent'] and len(model.requests[0].memory_observations)==1
    assert not gateway.calls


@pytest.mark.parametrize('action,code',[
    (dict(kind='academic_tool',name='get_paper',arguments={'paper_id':'2301.99999'}),'TASK_BINDING_INVALID'),
    (dict(kind='finish',answer_status='answered',answer='Invented [P1]',cited_source_ids=['P1']),'ACADEMIC_CITATION_INVALID'),
])
async def test_unobserved_ids_and_citations_are_rejected(action,code):
    from app.services.academic_runtime import AcademicRuntime
    gateway=Gateway()
    with pytest.raises(AppError) as caught:
        await AcademicRuntime(Model([action]),gateway).run(context(),lambda *args:noop())
    assert caught.value.code==code and not gateway.calls


async def test_invalid_finish_settles_its_step_as_failed():
    from app.services.academic_runtime import AcademicRuntime
    from app.schemas.agent_runtime_v5 import TaskAssignment
    from test_react_runtime import Audit
    class RecordingAudit(Audit):
        def __init__(self): super().__init__();self.settled=[]
        async def finish(self,*args):
            self.settled.append((args[2],args[3]))
            return await super().finish(*args)
    task=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='academic_agent',
        purpose='research_papers',objective='retrieval',request_excerpt='Search retrieval papers',search_query='retrieval')
    audit=RecordingAudit()
    model=Model([dict(kind='finish',answer_status='answered',answer='Invented [E1]',cited_source_ids=['E1'])])
    with pytest.raises(AppError): await AcademicRuntime(model,Gateway(),audit).run(context(),lambda *args:noop(),task=task)
    assert audit.settled==[('failed','ACADEMIC_CITATION_INVALID')]


async def test_cancellation_keeps_step_settlement_alive():
    import asyncio
    from app.services.academic_runtime import AcademicRuntime
    from app.schemas.agent_runtime_v5 import TaskAssignment
    from test_react_runtime import Audit
    started,settling,release=asyncio.Event(),asyncio.Event(),asyncio.Event()
    class BlockingGateway:
        async def invoke(self,*args,**kwargs):
            started.set();await asyncio.Event().wait()
    class RecordingAudit(Audit):
        completed=False
        async def finish(self,*args):
            settling.set();await release.wait();self.completed=True
            assert args[2]=='interrupted'
            return await super().finish(*args)
    audit=RecordingAudit()
    task=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='academic_agent',
        purpose='research_papers',objective='retrieval',request_excerpt='Search retrieval papers',search_query='retrieval')
    runner=asyncio.create_task(AcademicRuntime(Model([dict(kind='academic_tool',name='search_papers',arguments={'query':'x'})]),
        BlockingGateway(),audit).run(context(),lambda *args:noop(),task=task))
    await asyncio.wait_for(started.wait(),1);runner.cancel()
    await asyncio.wait_for(settling.wait(),1);runner.cancel();release.set()
    with pytest.raises(asyncio.CancelledError): await runner
    assert audit.completed


@pytest.mark.parametrize('count',[1,2])
async def test_abstract_comparison_requires_two_distinct_observed_papers(count):
    from app.services.academic_runtime import AcademicRuntime
    class SeveralPapers(Gateway):
        async def invoke(self,*args,**kwargs):
            return SimpleNamespace(data=dict(items=[paper(identity).model_dump() for identity in
                ['2301.12345','2301.12346'][:count]],coverage='page',cache_status='miss'))
    ids=['P1','P2'][:count]
    model=Model([dict(kind='academic_tool',name='search_papers',arguments={'query':'retrieval'}),
        dict(kind='finish',answer_status='answered',answer='Compare '+''.join('['+i+']' for i in ids),cited_source_ids=ids)])
    if count==1:
        with pytest.raises(AppError) as error: await AcademicRuntime(model,SeveralPapers()).run(context('compare retrieval papers'),lambda *args:noop())
        assert error.value.code=='ACADEMIC_CITATION_INVALID'
    else:
        result=await AcademicRuntime(model,SeveralPapers()).run(context('compare retrieval papers'),lambda *args:noop())
        assert len(result.academic.sources)==2


async def test_get_paper_accepts_actual_id_and_version_seen_in_this_task():
    from app.services.academic_runtime import AcademicRuntime
    gateway=Gateway()
    model=Model([dict(kind='academic_tool',name='search_papers',arguments={'query':'retrieval'}),
        dict(kind='academic_tool',name='get_paper',arguments={'paper_id':'2301.12345','version':3}),
        dict(kind='finish',answer_status='answered',answer='Retrieval [P1]',cited_source_ids=['P1'])])
    result=await AcademicRuntime(model,gateway).run(context(),lambda *args:noop())
    assert [request.name for _,request in gateway.calls]==['search_papers','get_paper']
    assert len(result.academic.sources)==1
