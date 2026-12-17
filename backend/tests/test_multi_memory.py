import asyncio
from app.core.config import Settings
from app.adapters.memory import RedisMemoryStore
from app.services.memory import MemoryService
from app.schemas.orchestration import TaskSpec


async def test_prepared_memory_is_loaded_once_and_rendering_is_isolated():
    class Repo:
        loads=0
        async def state(self,*args):
            self.loads+=1
            return dict(context_version=3,summary_text='未确认的预览',summary_through_seq=0)
        async def completed_count(self,*args): return 2
        async def completed(self,*args,**kwargs):
            return [dict(role='user',content='旧问题',seq=1,run_id='old'),dict(role='assistant',content='旧回答',seq=2,run_id='old')]
    cfg=Settings(_env_file=None)
    repo=Repo()
    memory=MemoryService(repo,RedisMemoryStore(cfg),None,cfg)
    prepared=await memory.prepare('u','c','r')
    tasks=[TaskSpec(task_id=f't{i}',ordinal=i,intent=k,agent_id=k+'_agent',request_excerpt=q,objective=q)
           for i,(k,q) in enumerate([('venue','查场馆'),('billing','查账单')],1)]
    a,b=await asyncio.gather(*(memory.build('u','c','原始多事项','r',tools=True,prepared=prepared,task=t) for t in tasks))
    assert repo.loads==1 and prepared.context_version==3
    assert '查场馆' in a[0]['content'] and '查账单' in b[0]['content']
    a[1]['content']='mutated'
    assert b[1]['content']!='mutated'
    history=await memory.retrieval_history('u','c',prepared=prepared)
    assert history[-1]['content']=='旧回答' and repo.loads==1
