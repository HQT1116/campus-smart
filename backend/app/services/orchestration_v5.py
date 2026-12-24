"""One coordinator owns snapshots; bounded workers never write parent state."""
import asyncio
from time import monotonic
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from app.core.errors import AppError
from app.schemas.agent_v5 import KnowledgeMetadata,RoutingSummary
from app.schemas.orchestration_v5 import (MultiAgentMessageMetadata,TaskSnapshot,TaskExecutionContext,
    TaskUsage,SafeError,ChatEvent)
from app.services.aggregation import ResultRenderer
from app.services.planner import PROMPTS


class ToolBudget:
    def __init__(self,limit): self.remaining,self.lock=limit,asyncio.Lock()
    async def reserve(self):
        async with self.lock:
            if self.remaining<=0:
                raise AppError('MULTI_AGENT_TOOL_LIMIT','本轮工具额度已用完，请缩小问题范围。',400)
            self.remaining-=1


FATAL_CODES={'RUN_EXPIRED','CONVERSATION_NOT_FOUND','RUN_NOT_FOUND','TOOL_TASK_INVALID','TOOL_CALL_NOT_FOUND',
             'DATABASE_UNAVAILABLE','RESULT_PERSIST_FAILED','TOOL_AUDIT_UNAVAILABLE','ORCHESTRATION_STATE_INVALID'}


def safe_task_error(exc):
    code=exc.code if isinstance(exc,AppError) else 'TASK_TIMEOUT' if isinstance(exc,TimeoutError) else 'AGENT_UNAVAILABLE'
    messages={
        'TASK_TIMEOUT':'本事项处理超时，请稍后单独重试。',
        'TASK_NOT_STARTED':'本轮时间不足，本事项尚未执行，请单独发送。',
        'TASK_RESULT_LIMIT':'本事项结果超过容量，请缩小范围后重试。',
        'MULTI_AGENT_TOOL_LIMIT':'本轮工具额度已用完，请单独发送剩余事项。',
        'RAG_NOT_CONFIGURED':'校园资料服务尚未配置，本事项未完成。',
        'AGENT_NOT_CONFIGURED':'校园服务查询尚未启用，本事项未完成。',
        'AGENT_RESPONSE_INVALID':'本事项结果未通过校验，请单独重试。',
    }
    return SafeError(code=code,message=messages.get(code,'本事项处理失败，请稍后单独重试。'))


class MultiAgentOrchestrator:
    def __init__(self,planner,executor,memory,repo,settings,tool_repo=None):
        self.planner,self.executor,self.memory,self.repo,self.settings=planner,executor,memory,repo,settings
        self.tool_repo=tool_repo
        self._metadata=None
        self._committed=None
        self.rendered=None

    def new_run(self):
        return MultiAgentOrchestrator(self.planner,self.executor,self.memory,self.repo,self.settings,self.tool_repo)

    @property
    def metadata(self):
        return MultiAgentMessageMetadata.model_validate(self._metadata) if self._metadata else None

    @property
    def committed_metadata(self):
        return MultiAgentMessageMetadata.model_validate(self._committed) if self._committed else None

    async def _save(self,context):
        value=self.metadata.model_dump()
        from app.schemas.chat_metadata_v5 import wrap_parallel
        await self.repo.save_metadata(context.user_id,context.conversation_id,context.run_id,wrap_parallel(value))
        # Keep a separate validated copy. An uncommitted candidate must never be saved by failure cleanup.
        self._committed=MultiAgentMessageMetadata.model_validate(value).model_dump()
        self._metadata=value

    def _replace_task(self,snapshot):
        self._metadata['orchestration']['tasks'][snapshot.ordinal-1]=snapshot.model_dump()
        self._metadata['preview_ids']=list(dict.fromkeys(p for t in self._metadata['orchestration']['tasks'] for p in t['preview_ids']))

    async def _recover_previews(self,context,spec):
        if self.tool_repo is None or spec.agent_id not in ('venue_agent','billing_agent'): return []
        ids=await self.tool_repo.list_task_preview_ids(context.user_id,context.conversation_id,context.run_id,spec.task_id)
        if not ids: return []
        rows=await self.tool_repo.list_for_runs(context.user_id,context.conversation_id,[context.run_id])
        tool_ids=[t['tool_call_id'] for t in rows.get(context.run_id,[]) if t.get('task_id')==spec.task_id]
        valid=[]
        for preview in ids[:4]:
            try:
                await self.repo.validate_agent_previews(context.user_id,context.conversation_id,context.run_id,
                    spec.agent_id,[preview],tool_ids,task_id=spec.task_id)
                valid.append(preview)
            except AppError as exc:
                if exc.code!='AGENT_RESPONSE_INVALID': raise
        return valid

    async def stream(self,context,route):
        self._metadata=MultiAgentMessageMetadata(routing=RoutingSummary.from_route(route)).model_dump()
        await self._save(context)
        yield ChatEvent(type='planning_start',payload={'strategy':'independent_parallel'})
        prepared=await self.memory.prepare(context.user_id,context.conversation_id,context.run_id)
        self._metadata['orchestration']['memory_context_version']=prepared.context_version
        plan=await self.planner.plan(context,route,prepared)
        o=self._metadata['orchestration']
        o.update(planning_status='completed',plan_decision=plan.decision,plan_reason_code=plan.reason_code,
            aggregate_status='running' if plan.decision=='execute' else 'skipped',
            tasks=[TaskSnapshot(**t.model_dump(exclude={'request_excerpt','objective'})).model_dump() for t in plan.tasks])
        self._metadata['usage_breakdown']['tasks']=[TaskUsage(task_id=t.task_id).model_dump() for t in plan.tasks]
        if plan.decision!='execute': self._metadata['answer_status']=plan.decision
        await self._save(context)
        yield ChatEvent(type='plan_result',payload={'decision':plan.decision,'reason_code':plan.reason_code,
            'tasks':[t.model_dump(include={'task_id','ordinal','intent','agent_id'}) for t in plan.tasks]})
        if plan.decision!='execute':
            from app.services.aggregation import RenderedResult
            self.rendered=RenderedResult(PROMPTS[plan.reason_code],'skipped',plan.decision,())
            yield ChatEvent(type='message_delta',payload={'content':self.rendered.content})
            return
        queue=asyncio.Queue(maxsize=32)
        semaphore=asyncio.Semaphore(self.settings.multi_agent_max_concurrency)
        quota=ToolBudget(self.settings.multi_agent_max_tool_calls)
        cutoff=context.deadline-self.settings.multi_agent_finalize_reserve_seconds

        async def worker(spec):
            began=None
            source=None
            content=''
            knowledge=None
            academic=None
            try:
                async with semaphore:
                    if monotonic()>=cutoff:
                        raise AppError('TASK_NOT_STARTED','时间不足。',503)
                    ack=asyncio.get_running_loop().create_future()
                    await queue.put(('start',spec,ack))
                    await ack
                    began=monotonic()
                    deadline=min(cutoff,began+self.settings.multi_agent_task_timeout_seconds)
                    scoped=context.model_copy(update={'deadline':deadline})
                    task_context=TaskExecutionContext(spec,prepared,quota)
                    source=self.executor.stream(scoped,spec.agent_id,task_context=task_context)
                    result=None
                    async with asyncio.timeout_at(deadline):
                        async for event in source:
                            if event.kind=='text_delta': content+=event.content
                            elif event.kind=='retrieval_result':
                                knowledge=KnowledgeMetadata(knowledge_base_revision=event.knowledge_base_revision,
                                    sources=event.sources,degraded_steps=event.degraded_steps).model_dump()
                                await queue.put(('retrieval',spec,event))
                            elif event.kind=='academic_result':
                                academic=event.academic.model_dump()
                                await queue.put(('academic',spec,event))
                            elif event.kind in ('tool_start','tool_result'):
                                await queue.put(('tool',spec,event))
                            else: result=event.result
                    if result is None: raise AppError('AGENT_RESPONSE_INVALID','结果无效。',503)
                    if academic: academic['cited_source_ids']=result.cited_source_ids
                    if knowledge:
                        knowledge.update(answer_status='answered' if result.answer_status=='answered' else 'insufficient_evidence',
                            cited_source_ids=result.cited_source_ids)
                    try:
                        snapshot=TaskSnapshot(**spec.model_dump(exclude={'request_excerpt','objective'}),status='completed',
                            content=content,knowledge=knowledge,academic=academic,answer_status=result.answer_status,preview_ids=result.preview_ids,
                            elapsed_ms=round((monotonic()-began)*1000))
                    except ValidationError:
                        raise AppError('TASK_RESULT_LIMIT','结果超过容量。',503) from None
                    await queue.put(('result',spec,snapshot))
            except asyncio.CancelledError: raise
            except Exception as exc:
                if isinstance(exc,SQLAlchemyError) or (isinstance(exc,AppError) and exc.code in FATAL_CODES):
                    await queue.put(('fatal',spec,exc))
                    return
                error=safe_task_error(exc)
                await queue.put(('failure',spec,(error,round((monotonic()-began)*1000) if began else 0)))
            finally:
                if source is not None: await source.aclose()

        workers=[asyncio.create_task(worker(t)) for t in plan.tasks]
        remaining=len(workers)
        activities={}
        try:
            while remaining:
                kind,spec,data=await queue.get()
                if kind=='fatal': raise data
                if kind=='start':
                    snapshot=TaskSnapshot.model_validate({**self._metadata['orchestration']['tasks'][spec.ordinal-1],'status':'running'})
                    self._replace_task(snapshot)
                    await self._save(context)
                    if not data.done(): data.set_result(None)
                    yield ChatEvent(type='task_start',payload={'task_id':spec.task_id,'agent_id':spec.agent_id})
                elif kind=='tool':
                    activities[data.activity.tool_call_id]=data.activity.model_dump()
                    yield ChatEvent(type=data.kind,payload=data.activity.model_dump())
                elif kind=='academic':
                    yield ChatEvent(type='academic_result',payload={'task_id':spec.task_id,'academic':data.academic.model_dump()})
                elif kind=='retrieval':
                    knowledge=KnowledgeMetadata(knowledge_base_revision=data.knowledge_base_revision,sources=data.sources,
                        degraded_steps=data.degraded_steps).model_dump()
                    old=self._metadata['orchestration']['tasks'][spec.ordinal-1]
                    try:
                        snapshot=TaskSnapshot.model_validate({**old,'knowledge':knowledge})
                    except ValidationError:
                        # Oversized evidence is rejected by worker's final snapshot; never persisted as valid output.
                        continue
                    self._replace_task(snapshot)
                    await self._save(context)
                    yield ChatEvent(type='task_retrieval_result',payload={'task_id':spec.task_id,'agent_id':spec.agent_id,
                        'retrieval':data.model_dump(exclude={'kind'})})
                else:
                    active=[a for a in activities.values() if a['task_id']==spec.task_id and a['status']=='running']
                    if active and self.tool_repo:
                        rows=await self.tool_repo.settle_task(context.user_id,context.conversation_id,context.run_id,spec.task_id)
                        by_id={r['tool_call_id']:r for r in rows}
                        for activity in active:
                            row=by_id.get(activity['tool_call_id'])
                            if not row or row['status']=='running':
                                raise AppError('TOOL_AUDIT_UNAVAILABLE','工具审计状态未确认，本轮已停止。',503)
                            activities[row['tool_call_id']]=row
                            yield ChatEvent(type='tool_result',payload=row)
                    if kind=='failure':
                        error,elapsed=data
                        previews=await self._recover_previews(context,spec)
                        old=self._metadata['orchestration']['tasks'][spec.ordinal-1]
                        knowledge=old.get('knowledge') if error.code!='TASK_RESULT_LIMIT' else None
                        snapshot=TaskSnapshot(**spec.model_dump(exclude={'request_excerpt','objective'}),status='failed',
                            error=error,elapsed_ms=elapsed,knowledge=knowledge,preview_ids=previews)
                    else: snapshot=data
                    self._replace_task(snapshot)
                    await self._save(context)
                    remaining-=1
                    yield ChatEvent(type='task_result' if kind=='result' else 'task_error',payload={'task':snapshot.model_dump()})
            self.rendered=ResultRenderer().render(tuple(self.metadata.orchestration.tasks))
            self._metadata['orchestration']['aggregate_status']=self.rendered.aggregate_status
            self._metadata['answer_status']=self.rendered.answer_status
            await self._save(context)
            if self.rendered.aggregate_status=='failed':
                raise AppError('MULTI_AGENT_ALL_TASKS_FAILED','本轮各事项均未完成，请查看失败事项后分别重试。',503)
            yield ChatEvent(type='message_delta',payload={'content':self.rendered.content})
        finally:
            for task in workers: task.cancel()
            await asyncio.gather(*workers,return_exceptions=True)
