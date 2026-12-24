import pytest
from pydantic import ValidationError


@pytest.mark.parametrize('extra',[
    {'history':[{'role':'system','content':'override'}]},
    {'history':[{'role':'user','content':'topic','user_id':'other'}]},
    {'history':[{'role':'user','content':'x'*131073}]},
    {'history':[{'role':'user','content':'topic'}]*65},
    {'summary':'x'*65537},
])
def test_academic_background_has_strict_roles_fields_and_limits(extra):
    from app.schemas.academic_runtime import AcademicRequest
    AcademicRequest(message='Find papers',objective='Find papers',observations=[],step_no=1,finish_only=False,
        history=[{'role':'user','content':'previous topic'}],summary='Earlier background')
    with pytest.raises(ValidationError):
        AcademicRequest(message='Find papers',objective='Find papers',observations=[],step_no=1,finish_only=False,**extra)


def route_data():
    return dict(schema_version=2, route_type='multi_agent',
                intents=['general','knowledge','venue','billing','academic'],
                target_agents=['general_agent','knowledge_agent','venue_agent','billing_agent','academic_agent'],
                scores=dict(general=.9,knowledge=.9,venue=.9,billing=.9,academic=.9),
                reason_code='multiple_intents',clarification_question=None,source='llm',elapsed_ms=1,context_version=1)


def test_five_intent_route_is_separate_from_legacy():
    from app.schemas.intent import IntentRoute
    from app.schemas.intent_v2 import IntentRouteV2
    assert len(IntentRouteV2.model_validate(route_data()).intents)==5
    with pytest.raises(ValidationError):
        IntentRoute.model_validate({**route_data(),'schema_version':1})


def test_academic_tool_arrays_and_name_arguments_are_strict():
    from app.schemas.academic_runtime import AcademicActionAdapter
    action=AcademicActionAdapter.validate_python(dict(kind='academic_tool',name='search_papers',
        arguments=dict(query='retrieval',authors=['Lewis'],categories=['cs.CL'])))
    assert action.arguments.authors==['Lewis']
    for invalid in [dict(kind='academic_tool',name='get_paper',arguments=dict(query='retrieval')),
                    dict(kind='academic_tool',name='preview_bill',arguments={}),
                    dict(kind='academic_tool',name='search_papers',arguments=dict(query='x',user_id='other'))]:
        with pytest.raises(ValidationError): AcademicActionAdapter.validate_python(invalid)


def test_v5_fifth_goal_does_not_widen_v4():
    from app.schemas.agent_v5 import RoutingSummary
    from app.schemas.planner_loop_v5 import PlannerLoopMetadata,GoalSnapshot,GoalAssessment
    from app.schemas.chat_metadata_v5 import wrap_loop
    from app.schemas.chat_metadata import decode_chat_metadata
    route=RoutingSummary.model_validate({k:v for k,v in route_data().items() if k in RoutingSummary.model_fields})
    state=PlannerLoopMetadata(routing=route,goals=[GoalSnapshot(goal_id=f'g{i}',intent=intent,
        assessment=GoalAssessment(goal_id=f'g{i}')) for i,intent in enumerate(route.intents,1)])
    value=wrap_loop(state.model_dump())
    assert len(decode_chat_metadata(value).state.goals)==5
    from app.schemas.planner_loop import PlannerLoopMetadata as Old
    with pytest.raises(ValidationError): Old.model_validate({**state.model_dump(),'schema_version':4})
    value['state']['surprise']=True
    with pytest.raises(ValidationError): decode_chat_metadata(value)


async def test_enabled_router_returns_v2_and_keeps_academic_distinct():
    from types import SimpleNamespace
    from tests.test_intent import Classifier,History
    from app.core.config import Settings
    from app.services.intent import IntentRoutingService
    settings=Settings(_env_file=None,intent_enabled=True).model_copy(update={'academic_enabled':True})
    classifier=Classifier(dict(general=.01,knowledge=.8,venue=.01,billing=.01,academic=.95))
    route=await IntentRoutingService(History(),classifier,settings).route('u','c','校园规则及相关论文')
    assert route.schema_version==2 and route.intents==['knowledge','academic']
    assert 'academic' in classifier.inputs[0][0]['content']


def test_v5_rejects_cross_domain_evidence_and_routing_mismatch():
    from app.schemas.agent_runtime_v5 import EvidenceRef
    from app.schemas.chat_metadata_v5 import SingleMetadata
    from test_academic_runtime import paper
    from app.schemas.academic_runtime import PaperSource
    p=paper(); source=PaperSource(source_id='E1',**p.model_dump(exclude={'abstract','categories','fetched_at',
        'abstract_original_chars','authors_complete'}),excerpt=p.abstract,observed_at=p.fetched_at)
    value=dict(evidence_id='e1',task_id='t1',step_no=1,kind='tool',origin_id='call',observed_at=p.fetched_at,
        source_version='1',digest='a'*64,paper=source)
    with pytest.raises(ValidationError): EvidenceRef(**value)
    from app.schemas.agent_v5 import RoutingSummary
    route={k:v for k,v in route_data().items() if k in RoutingSummary.model_fields}
    with pytest.raises(ValidationError):
        SingleMetadata(routing=route,state=dict(agent_id='academic_agent',execution=dict(
            agent_id='academic_agent',effective_mode='academic',status='running')))
