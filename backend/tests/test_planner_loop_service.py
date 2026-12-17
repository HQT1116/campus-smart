from time import monotonic
import pytest
from app.core.errors import AppError
from app.core.config import Settings
from app.schemas.agent_runtime import GoalSpec,TaskAssignment,TaskReport
from app.schemas.agent import RoutingSummary
from app.schemas.planner_loop import (PlannerLoopMetadata,GoalSnapshot,GoalAssessment,PlannerLoopDecision,
                                     PlannerLoopRequest,TaskSnapshotV4,RoundSnapshot)
from app.services.planner_loop import PlannerLoopService
from app.services.agent_results import EvidenceRegistry


def initial_state():
    route=RoutingSummary(route_type='multi_agent',intents=['venue','billing'],target_agents=['venue_agent','billing_agent'],
        reason_code='multiple_intents',source='llm',elapsed_ms=0,context_version=0)
    return PlannerLoopMetadata(routing=route,goals=[GoalSnapshot(goal_id=f'g{i}',intent=intent,
        assessment=GoalAssessment(goal_id=f'g{i}')) for i,intent in enumerate(route.intents,1)])


class Model:
    def __init__(self,value): self.value=value; self.calls=0
    async def decide_loop(self,request): self.calls+=1; return self.value
    async def compose_answer(self,request): raise TimeoutError()


async def test_planner_cannot_finalize_without_real_results():
    state=initial_state()
    goals=[GoalSpec(goal_id=g.goal_id,intent=g.intent,request_excerpt='查场馆和账单',objective='查询',
        completion_criteria=[dict(kind='query_result_available',output_type='venue_list' if g.intent=='venue' else 'bill_summary')]) for g in state.goals]
    proposal=PlannerLoopDecision(decision='finalize',reason_code='goals_satisfied',proposed_goals=goals,
        goal_assessments=[GoalAssessment(goal_id=g.goal_id,status='satisfied') for g in state.goals])
    service=PlannerLoopService(Model(proposal),Settings(_env_file=None))
    request=PlannerLoopRequest(message='查场馆和账单',current_time='2026-12-17',summary='',history=[],state=state,max_new_tasks=4,remaining_rounds=3)
    with pytest.raises(AppError) as error: await service.decide(request,EvidenceRegistry())
    assert error.value.code=='PLANNER_DECISION_INVALID'


async def test_compose_timeout_uses_fixed_renderer_without_actions():
    state=initial_state()
    state=state.model_copy(update={'goals':[g.model_copy(update={'assessment':g.assessment.model_copy(update={'status':'unable_to_complete'})}) for g in state.goals]})
    service=PlannerLoopService(Model(None),Settings(_env_file=None))
    answer=await service.compose(state,'查询','unable_to_complete')
    assert answer.composition_status=='deterministic_fallback'
    assert '无法' in answer.content or '未完成' in answer.content


async def test_compose_includes_structured_clarification_in_visible_answer():
    class ClarifyingModel(Model):
        async def compose_answer(self,request):
            return dict(sections=[dict(goal_ids=['g1','g2'],text='请补充信息。')],
                user_requests=[dict(kind='clarification',goal_ids=['g1'],
                    missing_fields=['venue_id'],question='请问你想预约哪个场馆？')])
    state=initial_state()
    answer=await PlannerLoopService(ClarifyingModel(None),Settings(_env_file=None)).compose(state,'预约并查账单','needs_clarification')
    assert '请问你想预约哪个场馆？' in answer.content
    assert answer.user_requests[0].missing_fields==['venue_id']


async def test_oversize_composition_keeps_failure_confirmation_and_missing_input_notices():
    class LongModel(Model):
        async def compose_answer(self,request):
            return dict(sections=[dict(goal_ids=['g1','g2'],text='长'*8000) for _ in range(2)])
    state=initial_state()
    assignments=[TaskAssignment(task_id=f't{i}',ordinal=i,round_no=1,agent_id=agent,goal_ids=[f'g{i}'],
        purpose=purpose,objective='处理',request_excerpt='处理') for i,agent,purpose in
        [(1,'venue_agent','prepare_reservation'),(2,'billing_agent','query_bills')]]
    reports=[TaskReport(task_id='t1',round_no=1,agent_id='venue_agent',goal_ids=['g1'],execution_status='completed',
        outcome='pending_confirmation',answer='预览已保存。',preview_ids=['saved-preview'],elapsed_ms=0),
        TaskReport(task_id='t2',round_no=1,agent_id='billing_agent',goal_ids=['g2'],execution_status='failed',
            outcome=None,error=dict(code='QUERY_FAILED',message='账单服务暂时不可用。'),elapsed_ms=0,
            unresolved_items=[dict(code='missing_input',goal_id='g2',missing_fields=['bill_type'],message='请提供账单类型。')])]
    value=state.model_dump()
    value['rounds']=[RoundSnapshot(round_no=1,task_ids=['t1','t2']).model_dump()]
    value['tasks']=[TaskSnapshotV4(assignment=a,status=r.execution_status,report=r).model_dump() for a,r in zip(assignments,reports)]
    value['goals'][0]['assessment']['status']='awaiting_confirmation'
    value['goals'][1]['assessment']['status']='needs_clarification'
    state=PlannerLoopMetadata.model_validate(value)
    answer=await PlannerLoopService(LongModel(None),Settings(_env_file=None)).compose(state,'处理','needs_clarification')
    assert answer.composition_status=='deterministic_fallback'
    assert len(answer.content.encode())<=32768
    assert '独立确认' in answer.content
    assert '账单服务暂时不可用。' in answer.content
    assert '请提供账单类型。' in answer.content and 'bill_type' in answer.content
    assert answer.preview_ids==['saved-preview']


@pytest.mark.parametrize('message',['只查预约记录和账单，不要预约','查场馆，别创建预约，并查账单'])
async def test_negated_preview_cannot_be_authorized_by_keyword(message):
    state=initial_state()
    model=Model(dict(decision='continue',reason_code='initial_plan',
        proposed_goals=[dict(goal_id=g.goal_id,intent=g.intent,request_excerpt=message,objective='处理',
            completion_criteria=[dict(kind='preview_ready',output_type='business_preview') if g.intent=='venue' else dict(kind='query_result_available',output_type='bill_summary')]) for g in state.goals],
        goal_assessments=[dict(goal_id=g.goal_id) for g in state.goals],next_tasks=[dict(goal_ids=['g1'],agent_id='venue_agent',purpose='prepare_reservation',objective='预览',request_excerpt=message)]))
    request=PlannerLoopRequest(message=message,current_time='2026-12-17',summary='',history=[],state=state,max_new_tasks=4,remaining_rounds=3)
    with pytest.raises(AppError) as error: await PlannerLoopService(model,Settings(_env_file=None)).decide(request,EvidenceRegistry())
    assert error.value.code=='PLANNER_DECISION_INVALID'
