"""One bounded abstract research loop, shared by single and multi-task execution."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import re
from time import monotonic
from pydantic import ValidationError
from app.core.errors import AppError
from app.schemas.academic_runtime import (AcademicActionAdapter,AcademicRequest,AcademicObservation,
    AcademicMetadata,PaperSource)
from app.schemas.papers import PaperRecord
from app.schemas.tools import ToolContext,RuntimeToolContext,ToolRequest
from app.schemas.mcp import GatewayCallContext
from app.services.run_budget import current_budget,RunBudgetState
from app.services.tool_recovery import retry_read, safe_error, recoverability


@dataclass(frozen=True)
class AcademicResult:
    answer: str
    answer_status: str
    academic: AcademicMetadata


def invalid(code):
    raise AppError(code,'学术结果或参数未通过校验，请缩小范围后重试。',503)


def validate_explicit_filters(message, args):
    """Bind supported explicit syntax deterministically, before remote execution."""
    categories=set(re.findall(r'(?<![\w.])[a-z][a-z0-9-]*\.[A-Z]{2}(?![\w.])',message))
    authors={m.strip() for m in re.findall(
        r'(?:author|作者)\s*[:：]\s*([^;；,，。\n]+)',message,re.I)}
    if not categories<=set(args.categories) or not authors<=set(args.authors):
        invalid('TASK_BINDING_INVALID')
    if any(value not in message for value in args.authors+args.categories):
        invalid('TASK_BINDING_INVALID')
    dates=re.findall(r'\b[0-9]{4}-[0-9]{2}-[0-9]{2}\b',message)
    years=re.findall(r'(?<![0-9])((?:19|20)[0-9]{2})\s*年',message)
    if dates:
        # A lone date without an explicit direction is ambiguous; ask for a range.
        if len(set(dates))==1:
            day=dates[0]
            if re.search(r'(?:以来|之后|以后|after|since)',message,re.I): expected=(day,None)
            elif re.search(r'(?:之前|以前|截至|before|until)',message,re.I): expected=(None,day)
            else: expected=(day,day)
        else: expected=(min(dates),max(dates))
    elif years:
        expected=(min(years)+'-01-01',max(years)+'-12-31')
    else: return
    if (args.submitted_from,args.submitted_to)!=expected: invalid('TASK_BINDING_INVALID')


class AcademicRuntime:
    def __init__(self,model,gateway,audit=None,*,settings=None,memory=None):
        self.model,self.gateway,self.audit=model,gateway,audit
        self.memory=memory
        self.settings=settings
        self.timeout=getattr(settings,'academic_timeout_seconds',60)
        self.max_tools=getattr(settings,'academic_max_tool_calls',3)

    async def _settle(self,context,identity,status,code,started):
        async def finish():
            async with asyncio.timeout(5):
                return await self.audit.finish(context,identity,status,code,round((monotonic()-started)*1000))
        cleanup=asyncio.create_task(finish())
        cancelled=False
        while not cleanup.done():
            try: await asyncio.shield(cleanup)
            except asyncio.CancelledError: cancelled=True
        result=cleanup.result()
        if cancelled: raise asyncio.CancelledError
        return result

    async def run(self,context,emit,*,task=None,evidence=None,quota=None,prepared=None):
        if self.gateway is None: raise AppError('ACADEMIC_NOT_CONFIGURED','学术工具尚未配置。',503)
        deadline=min(context.deadline,monotonic()+self.timeout)
        budget=current_budget.get() or RunBudgetState(4,self.max_tools,deadline)
        token=current_budget.set(budget)
        sources={};observations=[];known=set();search_filters=None
        # A version requested in current user text is part of the ID binding.
        mentioned={(m.group(1),int(m.group(2)) if m.group(2) else None) for m in re.finditer(
            r'(?<![\w.])((?:[0-9]{4}\.[0-9]{4,5}|[a-z][a-z0-9-]*(?:\.[A-Z]{2})?/[0-9]{7}))(?:v([1-9][0-9]*))?(?![\w.])',context.message)}
        objective=(getattr(task,'objective',None) or context.message)[:1000]
        async def step_event(kind,step):
            if task and hasattr(task,'round_no'):
                await emit(kind,dict(task_id=task.task_id,round_no=task.round_no,step=step))
        @asynccontextmanager
        async def step_scope(step_no,kind,name,fields):
            identity=None;began=monotonic()
            step=dict(step_no=step_no,action_kind=kind,action_name=name,status='running',elapsed_ms=0,error_code=None)
            if self.audit and task and hasattr(task,'round_no'):
                identity,step=await self.audit.start(context,task.task_id,step_no,dict(kind=kind,name=name,fields=fields))
            try:
                await step_event('agent_step_start',step)
                yield
            except BaseException as exc:
                status='interrupted' if isinstance(exc,asyncio.CancelledError) else 'failed'
                if identity:
                    step=await self._settle(context,identity,status,getattr(exc,'code','ACADEMIC_UNAVAILABLE'),began)
                else: step.update(status=status,elapsed_ms=round((monotonic()-began)*1000))
                if not isinstance(exc,asyncio.CancelledError): await step_event('agent_step_result',step)
                raise
            else:
                if identity: step=await self._settle(context,identity,'succeeded',None,began)
                else: step.update(status='succeeded',elapsed_ms=round((monotonic()-began)*1000))
                await step_event('agent_step_result',step)
        try:
            async with asyncio.timeout_at(deadline):
                scoped=context.model_copy(update={'deadline':deadline})
                if self.memory and prepared is None:
                    prepared=await self.memory.prepare(context.user_id,context.conversation_id,context.run_id)
                history=[dict(role=row[0],content=row[1]) for row in prepared.rows[-64:]] if prepared else []
                summary=prepared.summary_text if prepared else ''
                consumer=task.task_id if task else 'academic_agent'
                recalled=[]
                for step_no in range(1,5):
                    budget.ensure_time()
                    if self.memory:
                        recalled=await self.memory.recall(scoped,consumer,prepared,{'phase':'research' if step_no==1 else 'compose'})
                    request=AcademicRequest(message=context.message,objective=objective,observations=observations,
                        step_no=step_no,finish_only=step_no>self.max_tools,history=history,summary=summary,memory_observations=recalled)
                    try:
                        raw=await self.model.academic_action(request)
                    except RuntimeError:
                        # A model that cannot produce a follow-up after a
                        # recoverable observation still gets the concrete
                        # observed error, rather than a generic wrapper.
                        if observations and observations[-1].status=='failed' and observations[-1].error:
                            error=observations[-1].error
                            raise AppError(error['code'],error['message'],503) from None
                        raise
                    raw_value=raw.model_dump() if hasattr(raw,'model_dump') else raw
                    try: action=AcademicActionAdapter.validate_python(raw_value)
                    except (ValidationError,ValueError,TypeError):
                        raw_name=raw_value.get('name') if isinstance(raw_value,dict) else None
                        name=raw_name if raw_name in ('search_papers','get_paper') else 'search_papers'
                        observations.append(AcademicObservation(step_no=step_no,name=name,status='failed',
                            error={'code':'AGENT_ACTION_INVALID','message':'学术工具参数结构无效，请重新生成。',
                                   'recoverability':'invalid_input','attempts':1}))
                        continue
                    if action.kind=='finish':
                        async with step_scope(step_no,'finish','finish',[]):
                            refs=set(action.cited_source_ids)
                            cited=set(re.findall(r'\[((?:P|E)[1-9][0-9]?)\]',action.answer))
                            if refs!=cited or not refs<=set(sources): invalid('ACADEMIC_CITATION_INVALID')
                            if action.answer_status=='answered':
                                if not refs: invalid('ACADEMIC_CITATION_INVALID')
                                if re.search(r'比较|对比|compare|comparison',objective,re.I) and len({sources[r].paper_id for r in refs})<2:
                                    invalid('ACADEMIC_CITATION_INVALID')
                            academic=AcademicMetadata(sources=list(sources.values()),cited_source_ids=action.cited_source_ids)
                            text='以下内容依据实际获取的论文摘要。\n\n'+action.answer
                            if any(not s.abstract_complete for s in sources.values()): text+='\n\n部分摘要为片段，未覆盖完整摘要。'
                        return AcademicResult(text,action.answer_status,academic)
                    if step_no>self.max_tools: invalid('AGENT_STEP_LIMIT')
                    args=action.arguments
                    if action.name=='get_paper':
                        allowed={(p,v) for p,v in known|mentioned if p==args.paper_id}
                        if not any(v is None or v==args.version for _,v in allowed):
                            observations.append(AcademicObservation(step_no=step_no,name=action.name,status='failed',
                                error={'code':'TASK_BINDING_INVALID','message':'论文 ID 或版本不是当前问题/本任务已验证结果。',
                                       'recoverability':'invalid_input','attempts':1}))
                            continue
                    else:
                        # Author/date/category filters become immutable after first search.
                        # Explicit typed filters in current text are enforced before any call.
                        filters={k:v for k,v in args.model_dump().items() if k in ('authors','categories','submitted_from','submitted_to')}
                        if search_filters is not None and filters!=search_filters: invalid('TASK_BINDING_INVALID')
                        try:
                            validate_explicit_filters(getattr(task,'request_excerpt',None) or context.message,args)
                        except AppError as exc:
                            observations.append(AcademicObservation(step_no=step_no,name=action.name,status='failed',
                                error=safe_error(exc)))
                            continue
                        search_filters=filters
                    tool_context=RuntimeToolContext(user_id=context.user_id,conversation_id=context.conversation_id,
                        run_id=context.run_id,task_id=task.task_id,step_no=step_no) if task and hasattr(task,'round_no') else ToolContext(
                        user_id=context.user_id,conversation_id=context.conversation_id,run_id=context.run_id,
                        task_id=task.task_id if task else None)
                    async with step_scope(step_no,'tool',action.name,sorted(type(args).model_fields)):
                        async def operation():
                            return await self.gateway.invoke(GatewayCallContext(tool_context,deadline,budget,
                                agent_id='academic_agent',purpose='research_papers'),
                                ToolRequest(id=f'academic_{step_no}',name=action.name,arguments=args.model_dump()),emit,quota=quota)
                        try:
                            result, attempts = await retry_read(operation, deadline=deadline,
                                # MCP gateway owns transport retries. Direct
                                # adapters used by the standalone runtime get
                                # the same bounded policy here.
                                max_attempts=1 if hasattr(self.gateway, 'settings') else getattr(self.settings, 'tool_retry_max_attempts', 3),
                                backoff_seconds=getattr(self.settings, 'tool_retry_backoff_seconds', .5))
                        except Exception as exc:
                            observations.append(AcademicObservation(step_no=step_no,name=action.name,status='failed',
                                error=safe_error(exc, write=False)))
                            if recoverability(getattr(exc,'code','TOOL_DEPENDENCY_ERROR')) == 'fatal':
                                raise
                            continue
                        papers=[PaperRecord.model_validate(p) for p in result.data.get('items',[result.data['paper']] if 'paper' in result.data else [])]
                        ids=[]
                        for paper in papers:
                            known.add((paper.paper_id,paper.version))
                            existing=next((s for s in sources.values() if (s.paper_id,s.version)==(paper.paper_id,paper.version)),None)
                            if existing: ids.append(existing.source_id);continue
                            if len(sources)>=10: break
                            source=PaperSource(source_id=f'P{len(sources)+1}',provider=paper.provider,paper_id=paper.paper_id,version=paper.version,
                                title=paper.title,authors=paper.authors,abs_url=paper.abs_url,doi=paper.doi,published_at=paper.published_at,
                                updated_at=paper.updated_at,excerpt=paper.abstract[:240],abstract_complete=paper.abstract_complete,observed_at=paper.fetched_at)
                            if evidence is not None:
                                entry=evidence.register(task.task_id,step_no,'paper',f'arxiv/{paper.paper_id}/v{paper.version}',
                                    paper.model_dump(),paper=source,version=str(paper.version))
                                source=source.model_copy(update={'source_id':entry.evidence_id.upper()})
                            sources[source.source_id]=source;ids.append(source.source_id)
                        delivered=papers[:len(ids)]
                        observations.append(AcademicObservation(step_no=step_no,name=action.name,status='succeeded',papers=delivered,
                            source_ids=ids,coverage=result.data.get('coverage','single'),cache_status=result.data['cache_status']))
                    if evidence is not None:
                        await emit('task_retrieval_result',dict(task_id=task.task_id,round_no=task.round_no,step_no=step_no,
                            evidence=[evidence.resolve(i.lower()).model_dump() for i in ids]))
        finally: current_budget.reset(token)
        invalid('AGENT_STEP_LIMIT')
