"""Authorized UI projection; execution bindings and raw tool data stay server-side."""
from copy import deepcopy


def public_metadata(value):
    if value and value.get('schema_version')==5:
        value=deepcopy(value)
        if value['execution_kind']=='planner_loop':
            state=value['state']
            state['schema_version']=4
            state=public_metadata(state)
            state['schema_version']=5
            value['state']=state
        return value
    if not value or value.get('schema_version')!=4: return value
    value=deepcopy(value)
    for task in value['tasks']:
        task['assignment']={k:v for k,v in task['assignment'].items()
            if k in ('task_id','ordinal','round_no','goal_ids','agent_id','purpose','objective')}
        if task['report']: task['report'].pop('outputs',None)
    for goal in value['goals']:
        if goal['spec']: goal['spec'].pop('request_excerpt',None)
    return value
