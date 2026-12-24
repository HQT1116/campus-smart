"""v5 lifecycle rules preserve terminal snapshots and never replay execution."""
from copy import deepcopy
from app.core.errors import AppError
from app.schemas.chat_metadata import decode_chat_metadata


def invalid(): raise AppError('ORCHESTRATION_STATE_INVALID','运行状态变更无效。',409)


def validate_transition(previous,current):
    before=decode_chat_metadata(previous)
    after=decode_chat_metadata(current)
    if after.schema_version!=5 or before.routing!=after.routing: invalid()
    if before.execution_kind!=after.execution_kind:
        if before.execution_kind!='single' or before.state.execution.status!='pending' or before.state.agent_id is not None: invalid()
        return
    if before.execution_kind=='planner_loop':
        from app.services.planner_loop_state_v5 import validate_transition as validate
        return validate(before.state.model_dump(),after.state.model_dump())
    if before.execution_kind=='independent_parallel':
        from app.repositories.chat import validate_metadata_transition
        return validate_metadata_transition(before.state.model_dump(),after.state.model_dump())
    old,new=before.state.execution,after.state.execution
    if old.status in ('completed','failed','interrupted','skipped') and before!=after: invalid()
    if old.agent_id and (old.agent_id,old.effective_mode)!=(new.agent_id,new.effective_mode): invalid()
    if old.status=='running' and new.status=='pending': invalid()
    if before.state.academic and after.state.academic:
        if before.state.academic.sources!=after.state.academic.sources: invalid()


def interrupt_metadata(value,status,code,elapsed=None):
    value=decode_chat_metadata(value).model_dump()
    state=value['state']
    if value['execution_kind']=='planner_loop':
        from app.services.planner_loop_state_v5 import interrupt_metadata as interrupt
        value['state']=interrupt(state,status,code)
    elif value['execution_kind']=='independent_parallel':
        from app.schemas.orchestration_v5 import MultiAgentMessageMetadata
        o=state['orchestration']
        if o['planning_status'] in ('pending','running'): o['planning_status']=status
        o.update(aggregate_status=status,error=dict(code=code or 'RUN_INTERRUPTED',message='本轮已停止。'))
        for task in o['tasks']:
            if task['status'] in ('queued','running'):
                task.update(status='interrupted',elapsed_ms=0,error=dict(code=code or 'RUN_INTERRUPTED',message='本事项已中断。'))
                for name in ('academic','knowledge'):
                    if task.get(name): task[name]['cited_source_ids']=[]
        state['answer_status']=status
        value['state']=MultiAgentMessageMetadata.model_validate(state).model_dump()
    else:
        state['answer_status']=status
        state['execution'].update(status=status,error_code=code,elapsed_ms=max(0,elapsed or state['execution']['elapsed_ms'] or 0))
    return decode_chat_metadata(value).model_dump()
