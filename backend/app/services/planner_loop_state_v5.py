"""Pure metadata transitions shared by persistence, cancellation and lease recovery."""
from app.core.errors import AppError
from app.schemas.planner_loop_v5 import PlannerLoopMetadata


def validate_transition(previous,current):
    def invalid(): raise AppError('ORCHESTRATION_STATE_INVALID','多轮任务状态变更无效。',409)
    if not current or current.get('schema_version')!=5 or previous['routing']!=current['routing']: invalid()
    before,after=PlannerLoopMetadata.model_validate(previous),PlannerLoopMetadata.model_validate(current)
    if len(after.tasks)<len(before.tasks) or len(after.rounds)<len(before.rounds): invalid()
    for old,new in zip(before.rounds,after.rounds):
        if (old.round_no,old.plan_status,old.task_ids)!=(new.round_no,new.plan_status,new.task_ids): invalid()
        if old.review_status!='pending' and old!=new: invalid()
    for old,new in zip(before.goals,after.goals):
        if (old.goal_id,old.intent)!=(new.goal_id,new.intent) or (old.spec is not None and old.spec!=new.spec): invalid()
        if old.assessment.status=='satisfied' and new.assessment.status!='satisfied': invalid()
    for old,new in zip(before.tasks,after.tasks):
        if old.assignment!=new.assignment: invalid()
        if old.status in ('completed','failed','interrupted') and old!=new: invalid()
        if old.status=='running' and new.status=='pending': invalid()
        if len(new.steps)<len(old.steps): invalid()
        for a,b in zip(old.steps,new.steps):
            if a.status!='running' and a!=b: invalid()
    if previous.get('termination') and previous!=current: invalid()
    old_e={e.evidence_id:e for e in before.evidence}
    new_e={e.evidence_id:e for e in after.evidence}
    if any(new_e.get(k)!=v for k,v in old_e.items()): invalid()


def interrupt_metadata(value,status,code):
    value=PlannerLoopMetadata.model_validate(value).model_dump()
    if value['termination']: return value
    error=dict(code=code or 'RUN_INTERRUPTED',message='本轮已停止，请查看保留结果。')
    for task in value['tasks']:
        if task['status'] in ('pending','running'):
            assignment=task['assignment']
            task.update(status='interrupted',report=dict(schema_version=1,task_id=assignment['task_id'],
                round_no=assignment['round_no'],agent_id=assignment['agent_id'],goal_ids=assignment['goal_ids'],
                execution_status='interrupted',outcome=None,answer='',outputs=[],evidence_refs=[],unresolved_items=[],
                preview_ids=[],error=error,elapsed_ms=0))
            for step in task['steps']:
                if step['status']=='running': step.update(status='interrupted',error_code=error['code'])
    for round_ in value['rounds']:
        if round_['review_status']=='pending': round_['review_status']='interrupted'
    for goal in value['goals']:
        if goal['assessment']['status']=='pending': goal['assessment']['status']='unable_to_complete'
    value['termination']=dict(decision='unable_to_complete',reason_code='budget_exhausted',
        resolved=all(g['assessment']['status'] in ('satisfied','condition_not_met') for g in value['goals']),
        partial=any(t['status']=='completed' for t in value['tasks']),error=error)
    return PlannerLoopMetadata.model_validate(value).model_dump()
