"""Validated, version-aware authorization view; never written back as metadata."""
def authorize_v5_action(value,task_id,kind,name,*,internal_step=False):
    if value.get('schema_version')!=5: return
    from app.core.errors import AppError
    from app.schemas.chat_metadata import decode_chat_metadata
    from app.schemas.agent_runtime_v5 import PURPOSES
    from app.schemas.agent_v5 import AGENT_TOOLS
    metadata=decode_chat_metadata(value)
    if metadata.execution_kind=='planner_loop':
        task=next((t for t in metadata.state.tasks if t.assignment.task_id==task_id and t.status=='running'),None)
        allowed=PURPOSES[task.assignment.purpose][1] if task else frozenset()
    elif metadata.execution_kind=='independent_parallel':
        task=next((t for t in metadata.state.orchestration.tasks if t.task_id==task_id and t.status=='running'),None)
        allowed=AGENT_TOOLS[task.agent_id] if task else frozenset()
    else:
        task=metadata.state.execution if task_id is None and metadata.state.execution.status=='running' else None
        allowed=AGENT_TOOLS.get(task.agent_id,frozenset()) if task else frozenset()
    valid=task is not None and ((kind=='tool' and name in allowed) or (kind=='retrieve' and name=='knowledge_search' and 'knowledge_search' in allowed) or (kind=='finish' and name=='finish'))
    # Knowledge retrieval is intentionally absent from the legacy model tool list.
    if task and kind in ('tool','retrieve') and name in ('knowledge_search','knowledge_read'):
        agent=task.assignment.agent_id if metadata.execution_kind=='planner_loop' else task.agent_id
        valid=agent=='knowledge_agent'
    if internal_step and task and kind=='tool' and name in ('search_memory','read_memory_source','query_chat_history','retrieve_memory'):
        valid=True
    if not valid: raise AppError('TOOL_TASK_INVALID','工具或步骤超出当前任务权限。',409)


def authorization_state(value):
    if value.get('schema_version')!=5: return value
    from app.schemas.chat_metadata import decode_chat_metadata
    metadata=decode_chat_metadata(value)
    state=metadata.state.model_dump()
    if metadata.execution_kind=='planner_loop': state['schema_version']=4
    elif metadata.execution_kind=='independent_parallel': state['schema_version']=3
    else:
        state['schema_version']=2
        state['routing']=metadata.routing.model_dump()
    return state
