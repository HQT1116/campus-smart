import pytest
from pydantic import ValidationError
from app.schemas.agent_runtime import ActionAdapter,OutputAdapter


def test_memory_search_is_typed_and_cannot_be_domain_output():
    action=ActionAdapter.validate_python({'kind':'memory_search','arguments':{'query':'以前的偏好'}})
    assert action.arguments.top_k==3
    with pytest.raises(ValidationError): ActionAdapter.validate_python({'kind':'memory_search','arguments':{'query':'x','user_id':'foreign'}})
    with pytest.raises(ValidationError): OutputAdapter.validate_python({'output_id':'o1','type':'memory','data':{}})


async def test_react_active_search_delivers_only_private_observation_and_safe_step():
    from test_react_runtime import Model,Audit,context
    from test_memory_repository import memory_settings
    from app.services.react_runtime import ReActRuntime
    from app.schemas.agent_runtime import TaskAssignment
    from app.schemas.memory import MemorySearchResult,MemoryHit
    class Search:
        calls=0
        async def revalidate(self,ctx,results,prepared): return results
        async def search(self,ctx,consumer,args,prepared):
            self.calls+=1
            return MemorySearchResult(status='matched',items=[MemoryHit(memory_id='m',kind='preference',text='偏好简短回答',record_version=1,
                source_conversation_id='old',source_message_ids=['u'],source_time='2026-12-17T00:00:00Z')])
    search=Search();audit=Audit()
    model=Model([dict(kind='memory_search',arguments={'query':'回答长度偏好'}),dict(kind='finish',proposed_outcome='answered',answer='简短说明。')])
    task=TaskAssignment(task_id='t1',ordinal=1,round_no=1,goal_ids=['g1'],agent_id='general_agent',purpose='answer',objective='解释',request_excerpt='解释')
    runtime=ReActRuntime(model,None,None,audit,None,memory_settings(),memory_search=search)
    snapshots=[]
    async def emit(kind,payload): snapshots.append(payload)
    report=await runtime.run_task(task,context(),emit)
    assert not model.requests[0].memory_observations
    assert model.requests[1].memory_observations[0].items[0].historical_only
    assert report.outputs==[] and report.evidence_refs==[]
    assert audit.actions['1']['kind']=='tool' and audit.actions['1']['name']=='search_memory'
    assert all('偏好简短回答' not in str(snapshot) for snapshot in snapshots)
