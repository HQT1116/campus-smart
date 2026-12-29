"""Bounded specialist action loop; only the coordinator persists parent metadata."""
import asyncio
import re
from time import monotonic
from uuid import uuid4
from pydantic import ValidationError

from app.core.errors import AppError
from app.schemas.agent_runtime_v5 import (ActionAdapter, AgentActionRequest, TaskReport, UnresolvedItem,
    ActionObservation, ToolObservationData, RetrievalObservationData, ObservationError, OutputRef,
    OutputAdapter, PURPOSES)
from app.schemas.agent_v5 import ToolPolicy
from app.schemas.knowledge import KnowledgeSource
from app.schemas.tools import RuntimeToolContext, ToolRequest
from app.schemas.business import ReservationFields, BillFields
from app.services.agent_results import BindingRegistry, OutputFactory, EvidenceRegistry, canonical, fail
from app.services.tool_recovery import safe_error, recoverability, retry_read


class ReActRuntime:
    def __init__(self, model, tools, rag, audit, repo, settings, evidence=None, memory_search=None):
        self.model,self.tools,self.rag,self.audit,self.repo,self.settings=model,tools,rag,audit,repo,settings
        self.evidence=evidence if evidence is not None else EvidenceRegistry(version=5)
        self.bindings=BindingRegistry()
        self.memory_search=memory_search

    async def run_task(self, assignment, context, emit):
        started=monotonic()
        if assignment.agent_id=='academic_agent':
            from app.services.academic_runtime import AcademicRuntime
            from app.schemas.agent_runtime_v5 import PaperOutput,PaperData
            async def scoped_emit(kind,payload):
                if kind in ('tool_start','tool_result'): payload={**payload,'round_no':assignment.round_no}
                await emit(kind,payload)
            value=await AcademicRuntime(self.model,getattr(self.tools,'gateway',None),self.audit,settings=self.settings,memory=getattr(self,'memory',None)).run(
                context.context,scoped_emit,task=assignment,evidence=self.evidence,prepared=context.prepared)
            refs=[s.source_id.lower() for s in value.academic.sources]
            outputs=[PaperOutput(output_id='o1',type='paper_evidence',evidence_refs=refs,
                data=PaperData(sources=value.academic.sources))] if refs else []
            unresolved=[] if value.answer_status=='answered' else [UnresolvedItem(
                code='evidence_gap' if value.answer_status=='insufficient_evidence' else 'missing_input',
                goal_id=assignment.goal_ids[0],message='论文摘要证据不足或需要补充检索条件。')]
            return self._report(assignment,started,value.answer_status,value.answer,outputs,[],unresolved)
        observations=[]
        outputs=[]
        previews=[]
        step_limit=self.settings.react_max_steps
        retrievals=0
        memory_results=[]
        allowed=PURPOSES[assignment.purpose][1]
        if assignment.purpose.startswith('prepare_'):
            schema=ReservationFields if assignment.purpose=='prepare_reservation' else BillFields
            missing=[field for field in schema.model_fields if field not in assignment.resolved_inputs]
            if missing:
                return self._report(assignment,started,'needs_clarification','请补充：'+ '、'.join(missing),[],[],[
                    UnresolvedItem(code='missing_input',goal_id=assignment.goal_ids[0],missing_fields=missing,message='业务预览还缺少必要信息。')])
            schema.model_validate(assignment.resolved_inputs)
        if assignment.agent_id in ('venue_agent','billing_agent') and not self.settings.agent_enabled:
            raise AppError('AGENT_NOT_CONFIGURED','校园服务查询尚未启用。',503)
        for step_no in range(1,step_limit+1):
            context.budget.ensure_time()
            if self.memory_search:
                memory_results=await self.memory_search.revalidate(context.context,memory_results,context.prepared)
            request=AgentActionRequest(assignment=assignment,message=context.context.message,
                summary=context.prepared.summary_text,history=[{'role':r[0],'content':r[1]} for r in context.prepared.rows],
                observations=observations,allowed_tools=sorted(allowed),step_no=step_no,step_limit=step_limit,
                memory_observations=memory_results,memory_search_enabled=bool(self.memory_search and self.settings.three_level_memory_enabled),
                current_time=context.prepared.prepared_at)
            try:
                raw=await self.model.propose_action(request)
                action=ActionAdapter.validate_python(raw.model_dump() if hasattr(raw,'model_dump') else raw)
            except (ValueError,ValidationError,TypeError): fail('AGENT_ACTION_INVALID')
            if action.kind!='finish' and step_no==step_limit:
                raise AppError('AGENT_STEP_LIMIT','本事项已达到最大执行步数。',503)
            name=action.name if action.kind=='tool' else 'knowledge_search' if action.kind=='retrieve' else 'search_memory' if action.kind=='memory_search' else 'read_memory_source' if action.kind=='memory_read_source' else 'query_chat_history' if action.kind=='memory_query_history' else 'retrieve_memory' if action.kind=='memory_retrieve' else 'finish'
            identity,snapshot=await self.audit.start(context.context,assignment.task_id,step_no,
                dict(kind='tool' if action.kind in ('memory_search','memory_read_source','memory_query_history','memory_retrieve') else action.kind,name=name,fields=sorted(action.arguments) if action.kind=='tool' else []))
            await emit('agent_step_start',dict(task_id=assignment.task_id,round_no=assignment.round_no,step=snapshot))
            step_started=monotonic()
            status,code='succeeded',None
            observation=None
            try:
                if action.kind=='finish':
                    report=await self._finish(assignment,context,action,outputs,previews,started)
                elif action.kind=='memory_search':
                    if self.memory_search is None: raise AppError('MEMORY_DISABLED','私人记忆尚未启用。',503)
                    memory_results.append(await self.memory_search.search(context.context,assignment.task_id,action.arguments,context.prepared))
                elif action.kind=='memory_read_source':
                    if self.memory_search is None: raise AppError('MEMORY_DISABLED','私人记忆尚未启用。',503)
                    memory_results.append(await self.memory_search.read_source(context.context,assignment.task_id,action.arguments,context.prepared,memory_results))
                elif action.kind=='memory_query_history':
                    if self.memory_search is None: raise AppError('MEMORY_DISABLED','私人记忆尚未启用。',503)
                    memory_results.append(await self.memory_search.query_history(context.context,assignment.task_id,action.arguments,context.prepared))
                elif action.kind=='memory_retrieve':
                    if self.memory_search is None: raise AppError('MEMORY_DISABLED','私人记忆尚未启用。',503)
                    memory_results.append(await self.memory_search.retrieve(context.context,assignment.task_id,action.arguments,context.prepared))
                elif action.kind=='tool':
                    if action.name not in allowed: raise AppError('TOOL_NOT_ALLOWED','该任务没有对应工具权限。',400)
                    self.bindings.validate_arguments(assignment,action.name,action.arguments)
                    through_gateway = getattr(self.tools, 'gateway', None) is not None
                    if not through_gateway:
                        if action.name.startswith('preview_'):
                            await context.budget.reserve_preview(action.name)
                        else:
                            read_key=canonical([context.context.user_id,context.context.conversation_id,action.name,action.arguments])
                            await context.budget.reserve_read(read_key)
                        await context.budget.reserve_action()
                    tool_context=RuntimeToolContext(user_id=context.context.user_id,conversation_id=context.context.conversation_id,
                        run_id=context.context.run_id,task_id=assignment.task_id,step_no=step_no)
                    tool_ids=[]
                    async def tool_emit(kind,payload):
                        if kind=='tool_result' and payload['status']=='succeeded': tool_ids.append(payload['tool_call_id'])
                        await emit(kind,{**payload,'round_no':assignment.round_no})
                    gateway_options = {}
                    if through_gateway:
                        from app.schemas.mcp import GatewayCallContext
                        gateway_options['gateway_context'] = GatewayCallContext(tool_context, context.context.deadline,
                            budget=context.budget, agent_id=assignment.agent_id, purpose=assignment.purpose)
                    result=await self.tools.execute(tool_context,ToolRequest(id=str(uuid4()),name=action.name,arguments=action.arguments),
                        tool_emit,policy=ToolPolicy(allowed_tools=allowed,system_prompt='只执行已分配的领域任务。'),
                        read_reserved=not through_gateway, **gateway_options)
                    if not tool_ids: fail('TOOL_AUDIT_UNAVAILABLE')
                    if not through_gateway and not action.name.startswith('preview_'): await context.budget.finish_read(read_key,True)
                    if result.get('status')=='pending_confirmation':
                        previews.append(result['preview_id'])
                        await self.repo.validate_agent_previews(context.context.user_id,context.context.conversation_id,
                            context.context.run_id,assignment.agent_id,[result['preview_id']],tool_ids,task_id=assignment.task_id)
                    entry=self.evidence.register(assignment.task_id,step_no,'tool',tool_ids[-1],result)
                    candidates=[OutputAdapter.validate_python(o.model_dump()) for o in OutputFactory.from_tool(action.name,result,assignment.resolved_inputs,entry.evidence_id)]
                    outputs=self._merge_outputs(outputs,candidates)
                    observation=ActionObservation(action_id=identity,step_no=step_no,kind='tool',name=name,status='succeeded',
                        output_refs=[OutputRef(task_id=assignment.task_id,output_id=o.output_id) for o in outputs],
                        evidence_refs=[entry.evidence_id],data=ToolObservationData(outputs=outputs))
                else:
                    if assignment.agent_id!='knowledge_agent': raise AppError('TOOL_NOT_ALLOWED','该任务没有资料检索权限。',400)
                    if self.rag is None: raise AppError('RAG_NOT_CONFIGURED','校园资料服务尚未配置。',503)
                    if retrievals>=self.settings.react_max_retrievals: raise AppError('AGENT_STEP_LIMIT','资料检索次数已用完。',503)
                    read_key=canonical([context.context.user_id,context.context.conversation_id,'retrieve',action.query])
                    remote_options = {}
                    if hasattr(self.rag, 'gateway'):
                        from app.schemas.mcp import GatewayCallContext
                        remote_options['gateway_context'] = GatewayCallContext(RuntimeToolContext(user_id=context.context.user_id,
                            conversation_id=context.context.conversation_id,run_id=context.context.run_id,
                            task_id=assignment.task_id,step_no=step_no), context.context.deadline, budget=context.budget,
                            agent_id='knowledge_agent',purpose='retrieve_evidence')
                    else:
                        await context.budget.reserve_read(read_key)
                        await context.budget.reserve_action()
                    retrievals+=1
                    async def retrieve_operation():
                        return await self.rag.retrieve(action.query,history=[{'role':r[0],'content':r[1]} for r in context.prepared.rows], **remote_options)
                    if remote_options:
                        result=await retrieve_operation()
                    else:
                        async def reserve_physical_retry():
                            await context.budget.reserve_read(read_key)

                        result,_=await retry_read(retrieve_operation,deadline=context.context.deadline,
                            max_attempts=self.settings.tool_retry_max_attempts,backoff_seconds=self.settings.tool_retry_backoff_seconds,
                            before_retry=reserve_physical_retry)
                    if not remote_options: await context.budget.finish_read(read_key,True)
                    refs=[]
                    sources=[]
                    content={}
                    items={i['id']:i for i in result.get('items',[])}
                    for source in result['sources']:
                        source=KnowledgeSource.model_validate(source)
                        entry=self.evidence.register(assignment.task_id,step_no,'knowledge',source.chunk_id,
                            source.model_dump(),source=source,version=source.version_id)
                        refs.append(entry.evidence_id)
                        content[entry.evidence_id]=items.get(source.chunk_id,{}).get('content',source.excerpt)
                        sources.append(source.model_copy(update={'source_id':'E'+entry.evidence_id[1:]}))
                    old_refs=list(dict.fromkeys([e for o in outputs for e in o.evidence_refs]+refs))
                    outputs=[OutputAdapter.validate_python(dict(output_id='o1',type='knowledge_evidence',evidence_refs=old_refs,
                        data=dict(evidence_refs=old_refs,insufficient_evidence=not old_refs)))]
                    observation=ActionObservation(action_id=identity,step_no=step_no,kind='retrieve',name=name,status='succeeded',
                        output_refs=[OutputRef(task_id=assignment.task_id,output_id='o1')],evidence_refs=refs,
                        data=RetrievalObservationData(query=action.query,insufficient_evidence=not refs,reading_scope=result.get('reading_scope',''),
                            sources=sources,evidence_refs=refs,content=content,degraded_steps=result.get('degraded_steps',[])))
                    await emit('task_retrieval_result',dict(task_id=assignment.task_id,round_no=assignment.round_no,
                        step_no=step_no,evidence=[self.evidence.resolve(e).model_dump() for e in refs]))
            except asyncio.CancelledError:
                status,code='interrupted','AGENT_INTERRUPTED'
                raise
            except AppError as error:
                status,code='failed',error.code
                if action.kind!='finish' and recoverability(error.code, write=name.startswith('preview_')) in ('retryable_read','invalid_input','non_retryable'):
                    observation=ActionObservation(action_id=identity,step_no=step_no,kind=action.kind,name=name,status='failed',
                        error=ObservationError(code=error.code,safe_message=error.message,
                            recoverability=recoverability(error.code, write=name.startswith('preview_'))))
                else: raise
            except Exception as exc:
                if action.kind!='finish':
                    error = exc if isinstance(exc,AppError) else AppError('TOOL_DEPENDENCY_ERROR','工具依赖暂时不可用。',503)
                    status,code='failed',error.code
                    if recoverability(error.code, write=name.startswith('preview_')) in ('retryable_read','invalid_input','non_retryable'):
                        observation=ActionObservation(action_id=identity,step_no=step_no,kind=action.kind,name=name,status='failed',
                            error=ObservationError(code=error.code,safe_message=error.message,
                                recoverability=recoverability(error.code, write=name.startswith('preview_'))))
                    else:
                        raise error
                else:
                    status,code='failed','AGENT_ACTION_INVALID'
                    raise
            finally:
                async def settle():
                    async with asyncio.timeout(5):
                        return await self.audit.finish(context.context,identity,status,code,round((monotonic()-step_started)*1000))
                cleanup=asyncio.create_task(settle())
                try: snapshot=await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    await cleanup
                    raise
                await emit('agent_step_result',dict(task_id=assignment.task_id,round_no=assignment.round_no,step=snapshot))
            if action.kind=='finish': return report
            if observation is not None: observations.append(observation)
        raise AppError('AGENT_STEP_LIMIT','本事项已达到最大执行步数。',503)

    def _merge_outputs(self, existing, candidates):
        values=list(existing)
        for candidate in candidates:
            index=next((i for i,o in enumerate(values) if o.type==candidate.type and
                (o.type!='venue_availability' or (o.data.start_time,o.data.end_time)==(candidate.data.start_time,candidate.data.end_time))),None)
            if index is None:
                if len(values)>=4: fail('AGENT_RESULT_INVALID')
                values.append(candidate.model_copy(update={'output_id':f'o{len(values)+1}'}))
            else: values[index]=candidate.model_copy(update={'output_id':values[index].output_id})
        return values

    def _report(self,assignment,started,outcome,answer,outputs,previews,unresolved):
        refs=list(dict.fromkeys(e for o in outputs for e in o.evidence_refs))
        return TaskReport(task_id=assignment.task_id,round_no=assignment.round_no,agent_id=assignment.agent_id,
            goal_ids=assignment.goal_ids,execution_status='completed',outcome=outcome,answer=answer,outputs=outputs,
            evidence_refs=refs,unresolved_items=unresolved,preview_ids=list(dict.fromkeys(previews)),elapsed_ms=round((monotonic()-started)*1000))

    async def _finish(self,assignment,context,action,outputs,previews,started):
        context.budget.ensure_time()
        if monotonic()>=context.context.deadline: raise TimeoutError()
        if self.repo: await self.repo.assert_live(context.context.user_id,context.context.conversation_id,context.context.run_id)
        selected=[o for o in outputs if o.output_id in action.selected_output_ids or o.type=='business_preview']
        if len(set(action.selected_output_ids))!=len(action.selected_output_ids) or not set(action.selected_output_ids)<={o.output_id for o in outputs}:
            fail('AGENT_RESULT_INVALID')
        known={e for o in selected for e in o.evidence_refs}
        for claim in action.claim_evidence:
            if not set(claim.evidence_refs)<=known: fail('TASK_EVIDENCE_INVALID')
        cited={'e'+x for x in re.findall(r'\[E([1-9][0-9]?)\]',action.answer)}
        if not cited<=known: fail('TASK_EVIDENCE_INVALID')
        if action.proposed_outcome=='answered' and assignment.agent_id!='general_agent' and not known:
            fail('TASK_EVIDENCE_INVALID')
        if assignment.agent_id=='knowledge_agent' and action.proposed_outcome=='answered' and (not cited or not action.claim_evidence):
            fail('TASK_EVIDENCE_INVALID')
        if previews:
            action=action.model_copy(update={'proposed_outcome':'pending_confirmation'})
        elif action.proposed_outcome=='pending_confirmation': fail('AGENT_RESULT_INVALID')
        if assignment.agent_id=='general_agent' and (selected or action.proposed_outcome!='answered'): fail('AGENT_RESULT_INVALID')
        return self._report(assignment,started,action.proposed_outcome,action.answer,selected,previews,action.unresolved_items)
