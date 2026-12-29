"""A single coordinator commits batches, steps, reports and final composition."""
import asyncio
from time import monotonic
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import AppError
from app.schemas.agent_v5 import RoutingSummary
from app.schemas.agent_runtime_v5 import TaskRunContext, TaskReport
from app.schemas.planner_loop_v5 import (PlannerLoopMetadata,GoalSnapshot,GoalAssessment,PlannerLoopRequest,
    TaskSnapshotV4,RoundSnapshot,StepSnapshot,Termination)
from app.services.agent_results import EvidenceRegistry,BindingRegistry,TaskLedger,now_iso
from app.services.run_budget import RunBudgetState,current_budget,worker_request
from app.services.orchestration import FATAL_CODES
from app.services.planner_recovery import RECOVERABLE,assess_committed_goals


class PlannerLoopOrchestrator:
    def __init__(self,planner,runtime,memory,repo,settings,tool_repo=None,step_repo=None):
        self.planner,self.runtime,self.memory,self.repo,self.settings=planner,runtime,memory,repo,settings
        self.tool_repo,self.step_repo=tool_repo,step_repo
        self._metadata=self._committed=None

    def new_run(self):
        from app.services.react_runtime_v5 import ReActRuntime
        runtime=self.runtime
        if isinstance(runtime,ReActRuntime):
            original=runtime
            runtime=ReActRuntime(runtime.model,runtime.tools,runtime.rag,runtime.audit,runtime.repo,runtime.settings,memory_search=runtime.memory_search)
            runtime.memory=getattr(original,'memory',None)
        return PlannerLoopOrchestrator(self.planner,runtime,self.memory,self.repo,self.settings,self.tool_repo,self.step_repo)

    @property
    def metadata(self): return PlannerLoopMetadata.model_validate(self._metadata) if self._metadata else None
    @property
    def committed_metadata(self): return PlannerLoopMetadata.model_validate(self._committed) if self._committed else None

    async def _save(self,context,budget):
        self._metadata['usage_breakdown']=dict(llm_calls=budget.llm_calls,action_calls=budget.action_calls,complete=False)
        value=self.metadata.model_dump()
        from app.schemas.chat_metadata_v5 import wrap_loop
        await self.repo.save_metadata(context.user_id,context.conversation_id,context.run_id,wrap_loop(value))
        self._metadata=PlannerLoopMetadata.model_validate(value).model_dump()
        self._committed=PlannerLoopMetadata.model_validate(value).model_dump()

    def event(self,kind,**payload):
        from app.schemas.planner_public import public_metadata
        from app.schemas.planner_loop_v5 import PlannerLoopEvent
        payload.pop('task',None)
        event=PlannerLoopEvent(type=kind,payload=payload)
        if 'metadata' in payload:
            from app.schemas.chat_metadata_v5 import wrap_loop
            payload['metadata']=public_metadata(wrap_loop(payload['metadata']))
        return event.model_copy(update={'payload':payload})

    def _goals(self,goals): self._metadata['goals']=[g.model_dump() for g in goals]

    async def stream(self,context,route):
        budget=current_budget.get() or RunBudgetState(self.settings.orchestration_max_llm_calls,
            self.settings.orchestration_max_tool_calls,context.deadline)
        token=current_budget.set(budget)
        registry=EvidenceRegistry(version=5)
        if hasattr(self.runtime,'evidence'): self.runtime.evidence=registry
        ledger=TaskLedger()
        workers=[]
        self._metadata=PlannerLoopMetadata(routing=RoutingSummary.from_route(route) if hasattr(route,'scores') else route,
            goals=[GoalSnapshot(goal_id=f'g{i}',intent=intent,assessment=GoalAssessment(goal_id=f'g{i}'))
                for i,intent in enumerate(route.intents,1)]).model_dump()
        try:
            await self._save(context,budget)
            yield self.event('orchestration_start',metadata_schema_version=5,strategy='planner_loop',metadata=self._metadata)
            prepared=await self.memory.prepare(context.user_id,context.conversation_id,context.run_id)
            drafts=await self.repo.runtime_drafts(context) if hasattr(self.repo,'runtime_drafts') else {}
            decision,reason='unable_to_complete','budget_exhausted'
            recovery_error=None
            while True:
                state=self.metadata
                reserve=self.settings.planner_review_timeout_seconds+self.settings.planner_compose_timeout_seconds+self.settings.orchestration_finalize_reserve_seconds
                if monotonic()+reserve>=context.deadline or budget.llm_calls>=budget.llm_limit-1:
                    decision,reason='unable_to_complete','budget_exhausted'
                    self._mark_pending_unable()
                    break
                request=PlannerLoopRequest(message=context.message,current_time=now_iso(),summary=prepared.summary_text,
                    history=[{'role':r[0],'content':r[1]} for r in prepared.rows],state=state,
                    max_new_tasks=min(self.settings.planner_max_tasks_per_round,self.settings.planner_max_total_tasks-len(state.tasks)),
                    remaining_rounds=max(0,self.settings.planner_max_rounds-len(state.rounds)),draft_refs=drafts)
                if hasattr(self.memory,'recall'):
                    request=request.model_copy(update={'memory_observations':await self.memory.recall(context,'planner',prepared,
                        {'phase':'review','round':len(state.rounds)})})
                try:
                    validated=await self.planner.decide(request,registry)
                except AppError as error:
                    if error.code not in RECOVERABLE or not state.tasks: raise
                    recovery_error=error
                    self._goals(assess_committed_goals(state,registry))
                    decision,reason='unable_to_complete','budget_exhausted'
                    self._metadata['rounds'][-1].update(review_status='failed',validated_decision=decision,safe_reason_code=reason)
                    await self._save(context,budget)
                    yield self.event('planner_review',round_no=len(state.rounds),decision=decision,reason_code=reason,metadata=self._metadata)
                    break
                await self._validate_previews(context)
                self._goals(validated.goals)
                proposal=validated.proposal
                decision,reason=proposal.decision,proposal.reason_code
                if self._metadata['rounds']:
                    self._metadata['rounds'][-1].update(review_status='completed',validated_decision=decision,safe_reason_code=reason)
                assignments=[]
                for task in validated.assignments:
                    if not BindingRegistry().condition(task.execution_condition,[t.report for t in state.tasks if t.report],task.round_no):
                        for goal in self._metadata['goals']:
                            if goal['goal_id'] in task.goal_ids: goal['assessment']['status']='condition_not_met'
                        continue
                    if TaskLedger.key(task) in ledger.completed: continue
                    number=len(state.tasks)+len(assignments)+1
                    assignments.append(task.model_copy(update={'task_id':f't{number}','ordinal':number}))
                await self._save(context,budget)
                yield self.event('planner_review',round_no=len(state.rounds) or None,decision=decision,reason_code=reason,metadata=self._metadata)
                if decision!='continue': break
                if not assignments:
                    decision='finalize' if all(g.assessment.status in ('satisfied','condition_not_met') for g in self.metadata.goals) else 'unable_to_complete'
                    reason='goals_satisfied' if decision=='finalize' else 'no_progress'
                    self._mark_pending_unable()
                    break
                round_no=len(state.rounds)+1
                self._metadata['rounds'].append(RoundSnapshot(round_no=round_no,task_ids=[t.task_id for t in assignments]).model_dump())
                self._metadata['tasks'].extend(TaskSnapshotV4(assignment=t).model_dump() for t in assignments)
                await self._save(context,budget)
                yield self.event('round_start',round_no=round_no,metadata=self._metadata)
                yield self.event('round_plan',round_no=round_no,metadata=self._metadata)
                queue=asyncio.Queue(maxsize=32)
                semaphore=asyncio.Semaphore(self.settings.multi_agent_max_concurrency)
                cutoff=context.deadline-self.settings.planner_compose_timeout_seconds-self.settings.orchestration_finalize_reserve_seconds

                async def worker(assignment):
                    began=monotonic()
                    worker_token=worker_request.set(True)
                    try:
                        async with semaphore:
                            ack=asyncio.get_running_loop().create_future()
                            await queue.put(('start',assignment,ack))
                            await ack
                            deadline=min(cutoff,monotonic()+self.settings.multi_agent_task_timeout_seconds)
                            child=context.model_copy(update={'deadline':deadline})
                            async def emit(kind,payload):
                                if asyncio.current_task().cancelling(): return
                                ack=asyncio.get_running_loop().create_future()
                                await queue.put((kind,assignment,(payload,ack)))
                                await ack
                            async with asyncio.timeout_at(deadline):
                                report=await self.runtime.run_task(assignment,TaskRunContext(child,prepared,budget),emit)
                            await queue.put(('result',assignment,report))
                    except asyncio.CancelledError: raise
                    except Exception as exc:
                        await queue.put(('failure',assignment,(exc,round((monotonic()-began)*1000))))
                    finally: worker_request.reset(worker_token)

                workers=[asyncio.create_task(worker(a)) for a in assignments]
                remaining=len(workers)
                try:
                    while remaining:
                        kind,assignment,data=await queue.get()
                        index=assignment.ordinal-1
                        snapshot=self._metadata['tasks'][index]
                        if kind=='start':
                            snapshot['status']='running'
                            await self._save(context,budget)
                            data.set_result(None)
                            yield self.event('task_start',task_id=assignment.task_id,round_no=round_no,agent_id=assignment.agent_id,metadata=self._metadata)
                        elif kind in ('result','failure'):
                            if kind=='failure':
                                error,elapsed=data
                                if isinstance(error,SQLAlchemyError) or isinstance(error,AppError) and error.code in FATAL_CODES|{'AGENT_STEP_INVALID','RESOURCE_FORBIDDEN'}:
                                    raise error
                                code=error.code if isinstance(error,AppError) else 'TASK_TIMEOUT' if isinstance(error,TimeoutError) else 'AGENT_RESULT_INVALID'
                                previews=await self._recover_previews(context,assignment)
                                report=TaskReport(task_id=assignment.task_id,round_no=round_no,agent_id=assignment.agent_id,goal_ids=assignment.goal_ids,
                                    execution_status='failed',outcome=None,error=dict(code=code,message='本事项未完成，请核对已保存状态。'),
                                    preview_ids=previews,elapsed_ms=elapsed)
                            else: report=TaskReport.model_validate(data)
                            if self.step_repo:
                                await self.step_repo.settle_task(context,assignment.task_id)
                                steps=(await self.step_repo.list_for_runs(context,[context.run_id])).get(context.run_id,[])
                                snapshot['steps']=[{k:v for k,v in step.items() if k!='task_id'} for step in steps if step['task_id']==assignment.task_id]
                            if self.tool_repo: await self.tool_repo.settle_task(context.user_id,context.conversation_id,context.run_id,assignment.task_id)
                            snapshot.update(status=report.execution_status,report=report.model_dump())
                            self._metadata['evidence']=[e.model_dump() for e in registry.entries.values()]
                            ledger.record(assignment,report)
                            await self._save(context,budget)
                            remaining-=1
                            yield self.event('task_result' if report.execution_status=='completed' else 'task_error',round_no=round_no,
                                task_id=assignment.task_id,task=snapshot,metadata=self._metadata)
                        else:
                            payload,ack=data
                            if kind in ('agent_step_start','agent_step_result'):
                                step=StepSnapshot.model_validate(payload['step'])
                                if kind=='agent_step_start': snapshot['steps'].append(step.model_dump())
                                else: snapshot['steps'][step.step_no-1]=step.model_dump()
                            self._metadata['evidence']=[e.model_dump() for e in registry.entries.values()]
                            await self._save(context,budget)
                            ack.set_result(None)
                            yield self.event(kind,**payload,metadata=self._metadata)
                finally:
                    for task in workers: task.cancel()
                    await asyncio.gather(*workers,return_exceptions=True)
                    workers=[]
                if all(t['status']=='failed' for t in self._metadata['tasks']) and not any(t['report']['preview_ids'] for t in self._metadata['tasks']):
                    raise AppError('MULTI_AGENT_ALL_TASKS_FAILED','本轮各事项均未完成，请查看失败事项。',503)
                batch_reports=[t.report for t in self.metadata.tasks if t.assignment.round_no==round_no and t.report]
                if not ledger.observe_progress(batch_reports,registry) and all(r.execution_status=='completed' for r in batch_reports):
                    decision,reason='unable_to_complete','no_progress'
                    self._metadata['rounds'][-1].update(review_status='completed',validated_decision=decision,safe_reason_code=reason)
                    self._mark_pending_unable()
                    break
            self._mark_pending_unable()
            await self._save(context,budget)
            yield self.event('synthesis_start',metadata=self._metadata)
            await self._validate_previews(context)
            answer=await self.planner.compose(self.metadata,context.message,decision,**({'recovery_error':recovery_error} if recovery_error else {}))
            goals=self.metadata.goals
            self._metadata['final_answer']=answer.model_dump()
            self._metadata['termination']=Termination(decision=decision,reason_code=reason,
                resolved=all(g.assessment.status in ('satisfied','condition_not_met') for g in goals),
                partial=any(g.assessment.status in ('satisfied','awaiting_confirmation') for g in goals) and
                    (any(g.assessment.status in ('unable_to_complete','needs_clarification') for g in goals) or
                     any(t['status']=='failed' for t in self._metadata['tasks'])),
                error=dict(code=recovery_error.code,message=recovery_error.message) if recovery_error else None).model_dump()
            await self._save(context,budget)
            yield self.event('synthesis_result',composition_status=answer.composition_status,metadata=self._metadata)
            yield self.event('message_delta',content=answer.content)
        finally:
            for task in workers: task.cancel()
            if workers: await asyncio.gather(*workers,return_exceptions=True)
            current_budget.reset(token)

    def _mark_pending_unable(self):
        for goal in self._metadata['goals']:
            if goal['assessment']['status']=='pending': goal['assessment']['status']='unable_to_complete'

    async def _recover_previews(self,context,assignment):
        if self.tool_repo is None or assignment.agent_id not in ('venue_agent','billing_agent'): return []
        ids=await self.tool_repo.list_task_preview_ids(context.user_id,context.conversation_id,context.run_id,assignment.task_id)
        calls=await self.tool_repo.list_for_runs(context.user_id,context.conversation_id,[context.run_id])
        tool_ids=[c['tool_call_id'] for c in calls.get(context.run_id,[]) if c.get('task_id')==assignment.task_id]
        valid=[]
        for identity in ids:
            try:
                await self.repo.validate_agent_previews(context.user_id,context.conversation_id,context.run_id,
                    assignment.agent_id,[identity],tool_ids,task_id=assignment.task_id)
                valid.append(identity)
            except AppError as error:
                if error.code!='AGENT_RESPONSE_INVALID': raise
        return valid

    async def _validate_previews(self,context):
        if not self.tool_repo: return
        calls=(await self.tool_repo.list_for_runs(context.user_id,context.conversation_id,[context.run_id])).get(context.run_id,[])
        for task in self.metadata.tasks:
            if task.report and task.report.preview_ids:
                ids=[c['tool_call_id'] for c in calls if c['task_id']==task.assignment.task_id]
                await self.repo.validate_agent_previews(context.user_id,context.conversation_id,context.run_id,
                    task.assignment.agent_id,task.report.preview_ids,ids,task_id=task.assignment.task_id)
