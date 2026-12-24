"""Model initiated private recall, never public evidence or an authorization source."""
import asyncio
import contextlib
from time import monotonic
from pydantic import ValidationError
from app.adapters.tokens import Utf8TokenCounter
from app.core.errors import AppError
from app.schemas.memory import (MemorySearchResult,MemorySearchArgs,RecallAdapter,RecallRequest,
    MemorySourceArgs,MemorySource,MemorySourceResult,SourceMessage,ChatHistoryResult)
from app.services.run_budget import current_budget,current_memory_emit
from app.services.memory_scope import enforce_scope


async def publish(activity):
    emit=current_memory_emit.get()
    if emit: await emit('memory_status',{'memory_activity':activity})


class MemorySearchService:
    def __init__(self,repo,embedding,vector,settings):
        self.repo,self.embedding,self.vector,self.settings=repo,embedding,vector,settings

    async def retrieve(self,context,consumer,args,prepared):
        from app.services.memory_retrieval import MemoryRetrievalService
        return await MemoryRetrievalService(self,publish).retrieve(context,consumer,args,prepared)

    async def query_history(self,context,consumer,args,prepared):
        from app.services.chat_history import ChatHistoryService
        return await ChatHistoryService(self.repo,self.settings,publish).query(context,consumer,args,prepared)

    async def search(self,context,consumer,args,prepared):
        # Authorization precedes quotas, embedding and any index access.
        await self.repo.chat.state(context.user_id,context.conversation_id)
        args=MemorySearchArgs.model_validate(args)
        effective_scope, forced_scope = enforce_scope(args.scope, context.message)
        if effective_scope != args.scope:
            args = args.model_copy(update={'scope': effective_scope})
        if not self.settings.three_level_memory_enabled or prepared.memory_policy!='three_level_v1':
            return MemorySearchResult(status='unavailable',mode=args.mode,degraded_code='MEMORY_DISABLED')
        budget=current_budget.get()
        if budget is None or not await budget.reserve_memory(consumer,self.settings.memory_search_max_calls_per_run,self.settings.memory_search_per_consumer):
            return MemorySearchResult(status='limit_reached',mode=args.mode,degraded_code='MEMORY_SEARCH_LIMIT')
        started=monotonic()
        try:
            async with asyncio.timeout(min(self.settings.memory_search_timeout_seconds,max(.001,context.deadline-monotonic()))):
                if args.mode=='conversation_start':
                    hits=(await self.repo.conversation_start_hit(context.user_id,context.conversation_id,prepared.user_memory_revision)
                        if 'episodic' in args.kinds else [])
                else:
                    vectors=await self.embedding.embed([args.query])
                    try:
                        candidates=await self.vector.query(vectors[0],self.repo.owner_key(context.user_id),args.kinds,
                            min(12,self.settings.memory_search_candidates),
                            context.conversation_id if args.scope=='current_conversation' else None)
                    except TypeError:
                        # Compatibility with older injected vector adapters.
                        candidates=await self.vector.query(vectors[0],self.repo.owner_key(context.user_id),args.kinds,
                            min(12,self.settings.memory_search_candidates))
                    # Older private indexes do not have the source conversation
                    # metadata. Requerying the owner-scoped candidates preserves
                    # compatibility; SQL remains the final scope authority.
                    if args.scope=='current_conversation' and not candidates:
                        candidates=await self.vector.query(vectors[0],self.repo.owner_key(context.user_id),args.kinds,
                            min(12,self.settings.memory_search_candidates))
                    candidates=sorted((r for r in candidates if r['distance']<=self.settings.memory_max_cosine_distance),key=lambda r:r['distance'])
                    hits=await self.repo.resolve_hits(context.user_id,candidates,prepared.user_memory_revision)
                    if args.scope=='current_conversation':
                        hits=[h for h in hits if h.source_conversation_id==context.conversation_id]
                        # An older injected/index implementation may ignore the
                        # source filter. Retry only when it produced no current
                        # hit; SQL ownership and conversation filtering remain
                        # authoritative below.
                        if not hits:
                            fallback=await self.vector.query(vectors[0],self.repo.owner_key(context.user_id),args.kinds,
                                min(12,self.settings.memory_search_candidates))
                            fallback=sorted((r for r in fallback if r['distance']<=self.settings.memory_max_cosine_distance),key=lambda r:r['distance'])
                            hits=[h for h in await self.repo.resolve_hits(context.user_id,fallback,prepared.user_memory_revision)
                                if h.source_conversation_id==context.conversation_id]
                items=[];counter=Utf8TokenCounter()
                for hit in hits:
                    trial=items+[hit]
                    if counter.count_text(''.join(h.model_dump_json() for h in trial))>self.settings.memory_search_max_tokens: continue
                    items=trial
                    if len(items)>=min(args.top_k,self.settings.memory_search_top_k): break
                result=MemorySearchResult(status='matched' if items else 'empty',mode=args.mode,items=items,
                    degraded_code='MEMORY_SCOPE_FORCED_CURRENT' if forced_scope else None)
        except asyncio.CancelledError: raise
        except Exception as error:
            code=error.code if isinstance(error,AppError) else 'MEMORY_SEARCH_UNAVAILABLE'
            result=MemorySearchResult(status='unavailable',mode=args.mode,degraded_code=code)
        try:
            async with asyncio.timeout(2):
                activity=await self.repo.audit(context,consumer,'search','succeeded' if result.items else 'empty' if result.status=='empty' else 'failed',
                    len(result.items),code=result.degraded_code,elapsed=round((monotonic()-started)*1000),
                    query=args.query if args.mode=='semantic' else args.model_dump())
                await publish(activity)
        except Exception:
            # Do not deliver unaudited private content.
            return MemorySearchResult(status='unavailable',mode=args.mode,degraded_code='MEMORY_AUDIT_UNAVAILABLE')
        if result.items:
            recalled=budget.memory_recalled.setdefault(consumer,{})
            recalled.update({hit.memory_id:hit.record_version for hit in result.items if hit.kind=='episodic'})
            if args.mode=='conversation_start':
                budget.memory_start_recalled.setdefault(consumer,{}).update({hit.memory_id:hit.record_version for hit in result.items})
        return result

    def _source_result(self,args,version,conversation_id,messages,conversation_start=False):
        selected=[]
        def result(items):
            next_offset=args.offset+len(items)
            source=MemorySource(memory_id=args.memory_id,record_version=version,source_conversation_id=conversation_id,
                messages=items,offset=args.offset,limit=args.limit,next_offset=next_offset if next_offset<len(messages) else None,
                conversation_start=conversation_start)
            return MemorySourceResult(status='matched',source=source)
        def fits(items): return len(result(items).model_dump_json().encode('utf-8'))<=self.settings.memory_source_max_tokens
        for row in messages[args.offset:args.offset+args.limit]:
            message=SourceMessage(**row.model_dump())
            if fits(selected+[message]): selected.append(message);continue
            # A partial original is labelled explicitly and ends this page.
            low,high=0,len(message.content)
            while low<high:
                middle=(low+high+1)//2
                fragment=message.model_copy(update={'content':message.content[:middle],'content_truncated':True})
                if fits(selected+[fragment]): low=middle
                else: high=middle-1
            if low:
                selected.append(message.model_copy(update={'content':message.content[:low],'content_truncated':True}))
            break
        if not selected: return MemorySourceResult(status='unavailable',degraded_code='MEMORY_SOURCE_OUTPUT_LIMIT')
        return result(selected)

    async def read_source(self,context,consumer,args,prepared,results):
        await self.repo.chat.state(context.user_id,context.conversation_id)
        args=MemorySourceArgs.model_validate(args)
        if not self.settings.three_level_memory_enabled or prepared.memory_policy!='three_level_v1':
            return MemorySourceResult(status='unavailable',degraded_code='MEMORY_DISABLED')
        budget=current_budget.get()
        if budget is None or not await budget.reserve_memory_source(consumer,
            self.settings.memory_source_max_calls_per_run,self.settings.memory_source_per_consumer):
            return MemorySourceResult(status='limit_reached',degraded_code='MEMORY_SOURCE_LIMIT')
        started=monotonic()
        recalled=budget.memory_recalled.get(consumer,{})
        hit=next((hit for result in results if isinstance(result,MemorySearchResult) for hit in result.items
            if hit.memory_id==args.memory_id and hit.kind=='episodic' and recalled.get(hit.memory_id)==hit.record_version),None)
        if hit is None and args.memory_id in recalled:
            from app.schemas.memory_retrieval import MemoryRetrievalResult
            if any(isinstance(r,MemoryRetrievalResult) and any(i.kind=='episodic' and i.id==args.memory_id for i in r.items) for r in results):
                candidates=await self.repo.hit_candidates(context.user_id,[args.memory_id])
                matches=await self.repo.resolve_hits(context.user_id,candidates,prepared.user_memory_revision)
                hit=next((h for h in matches if h.kind=='episodic' and h.record_version==recalled[args.memory_id]),None)
        result=MemorySourceResult(status='empty',degraded_code='MEMORY_SOURCE_NOT_RECALLED')
        if hit:
            try:
                async with asyncio.timeout(min(self.settings.memory_source_timeout_seconds,max(.001,context.deadline-monotonic()))):
                    messages=await self.repo.source_messages(context.user_id,args.memory_id,hit.record_version,prepared.user_memory_revision)
                    is_start=budget.memory_start_recalled.get(consumer,{}).get(hit.memory_id)==hit.record_version
                    if is_start:
                        anchors=await self.repo.conversation_start_hit(context.user_id,context.conversation_id,prepared.user_memory_revision)
                        if not any(h.memory_id==hit.memory_id and h.record_version==hit.record_version for h in anchors): messages=[]
                    result=self._source_result(args,hit.record_version,hit.source_conversation_id,messages,is_start) if messages else MemorySourceResult(status='empty',degraded_code='MEMORY_SOURCE_UNAVAILABLE')
            except asyncio.CancelledError: raise
            except Exception:
                result=MemorySourceResult(status='unavailable',degraded_code='MEMORY_SOURCE_UNAVAILABLE')
        try:
            async with asyncio.timeout(2):
                count=len(result.source.messages) if result.source else 0
                activity=await self.repo.audit(context,consumer,'read_source','succeeded' if count else 'empty' if result.status=='empty' else 'failed',
                    count,code=result.degraded_code,elapsed=round((monotonic()-started)*1000),query=args.model_dump())
                await publish(activity)
        except asyncio.CancelledError: raise
        except Exception: return MemorySourceResult(status='unavailable',degraded_code='MEMORY_AUDIT_UNAVAILABLE')
        return result

    async def revalidate(self,context,results,prepared):
        # No cached text is trusted after an edit/delete, even inside the same run.
        output=[]
        for result in results:
            from app.schemas.memory_retrieval import MemoryRetrievalResult
            if isinstance(result,MemoryRetrievalResult):
                if result.query_id is None: output.append(result);continue
                from app.services.memory_retrieval import MemoryRetrievalService
                output.append(await MemoryRetrievalService(self,publish).revalidate(context,result));continue
            if isinstance(result,ChatHistoryResult):
                if result.query_id is None: output.append(result);continue
                from app.services.chat_history import ChatHistoryService
                output.append(await ChatHistoryService(self.repo,self.settings,publish).revalidate(context,result));continue
            if isinstance(result,MemorySourceResult):
                if result.source is None: output.append(result);continue
                source=result.source
                try:
                    async with asyncio.timeout(min(self.settings.memory_source_timeout_seconds,max(.001,context.deadline-monotonic()))):
                        messages=await self.repo.source_messages(context.user_id,source.memory_id,source.record_version,prepared.user_memory_revision)
                        if source.conversation_start:
                            anchors=await self.repo.conversation_start_hit(context.user_id,context.conversation_id,prepared.user_memory_revision)
                            if not any(h.memory_id==source.memory_id and h.record_version==source.record_version for h in anchors): messages=[]
                        refreshed=self._source_result(MemorySourceArgs(memory_id=source.memory_id,offset=source.offset,limit=source.limit),
                            source.record_version,source.source_conversation_id,messages,source.conversation_start) if messages else MemorySourceResult(status='empty',degraded_code='MEMORY_SOURCE_UNAVAILABLE')
                except asyncio.CancelledError: raise
                except Exception: refreshed=MemorySourceResult(status='unavailable',degraded_code='MEMORY_SOURCE_UNAVAILABLE')
                output.append(refreshed);continue
            if not result.items: output.append(result);continue
            expected={(h.memory_id,h.record_version) for h in result.items}
            if result.mode=='conversation_start':
                try:
                    async with asyncio.timeout(min(self.settings.memory_search_timeout_seconds,max(.001,context.deadline-monotonic()))):
                        hits=await self.repo.conversation_start_hit(context.user_id,context.conversation_id,prepared.user_memory_revision)
                        hits=[h for h in hits if (h.memory_id,h.record_version) in expected]
                except asyncio.CancelledError: raise
                except Exception:
                    output.append(MemorySearchResult(status='unavailable',mode=result.mode,degraded_code='MEMORY_SEARCH_UNAVAILABLE'));continue
            else:
                candidates=await self.repo.hit_candidates(context.user_id,[h.memory_id for h in result.items])
                candidates=[c for c in candidates if (c['id'],c['record_version']) in expected]
                hits=await self.repo.resolve_hits(context.user_id,candidates,prepared.user_memory_revision)
            output.append(MemorySearchResult(status='matched' if hits else 'empty',mode=result.mode,items=hits))
        return output


class RecallController:
    def __init__(self,model,search,settings): self.model,self.search,self.settings=model,search,settings

    async def recall(self,context,consumer,prepared,execution_state=None):
        if not self.settings.three_level_memory_enabled or prepared.memory_policy!='three_level_v1': return []
        budget=current_budget.get()
        if budget is None: return []
        existing=budget.memory_observations.get(consumer,[])
        existing=await self.search.revalidate(context,existing,prepared)
        if execution_state and execution_state.get('phase')=='compose': return existing
        while budget.recall_decisions.get(consumer,0)<9:
            existing=await self.search.revalidate(context,existing,prepared)
            budget.recall_decisions[consumer]=budget.recall_decisions.get(consumer,0)+1
            remaining=self.settings.memory_search_per_consumer-budget.memory_consumers.get(consumer,0)
            remaining_sources=self.settings.memory_source_per_consumer-budget.memory_source_consumers.get(consumer,0)
            remaining_history=self.settings.memory_history_per_consumer-budget.memory_history_consumers.get(consumer,0)
            remaining_retrievals=self.settings.memory_retrieval_per_consumer-budget.memory_retrieval_consumers.get(consumer,0)
            if remaining<=0 and remaining_sources<=0 and remaining_history<=0 and remaining_retrievals<=0: break
            if context.deadline-monotonic()<=self.settings.orchestration_finalize_reserve_seconds: break
            request=RecallRequest(agent_id=consumer,message=context.message,
                history=[dict(role=r[0],content=r[1]) for r in prepared.rows],observations=existing,
                remaining_searches=remaining,remaining_source_reads=remaining_sources,execution_state=execution_state,
                remaining_history_queries=remaining_history,
                remaining_retrievals=remaining_retrievals,
                retrieval_protocol='unified',current_time=getattr(prepared,'prepared_at',None),
                working_archived_through_seq=getattr(prepared,'working_archived_through_seq',0))
            try:
                async with asyncio.timeout(min(self.settings.memory_recall_decision_timeout_seconds,max(.001,context.deadline-monotonic()))):
                    decision=RecallAdapter.validate_python(await self.model.decide(request))
            except asyncio.CancelledError: raise
            except Exception as error:
                if isinstance(error,AppError) and (error.status in (401,403,404) or error.code=='MEMORY_RECALL_INPUT_LIMIT'): raise
                code=error.code if isinstance(error,AppError) else 'MEMORY_RECALL_SCHEMA_INVALID' if isinstance(error,ValidationError) else 'MEMORY_RECALL_UNAVAILABLE'
                existing.append(MemorySearchResult(status='unavailable',degraded_code=code))
                with contextlib.suppress(Exception):
                    activity=await self.search.repo.audit(context,consumer,'search','deferred',code=code)
                    await publish(activity)
                break
            if decision.kind=='continue': break
            if decision.kind=='retrieve':
                existing.append(await self.search.retrieve(context,consumer,decision.arguments,prepared))
            elif decision.kind=='query_history':
                existing.append(await self.search.query_history(context,consumer,decision.arguments,prepared))
            elif decision.kind=='read_source':
                existing.append(await self.search.read_source(context,consumer,decision.arguments,prepared,existing))
            else: existing.append(await self.search.search(context,consumer,decision.arguments,prepared))
        budget.memory_observations[consumer]=existing
        return await self.search.revalidate(context,existing,prepared)
