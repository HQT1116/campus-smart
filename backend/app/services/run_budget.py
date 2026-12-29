"""Per-run reservations inherited by concurrent workers through ContextVar."""
import asyncio
from contextvars import ContextVar
from time import monotonic
from app.core.errors import AppError

current_budget = ContextVar('campus_run_budget',default=None)
worker_request = ContextVar('campus_worker_request',default=False)
current_memory_context = ContextVar('campus_memory_context',default=None)
current_memory_emit = ContextVar('campus_memory_emit',default=None)
current_prepared_memory = ContextVar('campus_prepared_memory',default=None)


async def reserve_model_request():
    budget=current_budget.get()
    if budget is not None: await budget.reserve_llm()


class RunBudgetState:
    def __init__(self,llm_limit,action_limit,deadline):
        self.llm_limit,self.action_limit,self.deadline=llm_limit,action_limit,deadline
        self.llm_calls=self.action_calls=0
        self.planner_retries=0
        self.lock=asyncio.Lock()
        self.read_attempts={}
        self.successful_reads=set()
        self.worker_reserve=2
        self.previews=set()
        self.compaction_attempted=False
        self.profile_attempted=False
        self.memory_calls=0
        self.memory_consumers={}
        self.recall_decisions={}
        self.memory_observations={}
        self.memory_recalled={}
        self.memory_start_recalled={}
        self.memory_source_calls=0
        self.memory_source_consumers={}
        self.memory_history_calls=0
        self.memory_history_consumers={}
        self.history_cursors={}
        self.history_queries={}
        self.memory_retrieval_calls=0
        self.memory_retrieval_consumers={}
        self.retrieval_cursors={}
        self.retrieval_queries={}

    def ensure_time(self):
        if monotonic()>=self.deadline: raise AppError('ORCHESTRATION_BUDGET_EXHAUSTED','本轮执行时间已用完。',503)

    async def reserve_llm(self):
        async with self.lock:
            self.ensure_time()
            limit=self.llm_limit-(self.worker_reserve if worker_request.get() else 0)
            if self.llm_calls>=limit: raise AppError('ORCHESTRATION_BUDGET_EXHAUSTED','本轮模型额度已用完。',503)
            self.llm_calls+=1

    async def reserve_action(self):
        async with self.lock:
            self.ensure_time()
            if self.action_calls>=self.action_limit: raise AppError('ORCHESTRATION_BUDGET_EXHAUSTED','本轮工具额度已用完。',503)
            self.action_calls+=1

    async def reserve_memory(self,consumer,run_limit,consumer_limit):
        async with self.lock:
            self.ensure_time()
            used=self.memory_consumers.get(consumer,0)
            if self.memory_calls>=run_limit or used>=consumer_limit or self.action_calls>=self.action_limit: return False
            self.memory_calls+=1
            self.memory_consumers[consumer]=used+1
            self.action_calls+=1
            return True

    async def reserve_memory_source(self,consumer,run_limit,consumer_limit):
        async with self.lock:
            self.ensure_time()
            used=self.memory_source_consumers.get(consumer,0)
            if self.memory_source_calls>=run_limit or used>=consumer_limit or self.action_calls>=self.action_limit: return False
            self.memory_source_calls+=1
            self.memory_source_consumers[consumer]=used+1
            self.action_calls+=1
            return True

    async def reserve_memory_history(self,consumer,run_limit,consumer_limit):
        async with self.lock:
            self.ensure_time()
            used=self.memory_history_consumers.get(consumer,0)
            if self.memory_history_calls>=run_limit or used>=consumer_limit or self.action_calls>=self.action_limit: return False
            self.memory_history_calls+=1
            self.memory_history_consumers[consumer]=used+1
            self.action_calls+=1
            return True

    async def reserve_retrieval(self,consumer,run_limit,consumer_limit):
        async with self.lock:
            self.ensure_time()
            used=self.memory_retrieval_consumers.get(consumer,0)
            if self.memory_retrieval_calls>=run_limit or used>=consumer_limit or self.action_calls>=self.action_limit: return False
            self.memory_retrieval_calls+=1
            self.memory_retrieval_consumers[consumer]=used+1
            self.action_calls+=1
            return True

    async def reserve_read(self,key):
        async with self.lock:
            if key in self.successful_reads or self.read_attempts.get(key,0)>=2: raise AppError('ORCHESTRATION_NO_PROGRESS','同一查询已完成或达到重试上限。',503)
            self.read_attempts[key]=self.read_attempts.get(key,0)+1

    async def finish_read(self,key,succeeded):
        async with self.lock:
            if succeeded: self.successful_reads.add(key)

    async def reserve_preview(self,kind):
        async with self.lock:
            if kind in self.previews: raise AppError('ORCHESTRATION_NO_PROGRESS','本轮已准备过该类预览，请核对已保存状态。',409)
            self.previews.add(kind)
