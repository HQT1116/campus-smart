"""Durable audit: no raw arguments, prompts, user text, or tool result bodies."""
from uuid import uuid4

from sqlalchemy import select

from app.adapters.database import db_now
from app.core.errors import AppError
from app.models.chat import ChatRun, Message
from app.models.tools import ToolCall
from app.schemas.tools import ToolActivity, RuntimeToolActivity
from app.schemas.run_state import authorization_state,authorize_v5_action


MESSAGES = {'running': '正在处理模拟校园服务。', 'succeeded': '模拟工具处理完成。',
            'failed': '处理失败，请核对业务状态。', 'blocked': '工具请求未通过校验。', 'interrupted': '处理已中断。'}


def activity(row):
    cls = RuntimeToolActivity if row.step_no is not None else ToolActivity
    extra = {'step_no':row.step_no} if row.step_no is not None else {}
    return cls(tool_call_id=row.id, tool_name='unregistered' if row.tool_name in ('knowledge_search','knowledge_read') else row.tool_name, status=row.status,
                        elapsed_ms=row.elapsed_ms, error_code=row.error_code, message=MESSAGES[row.status],task_id=row.task_id,**extra).model_dump()


class ToolRepository:
    def __init__(self, database, chat_repository):
        self.db, self.chat = database, chat_repository

    async def authorize_invocation(self, context, identity, name, *, session=None):
        if session is None:
            async with self.db.session() as session, session.begin():
                return await self.authorize_invocation(context, identity, name, session=session)
        _, run, _ = await self.chat._live(session, context.user_id, context.conversation_id, context.run_id)
        row = await session.scalar(select(ToolCall).where(ToolCall.id == identity).with_for_update())
        expected = (context.user_id, context.conversation_id, context.run_id, context.task_id, getattr(context, 'step_no', None), name)
        if not row or (row.user_id, row.conversation_id, row.run_id, row.task_id, row.step_no, row.tool_name) != expected or row.status != 'running':
            raise AppError('TOOL_AUDIT_UNAVAILABLE', '工具审计关联无效。', 503)
        message = await session.get(Message, run.assistant_message_id)
        authorize_v5_action(message.message_metadata or {},context.task_id,'tool',name)
        metadata = authorization_state(message.message_metadata or {})
        if context.task_id is not None:
            if metadata.get('schema_version') == 4:
                valid = any(t['assignment']['task_id'] == context.task_id and t['status'] == 'running' for t in metadata['tasks'])
                from app.models.agent_steps import AgentStep
                step = await session.scalar(select(AgentStep).where(AgentStep.run_id == context.run_id,
                    AgentStep.user_id == context.user_id, AgentStep.task_id == context.task_id,
                    AgentStep.step_no == getattr(context, 'step_no', None), AgentStep.status == 'running', AgentStep.action_name == name))
                if step is None and name == 'knowledge_read':
                    step = await session.scalar(select(AgentStep).where(AgentStep.run_id == context.run_id,
                        AgentStep.user_id == context.user_id, AgentStep.task_id == context.task_id,
                        AgentStep.step_no == getattr(context, 'step_no', None), AgentStep.status == 'running',
                        AgentStep.action_name == 'knowledge_search'))
                valid = valid and step is not None
            else:
                valid = metadata.get('schema_version') == 3 and any(t['task_id'] == context.task_id and t['status'] == 'running'
                    for t in metadata.get('orchestration', {}).get('tasks', []))
            if not valid: raise AppError('TOOL_TASK_INVALID', '工具任务归属无效。', 409)
        elif metadata.get('schema_version') in (3, 4):
            raise AppError('TOOL_TASK_INVALID', '工具任务归属无效。', 409)
        return row

    async def start(self, context, name, summary):
        async with self.db.session() as s, s.begin():
            _, run, _ = await self.chat._live(s, context.user_id, context.conversation_id, context.run_id)
            message=await s.get(Message,run.assistant_message_id)
            authorize_v5_action(message.message_metadata or {},context.task_id,'tool',name)
            metadata=authorization_state(message.message_metadata or {})
            if context.task_id is not None:
                if metadata.get('schema_version')==4:
                    tasks=metadata['tasks']
                    valid=any(t['assignment']['task_id']==context.task_id and t['status']=='running' for t in tasks)
                    from app.models.agent_steps import AgentStep
                    step=await s.scalar(select(AgentStep).where(AgentStep.run_id==context.run_id,
                        AgentStep.user_id==context.user_id,AgentStep.task_id==context.task_id,
                        AgentStep.step_no==getattr(context,'step_no',None),AgentStep.status=='running'))
                    valid=valid and step is not None and (step.action_name==name or (name=='knowledge_read' and step.action_name=='knowledge_search'))
                else:
                    tasks=metadata.get('orchestration',{}).get('tasks',[])
                    valid=metadata.get('schema_version')==3 and any(t['task_id']==context.task_id and t['status']=='running' for t in tasks)
                if not valid:
                    raise AppError('TOOL_TASK_INVALID','工具任务归属无效。',409)
            elif metadata.get('schema_version') in (3,4):
                raise AppError('TOOL_TASK_INVALID','工具任务归属无效。',409)
            row = ToolCall(id=str(uuid4()), conversation_id=context.conversation_id, run_id=context.run_id,
                           user_id=context.user_id, task_id=context.task_id, step_no=getattr(context,'step_no',None), tool_name=name, status='running', arguments_summary=summary,
                           elapsed_ms=0)
            s.add(row)
            await s.flush()
            return activity(row)

    async def finish(self, context, identity, status, elapsed, *, code=None, error_type=None, result_summary=None):
        async with self.db.session() as s, s.begin():
            await self.chat.owned(s, context.user_id, context.conversation_id)
            row = await s.get(ToolCall, identity)
            if not row or (row.user_id, row.conversation_id, row.run_id, row.task_id) != (context.user_id, context.conversation_id, context.run_id, context.task_id):
                raise AppError('TOOL_CALL_NOT_FOUND', '工具记录不存在。', 404)
            if row.status == 'running':
                row.status, row.elapsed_ms, row.error_code, row.error_type = status, elapsed, code, error_type
                row.result_summary = {**(row.result_summary or {}),**(result_summary or {})} or None
                row.finished_at = await db_now(s)
            return activity(row)

    async def list_task_preview_ids(self,user,cid,rid,task_id):
        async with self.db.session() as s:
            await self.chat.owned(s,user,cid)
            rows=(await s.scalars(select(ToolCall).where(ToolCall.user_id==user,ToolCall.conversation_id==cid,
                ToolCall.run_id==rid,ToolCall.task_id==task_id,
                ToolCall.tool_name.in_(('preview_reservation','preview_bill'))).order_by(ToolCall.created_at,ToolCall.id))).all()
            return list(dict.fromkeys((r.result_summary or {})['preview_id'] for r in rows if (r.result_summary or {}).get('preview_id')))

    async def settle_task(self,user,cid,rid,task_id):
        """Called after child shutdown, before task terminal publication."""
        async with self.db.session() as s,s.begin():
            _,_,now=await self.chat._live(s,user,cid,rid)
            rows=(await s.scalars(select(ToolCall).where(ToolCall.user_id==user,ToolCall.conversation_id==cid,
                ToolCall.run_id==rid,ToolCall.task_id==task_id,ToolCall.status=='running'))).all()
            for row in rows:
                row.status,row.error_code,row.error_type='interrupted','TOOL_INTERRUPTED','TaskTerminated'
                row.elapsed_ms=max(0,round((now-row.created_at).total_seconds()*1000))
                row.finished_at=now
        return (await self.list_for_runs(user,cid,[rid])).get(rid,[])

    async def list_for_runs(self, user, cid, run_ids, *, session=None):
        if session is None:
            async with self.db.session() as session:
                return await self.list_for_runs(user, cid, run_ids, session=session)
        await self.chat.owned(session, user, cid)
        if not run_ids:
            return {}
        rows = (await session.scalars(select(ToolCall).where(ToolCall.user_id == user,
            ToolCall.conversation_id == cid, ToolCall.run_id.in_(run_ids), ToolCall.tool_name.not_in(('knowledge_search','knowledge_read')))
            .order_by(ToolCall.created_at, ToolCall.id))).all()
        result = {}
        for row in rows:
            result.setdefault(row.run_id, []).append(activity(row))
        return result

    async def recover(self):
        async with self.db.session() as s, s.begin():
            now = await db_now(s)
            rows = (await s.scalars(select(ToolCall).join(ChatRun, ToolCall.run_id == ChatRun.id)
                .where(ToolCall.status == 'running',
                       (ChatRun.status.not_in(('pending', 'running'))) | (ChatRun.lease_expires_at <= now))
                .limit(100))).all()
            for row in rows:
                row.status, row.error_code, row.error_type = 'interrupted', 'TOOL_INTERRUPTED', 'RunTerminated'
                row.elapsed_ms = max(0, round((now - row.created_at).total_seconds() * 1000))
                row.finished_at = now
