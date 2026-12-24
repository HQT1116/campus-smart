from time import monotonic
import pytest
from app.core.config import Settings
from app.schemas.agent import AgentContext
from app.schemas.agent_v5 import RoutingSummary
from app.schemas.orchestration import PreparedMemory
from app.services.planner_v5 import PlannerService
from app.services.planner_loop_orchestration_v5 import PlannerLoopOrchestrator
from app.services.planner_loop_v5 import PlannerLoopService
from test_academic_contracts import route_data
from test_planner_loop_orchestration import Repo,Memory


def context():
    return AgentContext(user_id='u',conversation_id='c',run_id='r',user_message_id='um',assistant_message_id='am',
        message='查询',deadline=monotonic()+120)


def route(): return RoutingSummary.model_validate({k:v for k,v in route_data().items() if k in RoutingSummary.model_fields})


async def test_m1_five_targets_require_split_without_model_or_tools():
    class Model:
        async def plan_tasks(self,*args): pytest.fail('five targets must be rejected before model')
    result=await PlannerService(Model(),Settings(_env_file=None)).plan(context(),route(),PreparedMemory(0,'',()))
    assert result.decision=='needs_split' and not result.tasks


async def test_m2a_five_goals_are_processed_in_bounded_batches():
    from app.schemas.agent_runtime_v5 import TaskReport
    class Model:
        async def decide_loop(self,request):
            state=request.state;index=len(state.rounds)
            intents={g.goal_id:g.intent for g in state.goals}
            remaining=state.goals[:4] if index==0 else state.goals[4:] if index==1 else []
            purposes=dict(general='answer',knowledge='retrieve_evidence',venue='query_venues',billing='query_bills',academic='research_papers')
            return dict(decision='continue' if remaining else 'unable_to_complete',
                reason_code='initial_plan' if index==0 else 'additional_evidence_required' if remaining else 'unsupported_capability',
                proposed_goals=[dict(goal_id=g.goal_id,intent=g.intent,request_excerpt='查询',objective='查询',
                    completion_criteria=[dict(kind='answer_available' if g.intent=='general' else 'evidence_available' if g.intent in ('knowledge','academic') else 'query_result_available',
                        output_type='venue_list' if g.intent=='venue' else 'bill_summary' if g.intent=='billing' else None)]) for g in state.goals] if index==0 else [],
                goal_assessments=[dict(goal_id=g.goal_id,status='pending' if remaining else 'unable_to_complete') for g in state.goals],
                next_tasks=[dict(goal_ids=[g.goal_id],agent_id=g.intent+'_agent',purpose=purposes[g.intent],objective='查询',request_excerpt='查询',
                    search_query='查询' if g.intent in ('knowledge','academic') else None) for g in remaining])
        async def compose_answer(self,*args): raise TimeoutError()
    class Runtime:
        async def run_task(self,assignment,ctx,emit):
            return TaskReport(task_id=assignment.task_id,round_no=assignment.round_no,agent_id=assignment.agent_id,
                goal_ids=assignment.goal_ids,execution_status='completed',outcome='unable_to_complete',answer='无法完成',elapsed_ms=0,
                unresolved_items=[dict(code='unsupported_capability',goal_id=assignment.goal_ids[0],message='范围限制')])
    cfg=Settings(_env_file=None);repo=Repo()
    service=PlannerLoopOrchestrator(PlannerLoopService(Model(),cfg),Runtime(),Memory(),repo,cfg)
    events=[event async for event in service.stream(context(),route())]
    state=service.metadata
    assert len(state.goals)==5 and len(state.tasks)==5 and len(state.rounds)==2
    assert all(len(r.task_ids)<=4 for r in state.rounds)
    assert all(m['schema_version']==5 and m['execution_kind']=='planner_loop' for m in repo.saved)
    assert events[-1].type=='message_delta'
