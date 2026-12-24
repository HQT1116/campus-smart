from uuid import uuid4
from sqlalchemy import select
from app.adapters.database import db_now
from app.core.errors import AppError
from app.models.chat import Message, ChatRun
from app.models.agent_steps import AgentStep
from app.schemas.planner_loop import StepSnapshot
from app.schemas.run_state import authorization_state,authorize_v5_action


def view(row):
    return StepSnapshot(step_no=row.step_no,action_kind=row.action_kind,action_name=row.action_name,
        status=row.status,elapsed_ms=row.elapsed_ms,error_code=row.error_code).model_dump()


class AgentStepRepository:
    def __init__(self, database, chat): self.db,self.chat=database,chat

    async def start(self, context, task_id, step_no, summary):
        async with self.db.session() as session, session.begin():
            _,run,_=await self.chat._live(session,context.user_id,context.conversation_id,context.run_id)
            message=await session.get(Message,run.assistant_message_id)
            authorize_v5_action(message.message_metadata or {},task_id,summary['kind'],summary['name'],internal_step=True)
            metadata=authorization_state(message.message_metadata or {})
            if metadata.get('schema_version')!=4 or not any(t['assignment']['task_id']==task_id and t['status']=='running' for t in metadata['tasks']):
                raise AppError('AGENT_STEP_INVALID','步骤任务归属无效。',409)
            row=AgentStep(id=str(uuid4()),run_id=context.run_id,conversation_id=context.conversation_id,
                user_id=context.user_id,task_id=task_id,step_no=step_no,action_kind=summary['kind'],
                action_name=summary['name'],safe_summary={'fields':summary.get('fields',[])},status='running',elapsed_ms=0)
            session.add(row)
            await session.flush()
            return row.id,view(row)

    async def finish(self, context, identity, status, error_code, elapsed_ms):
        async with self.db.session() as session, session.begin():
            await self.chat.owned(session,context.user_id,context.conversation_id,lock=True)
            row=await session.get(AgentStep,identity)
            if row is None or (row.user_id,row.run_id,row.conversation_id)!=(context.user_id,context.run_id,context.conversation_id):
                raise AppError('AGENT_STEP_INVALID','步骤记录不存在。',404)
            if row.status=='running':
                row.status,row.error_code,row.elapsed_ms,row.finished_at=status,error_code,elapsed_ms,await db_now(session)
            return view(row)

    async def settle_task(self, context, task_id):
        async with self.db.session() as session, session.begin():
            await self.chat.owned(session,context.user_id,context.conversation_id,lock=True)
            rows=(await session.scalars(select(AgentStep).where(AgentStep.user_id==context.user_id,
                AgentStep.run_id==context.run_id,AgentStep.task_id==task_id,AgentStep.status=='running'))).all()
            for row in rows:
                row.status,row.error_code,row.finished_at='interrupted','AGENT_INTERRUPTED',await db_now(session)

    async def list_for_runs(self,context,run_ids):
        async with self.db.session() as session:
            await self.chat.owned(session,context.user_id,context.conversation_id)
            rows=(await session.scalars(select(AgentStep).where(AgentStep.user_id==context.user_id,
                AgentStep.conversation_id==context.conversation_id,AgentStep.run_id.in_(run_ids))
                .order_by(AgentStep.run_id,AgentStep.task_id,AgentStep.step_no))).all()
            result={}
            for row in rows: result.setdefault(row.run_id,[]).append(dict(task_id=row.task_id,**view(row)))
            return result

    async def recover(self):
        async with self.db.session() as session, session.begin():
            now=await db_now(session)
            rows=(await session.scalars(select(AgentStep).join(ChatRun,AgentStep.run_id==ChatRun.id).where(
                AgentStep.status=='running',(ChatRun.status.not_in(('pending','running')))|(ChatRun.lease_expires_at<=now)))).all()
            for row in rows: row.status,row.error_code,row.finished_at='interrupted','AGENT_INTERRUPTED',now
