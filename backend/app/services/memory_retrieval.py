"""Unified bounded retrieval, RRF fusion, projections and run-local continuations."""
import asyncio
from time import monotonic
from uuid import uuid4

from app.core.errors import AppError
from app.repositories.memory import digest
from app.repositories.memory_retrieval import RetrievalRepository,key
from app.schemas.memory_retrieval import MemoryRetrievalArgs,MemoryRetrievalItem,MemoryRetrievalResult
from app.services.run_budget import current_budget
from app.services.memory_scope import enforce_scope


def binding(context,consumer): return context.user_id,context.conversation_id,context.run_id,consumer


def descriptor(row):
    return dict(key=(row['kind'],row['id']),version=row.get('record_version'),hash=digest(row['content']),
        score=row.get('score'),matched_by=row.get('matched_by',[]),origin=row.get('origin'))


class MemoryRetrievalService:
    def __init__(self,search,publish):
        self.search,self.repo,self.settings,self.publish=search,search.repo,search.settings,publish
        self.sql=RetrievalRepository(self.repo)

    async def semantic(self,context,args,state):
        kinds=[k for k in args.targets if k!='chat_message']
        if 'chat_message' in args.targets and 'episodic' not in kinds: kinds.append('episodic')
        try:
            async with asyncio.timeout(max(.001,self.settings.memory_retrieval_timeout_seconds*.6)):
                vectors=await self.search.embedding.embed([args.rewritten_query or args.query])
                try:
                    candidates=await self.search.vector.query(vectors[0],self.repo.owner_key(context.user_id),kinds,
                        self.settings.memory_search_candidates,
                        context.conversation_id if args.scope=='current_conversation' else None)
                except TypeError:
                    candidates=await self.search.vector.query(vectors[0],self.repo.owner_key(context.user_id),kinds,self.settings.memory_search_candidates)
                if args.scope=='current_conversation' and not candidates:
                    candidates=await self.search.vector.query(vectors[0],self.repo.owner_key(context.user_id),kinds,self.settings.memory_search_candidates)
        except asyncio.CancelledError: raise
        except Exception: raise AppError('MEMORY_RETRIEVAL_VECTOR_UNAVAILABLE','向量检索暂时不可用。',503) from None
        candidates=sorted((r for r in candidates if r['distance']<=self.settings.memory_max_cosine_distance),key=lambda r:r['distance'])
        hits=await self.repo.resolve_hits(context.user_id,candidates,state['revision'])
        if args.scope=='current_conversation':
            hits=[h for h in hits if h.source_conversation_id==context.conversation_id]
            if not hits:
                fallback=await self.search.vector.query(vectors[0],self.repo.owner_key(context.user_id),kinds,self.settings.memory_search_candidates)
                fallback=sorted((r for r in fallback if r['distance']<=self.settings.memory_max_cosine_distance),key=lambda r:r['distance'])
                hits=[h for h in await self.repo.resolve_hits(context.user_id,fallback,state['revision'])
                    if h.source_conversation_id==context.conversation_id]
        rows=[]
        for hit in hits:
            if hit.kind in args.targets:
                found=await self.sql.hydrate(context,args,state,[(hit.kind,hit.memory_id)])
                rows.extend(found)
            if hit.kind=='episodic' and 'chat_message' in args.targets:
                messages=await self.repo.source_messages(context.user_id,hit.memory_id,hit.record_version,state['revision'])
                found=await self.sql.hydrate(context,args,state,[('chat_message',m.id) for m in messages])
                for row in found: row['origin']=(hit.memory_id,hit.record_version)
                rows.extend(found)
        seen=set();unique=[]
        for row in rows:
            identity=(row['kind'],row['id'])
            if identity not in seen: seen.add(identity);unique.append(row)
        return unique

    async def ranked(self,context,args,state):
        notices=[*state.get('notices',[]),'CANDIDATE_SCOPE']
        if 'chat_message' in args.targets: notices.append('EPISODE_SOURCE_SEMANTICS')
        semantic=[]
        try:
            semantic=await self.semantic(context,args,state)
        except asyncio.CancelledError: raise
        except AppError as error:
            if args.mode!='hybrid' or error.code!='MEMORY_RETRIEVAL_VECTOR_UNAVAILABLE': raise
            notices.append('VECTOR_UNAVAILABLE')
        keyword=[]
        if args.mode=='hybrid': keyword,_=await self.sql.page(context,args,state,ranked=True)
        merged={}
        for name,branch in [('semantic',semantic),('keyword',keyword)]:
            for rank,row in enumerate(branch,1):
                identity=(row['kind'],row['id'])
                if identity not in merged: merged[identity]={**row,'score':0.,'matched_by':[]}
                merged[identity]['score']+=1/(60+rank)
                merged[identity]['matched_by'].append(name)
        rows=sorted(merged.values(),key=lambda r:(-r['score'],key(r)))
        return [descriptor(r) for r in rows],notices

    async def candidate_rows(self,context,args,state):
        candidates=state['candidates'][state['offset']:state['offset']+args.limit+1]
        rows=await self.sql.hydrate(context,args,state,[tuple(d['key']) for d in candidates])
        by_key={(r['kind'],r['id']):r for r in rows};origins={};result=[]
        for item in candidates:
            row=by_key.get(tuple(item['key']))
            if not row or row.get('record_version')!=item['version'] or digest(row['content'])!=item['hash']:
                raise AppError('MEMORY_RETRIEVAL_CHANGED','记忆结果已变更，请重新检索。',503)
            if item['origin']:
                identity,version=item['origin']
                if identity not in origins:
                    origins[identity]={m.id for m in await self.repo.source_messages(context.user_id,identity,version,state['revision'])}
                if row['id'] not in origins[identity]: raise AppError('MEMORY_RETRIEVAL_CHANGED','记忆来源已失效。',503)
            result.append({**row,'score':item['score'],'matched_by':item['matched_by'],'origin':item['origin']})
        return result

    def result(self,args,state,rows,total,query_id,next_cursor):
        selected=[];ranked=args.mode in ('semantic','hybrid');fields=args.return_fields
        def build(items):
            more=state['offset']+len(items)<total
            notices=list(state.get('notices',[]))
            if more: notices.append('MORE_RESULTS')
            if 'content' not in fields: notices.append('FIELDS_OMITTED')
            if any(r.content_truncated for r in items): notices.append('CONTENT_TRUNCATED')
            complete=not ranked and not more and state['offset']==0 and 'content' in fields and not any(r.content_truncated for r in items)
            hints=[]
            if more: hints.append(f'本页返回{len(items)}条，仍有结果，可使用next_cursor继续查询。')
            if ranked: hints.append('仅覆盖有限相关候选，candidate_count不是全库匹配总数。')
            if 'FIELDS_OMITTED' in notices: hints.append('未返回正文，不能据此声称读完原文。')
            if 'CONTENT_TRUNCATED' in notices: hints.append('超长正文仅返回片段。')
            if 'VECTOR_UNAVAILABLE' in notices: hints.append('向量分支不可用，仅返回关键词分支结果。')
            return MemoryRetrievalResult(status='matched' if items else 'empty',mode=args.mode,query_id=query_id,
                retrieval_id=state['retrieval_id'],items=items,returned_fields=fields,
                total_matches=None if ranked else total,candidate_count=total if ranked else None,offset=state['offset'],
                has_more=more,next_cursor=next_cursor if more else None,complete=complete,
                partial=not complete,notices=notices,message=''.join(hints))
        def fits(items): return len(build(items).model_dump_json().encode('utf-8'))<=self.settings.memory_retrieval_max_tokens
        for row in rows[:args.limit]:
            projected={name:row.get(name) for name in fields}
            item=MemoryRetrievalItem(id=row['id'],kind=row['kind'],fields=projected)
            if fits(selected+[item]): selected.append(item);continue
            if selected: break
            if 'content' in fields:
                low,high=0,len(row['content'])
                while low<high:
                    mid=(low+high+1)//2
                    partial=item.model_copy(update={'fields':{**projected,'content':row['content'][:mid]},'content_truncated':True})
                    if fits([partial]): low=mid
                    else: high=mid-1
                if low: selected.append(item.model_copy(update={'fields':{**projected,'content':row['content'][:low]},'content_truncated':True}))
            break
        if (rows and not selected) or not fits(selected):
            return MemoryRetrievalResult(status='unavailable',mode=args.mode,degraded_code='MEMORY_RETRIEVAL_OUTPUT_LIMIT')
        return build(selected)

    async def retrieve(self,context,consumer,args,prepared):
        await self.repo.chat.state(context.user_id,context.conversation_id)
        args=MemoryRetrievalArgs.model_validate(args)
        effective_scope, forced_scope = enforce_scope(args.scope, context.message)
        if effective_scope != args.scope:
            args = args.model_copy(update={'scope': effective_scope})
        if not self.settings.three_level_memory_enabled or prepared.memory_policy!='three_level_v1':
            return MemoryRetrievalResult(status='unavailable',mode=args.mode,degraded_code='MEMORY_DISABLED')
        budget=current_budget.get()
        if budget is None or not await budget.reserve_retrieval(consumer,self.settings.memory_retrieval_max_calls_per_run,self.settings.memory_retrieval_per_consumer):
            return MemoryRetrievalResult(status='limit_reached',mode=args.mode,degraded_code='MEMORY_RETRIEVAL_LIMIT')
        options=args.normalized();started=monotonic()
        state=dict(binding=binding(context,consumer),args=options,snapshot=prepared.prepared_at,
            revision=prepared.user_memory_revision,offset=0,anchor=None,retrieval_id=str(uuid4()))
        if forced_scope: state['notices']=['SCOPE_FORCED_CURRENT']
        query_id,next_cursor=str(uuid4()),str(uuid4())
        try:
            async with asyncio.timeout(min(self.settings.memory_retrieval_timeout_seconds,max(.001,context.deadline-monotonic()))):
                if args.cursor:
                    saved=budget.retrieval_cursors.get(args.cursor)
                    if not saved or saved['binding']!=state['binding'] or saved['args']!=options:
                        raise AppError('MEMORY_RETRIEVAL_CURSOR_INVALID','记忆查询游标无效。',400)
                    state=dict(saved)
                if options.mode in ('semantic','hybrid'):
                    if 'candidates' not in state:
                        state['candidates'],state['notices']=await self.ranked(context,options,state)
                    rows=await self.candidate_rows(context,options,state);total=len(state['candidates'])
                else: rows,total=await self.sql.page(context,options,state,state['anchor'])
                result=self.result(options,state,rows,total,query_id,next_cursor)
        except asyncio.CancelledError: raise
        except Exception as error:
            if isinstance(error,AppError) and error.status in (401,403,404): raise
            result=MemoryRetrievalResult(status='unavailable',mode=options.mode,
                degraded_code=error.code if isinstance(error,AppError) else 'MEMORY_RETRIEVAL_UNAVAILABLE')
        try:
            async with asyncio.timeout(2):
                activity=await self.repo.audit(context,consumer,'retrieve',
                    'succeeded' if result.items else 'empty' if result.status=='empty' else 'failed',len(result.items),
                    code=result.degraded_code,elapsed=round((monotonic()-started)*1000),query=args.model_dump())
                await self.publish(activity)
        except asyncio.CancelledError: raise
        except Exception: return MemoryRetrievalResult(status='unavailable',mode=options.mode,degraded_code='MEMORY_AUDIT_UNAVAILABLE')
        if result.status in ('matched','empty'):
            delivered=rows[:len(result.items)]
            budget.retrieval_queries[query_id]={**state,'delivered':[descriptor(r) for r in delivered],'total':total,'next_cursor':next_cursor}
            if result.next_cursor and delivered:
                budget.retrieval_cursors[next_cursor]={**state,'offset':state['offset']+len(delivered),'anchor':key(delivered[-1])}
            for row in delivered:
                if row['kind']=='episodic': budget.memory_recalled.setdefault(consumer,{})[row['id']]=row['record_version']
        return result

    async def revalidate(self,context,result):
        budget=current_budget.get();state=budget.retrieval_queries.get(result.query_id) if budget else None
        if not state or state['binding'][:3]!=(context.user_id,context.conversation_id,context.run_id):
            return MemoryRetrievalResult(status='unavailable',mode=result.mode,degraded_code='MEMORY_RETRIEVAL_UNAVAILABLE')
        args=state['args']
        try:
            async with asyncio.timeout(min(self.settings.memory_retrieval_timeout_seconds,max(.001,context.deadline-monotonic()))):
                if args.mode in ('semantic','hybrid'):
                    rows=await self.candidate_rows(context,args,state);total=len(state['candidates'])
                else: rows,total=await self.sql.page(context,args,state,state['anchor'])
                refreshed=self.result(args,state,rows,total,result.query_id,state['next_cursor'])
                if total!=state['total'] or [descriptor(r) for r in rows[:len(refreshed.items)]]!=state['delivered']:
                    raise AppError('MEMORY_RETRIEVAL_CHANGED','记忆查询结果已变更。',503)
                return refreshed
        except asyncio.CancelledError: raise
        except Exception:
            return MemoryRetrievalResult(status='unavailable',mode=args.mode,degraded_code='MEMORY_RETRIEVAL_CHANGED')
