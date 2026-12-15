"""Durable audit: no raw arguments, prompts, user text, or tool result bodies."""
from uuid import uuid4

from sqlalchemy import select

from app.adapters.database import db_now
from app.core.errors import AppError
from app.models.chat import ChatRun
from app.models.tools import ToolCall
from app.schemas.tools import ToolActivity


MESSAGES = {'running': '正在处理模拟校园服务。', 'succeeded': '模拟工具处理完成。',
            'failed': '处理失败，请核对业务状态。', 'blocked': '工具请求未通过校验。', 'interrupted': '处理已中断。'}


def activity(row):
    return ToolActivity(tool_call_id=row.id, tool_name=row.tool_name, status=row.status,
                        elapsed_ms=row.elapsed_ms, error_code=row.error_code, message=MESSAGES[row.status]).model_dump()


class ToolRepository:
    def __init__(self, database, chat_repository):
        self.db, self.chat = database, chat_repository

    async def start(self, context, name, summary):
        async with self.db.session() as s, s.begin():
            await self.chat._live(s, context.user_id, context.conversation_id, context.run_id)
            row = ToolCall(id=str(uuid4()), conversation_id=context.conversation_id, run_id=context.run_id,
                           user_id=context.user_id, tool_name=name, status='running', arguments_summary=summary,
                           elapsed_ms=0)
            s.add(row)
            await s.flush()
            return activity(row)

    async def finish(self, context, identity, status, elapsed, *, code=None, error_type=None, result_summary=None):
        async with self.db.session() as s, s.begin():
            await self.chat.owned(s, context.user_id, context.conversation_id)
            row = await s.get(ToolCall, identity)
            if not row or (row.user_id, row.conversation_id, row.run_id) != (context.user_id, context.conversation_id, context.run_id):
                raise AppError('TOOL_CALL_NOT_FOUND', '工具记录不存在。', 404)
            if row.status == 'running':
                row.status, row.elapsed_ms, row.error_code, row.error_type = status, elapsed, code, error_type
                row.result_summary, row.finished_at = result_summary, await db_now(s)
            return activity(row)

    async def list_for_runs(self, user, cid, run_ids, *, session=None):
        if session is None:
            async with self.db.session() as session:
                return await self.list_for_runs(user, cid, run_ids, session=session)
        await self.chat.owned(session, user, cid)
        if not run_ids:
            return {}
        rows = (await session.scalars(select(ToolCall).where(ToolCall.user_id == user,
            ToolCall.conversation_id == cid, ToolCall.run_id.in_(run_ids))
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
