"""Bounded SQL history reads with run-local, consumer-bound continuation grants."""
import asyncio
from datetime import datetime, timezone
from time import monotonic
from uuid import uuid4

from app.schemas.memory import ChatHistoryArgs, ChatHistoryResult
from app.services.run_budget import current_budget
from app.services.memory_scope import enforce_scope


def binding(context, consumer):
    return context.user_id, context.conversation_id, context.run_id, consumer


def normalized(args):
    values=args.model_dump(exclude={'cursor'})
    for field in ('start_time','end_time'):
        if values[field]:
            values[field]=datetime.fromisoformat(values[field].replace('Z','+00:00')).astimezone(timezone.utc).isoformat()
    return ChatHistoryArgs(**values)


class ChatHistoryService:
    def __init__(self,repo,settings,publish):
        self.repo,self.settings,self.publish=repo,settings,publish

    def result(self,query_id,state,rows,total,next_cursor):
        selected=[]
        def build(items):
            has_more=len(items)<len(rows) or state['offset']+len(items)<total
            return ChatHistoryResult(status='matched' if items else 'empty',query_id=query_id,filters=state['filters'],
                messages=items,total_matches=total,offset=state['offset'],next_cursor=next_cursor if has_more else None,
                has_more=has_more,complete=not has_more and state['offset']==0 and not any(m.content_truncated for m in items))
        def fits(items): return len(build(items).model_dump_json().encode('utf-8'))<=self.settings.memory_history_max_tokens
        for row in rows[:state['filters'].limit]:
            if fits(selected+[row]): selected.append(row);continue
            # Preserve complete originals across pages. Fragment only when a
            # single message cannot fit an otherwise empty page.
            if selected: break
            low,high=0,len(row.content)
            while low<high:
                middle=(low+high+1)//2
                if fits(selected+[row.model_copy(update={'content':row.content[:middle],'content_truncated':True})]): low=middle
                else: high=middle-1
            if low: selected.append(row.model_copy(update={'content':row.content[:low],'content_truncated':True}))
            break
        if (rows and not selected) or not fits(selected):
            return ChatHistoryResult(status='unavailable',degraded_code='MEMORY_HISTORY_OUTPUT_LIMIT')
        return build(selected)

    async def query(self,context,consumer,args,prepared):
        await self.repo.chat.state(context.user_id,context.conversation_id)
        args=ChatHistoryArgs.model_validate(args)
        effective_scope, forced_scope = enforce_scope(args.scope, context.message)
        if effective_scope != args.scope:
            args = args.model_copy(update={'scope': effective_scope})
        if not self.settings.three_level_memory_enabled or prepared.memory_policy!='three_level_v1':
            return ChatHistoryResult(status='unavailable',degraded_code='MEMORY_DISABLED')
        budget=current_budget.get()
        if budget is None or not await budget.reserve_memory_history(consumer,
            self.settings.memory_history_max_calls_per_run,self.settings.memory_history_per_consumer):
            return ChatHistoryResult(status='limit_reached',degraded_code='MEMORY_HISTORY_LIMIT')
        filters=normalized(args)
        state=dict(binding=binding(context,consumer),filters=filters,snapshot=prepared.prepared_at,anchor=None,offset=0)
        if args.cursor:
            continuation=budget.history_cursors.get(args.cursor)
            if not continuation or continuation['binding']!=state['binding'] or continuation['filters']!=filters:
                return ChatHistoryResult(status='unavailable',degraded_code='MEMORY_HISTORY_CURSOR_INVALID')
            state=dict(continuation)
        started=monotonic();query_id=str(uuid4());next_cursor=str(uuid4())
        try:
            async with asyncio.timeout(min(self.settings.memory_history_timeout_seconds,max(.001,context.deadline-monotonic()))):
                rows,total=await self.repo.history_page(context.user_id,context.conversation_id,context.run_id,
                    filters,state['snapshot'],state['anchor'])
                result=self.result(query_id,state,rows,total,next_cursor)
                if forced_scope:
                    result=result.model_copy(update={'degraded_code':'MEMORY_SCOPE_FORCED_CURRENT'})
        except asyncio.CancelledError: raise
        except Exception:
            result=ChatHistoryResult(status='unavailable',degraded_code='MEMORY_HISTORY_UNAVAILABLE')
        try:
            async with asyncio.timeout(2):
                activity=await self.repo.audit(context,consumer,'query_history',
                    'succeeded' if result.messages else 'empty' if result.status=='empty' else 'failed',len(result.messages),
                    code=result.degraded_code,elapsed=round((monotonic()-started)*1000),query=args.model_dump())
                await self.publish(activity)
        except asyncio.CancelledError: raise
        except Exception: return ChatHistoryResult(status='unavailable',degraded_code='MEMORY_AUDIT_UNAVAILABLE')
        if result.status in ('matched','empty'):
            budget.history_queries[query_id]={**state,'message_ids':[m.id for m in result.messages],
                'total':total,'next_cursor':next_cursor,'result':result}
            if result.next_cursor and result.messages:
                last=result.messages[-1]
                budget.history_cursors[result.next_cursor]={**state,'offset':state['offset']+len(result.messages),
                    'anchor':(last.source_time,last.conversation_id,last.seq,last.id)}
        return result

    async def revalidate(self,context,result):
        budget=current_budget.get()
        state=budget.history_queries.get(result.query_id) if budget is not None else None
        if not state or state['binding'][:3]!=(context.user_id,context.conversation_id,context.run_id):
            return ChatHistoryResult(status='unavailable',degraded_code='MEMORY_HISTORY_UNAVAILABLE')
        try:
            async with asyncio.timeout(min(self.settings.memory_history_timeout_seconds,max(.001,context.deadline-monotonic()))):
                rows,total=await self.repo.history_page(context.user_id,context.conversation_id,context.run_id,
                    state['filters'],state['snapshot'],state['anchor'])
                refreshed=self.result(result.query_id,state,rows,total,state['next_cursor'])
                # A changed/deleted row must revoke this page, never replace it
                # with a different set under the old coverage declaration.
                if [m.id for m in refreshed.messages]!=state['message_ids'] or total!=state['total']:
                    return ChatHistoryResult(status='unavailable',degraded_code='MEMORY_HISTORY_CHANGED')
                return refreshed
        except asyncio.CancelledError: raise
        except Exception: return ChatHistoryResult(status='unavailable',degraded_code='MEMORY_HISTORY_UNAVAILABLE')
