"""Simulated business rules. Model tools may prepare; only HTTP user actions confirm."""
from datetime import timedelta
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import select, delete
from sqlalchemy.exc import IntegrityError

from app.adapters.database import db_now
from app.core.errors import AppError
from app.models.business import BusinessPreview, BusinessDraft, Reservation, Bill, BusinessEvent
from app.schemas.business import ReservationFields, BillFields

SCHEMAS = {'reservation':ReservationFields, 'bill':BillFields}


def validate_fields(kind, fields):
    try:
        return SCHEMAS[kind].model_validate(fields).model_dump()
    except ValidationError:
        raise AppError('VALIDATION_ERROR', '请检查日期、开放时段、账单类型和金额（最多两位小数）。', 400) from None


def preview_view(row, now):
    status = 'expired' if row.status == 'pending_confirmation' and row.expires_at <= now else row.status
    return dict(preview_id=row.id, kind=row.kind, conversation_id=row.conversation_id,
                status=status, fields=row.fields, result=row.result, simulated=True,
                expires_at=row.expires_at.isoformat() + 'Z', created_at=row.created_at.isoformat() + 'Z')


class BusinessWorkflowService:
    def __init__(self, repository):
        self.repo = repository

    async def prepare(self, user, kind, fields, conversation_id=None, *, context=None, reset=False):
        async with self.repo.transaction() as session:
            if conversation_id:
                if context:
                    await self.repo.chat._live(session, user, conversation_id, context.run_id)
                else:
                    await self.repo.chat.owned(session, user, conversation_id, lock=True)
            if context is not None and getattr(context, 'tool_call_id', None):
                from app.repositories.tools import ToolRepository
                await ToolRepository(self.repo.db, self.repo.chat).authorize_invocation(context, context.tool_call_id,
                    'preview_reservation' if kind == 'reservation' else 'preview_bill', session=session)
            draft = None
            if context:
                draft = await session.get(BusinessDraft, (conversation_id, kind))
                if draft and draft.user_id != user:
                    raise AppError('PREVIEW_NOT_FOUND', '预览不存在。', 404)
            merged = {} if reset or not draft else dict(draft.fields)
            merged.update({k:v for k,v in fields.items() if v is not None})
            # Validate partial fields too, so an invalid date is never persisted in a draft.
            schema = SCHEMAS[kind]
            for name, value in merged.items():
                from pydantic import TypeAdapter
                try:
                    # Full schema validation below covers all cross-field business rules.
                    TypeAdapter(schema.model_fields[name].rebuild_annotation()).validate_python(value, strict=True)
                    if name in ('date','due_date'):
                        from app.schemas.business import future_date
                        future_date(value)
                    if name == 'amount':
                        BillFields.cents(value)
                except (ValueError, ValidationError, KeyError):
                    raise AppError('VALIDATION_ERROR', '业务参数无效，请检查日期、类型和金额。', 400) from None
            if kind == 'reservation' and 'venue_id' in merged:
                await self.repo.venue(session, merged['venue_id'])
            missing = [name for name in schema.model_fields if name not in merged]
            if not missing:
                merged = validate_fields(kind, merged)
                if kind == 'reservation' and await self.repo.occupied(session, merged):
                    raise AppError('SLOT_UNAVAILABLE', '该模拟时段已被预约，请选择其他时段。', 409)
            if context:
                if draft:
                    draft.fields = merged
                else:
                    session.add(BusinessDraft(user_id=user, conversation_id=conversation_id, kind=kind, fields=merged))
            now = await db_now(session)
            if conversation_id:
                old = (await session.scalars(select(BusinessPreview).where(
                    BusinessPreview.user_id == user, BusinessPreview.conversation_id == conversation_id,
                    BusinessPreview.kind == kind, BusinessPreview.status == 'pending_confirmation').with_for_update())).all()
                for row in old:
                    if not reset and not missing and row.fields == merged and row.expires_at > now:
                        await self._correlate_preview(session,context,row.id)
                        return preview_view(row, now)
                    row.status = 'cancelled'
                    session.add(BusinessEvent(id=str(uuid4()),user_id=user,preview_id=row.id,kind=kind,action='cancelled'))
            if missing:
                if context: await self.repo.chat._live(session,user,conversation_id,context.run_id)
                return dict(simulated=True, status='needs_clarification', kind=kind, fields=merged, missing_fields=missing)
            row = BusinessPreview(id=str(uuid4()), user_id=user, conversation_id=conversation_id, kind=kind,
                fields=merged, status='pending_confirmation', created_at=now, expires_at=now+timedelta(minutes=10))
            session.add(row)
            await session.flush()
            session.add(BusinessEvent(id=str(uuid4()),user_id=user,preview_id=row.id,kind=kind,action='previewed'))
            await self._correlate_preview(session,context,row.id)
            return preview_view(row, now)

    async def _correlate_preview(self,session,context,preview_id):
        # Commit the preview reference atomically with the preview. A lost response
        # or failed tool projection must never cause a second prepare request.
        if context is None: return
        from app.models.tools import ToolCall
        if getattr(context, 'tool_call_id', None):
            from app.repositories.tools import ToolRepository
            await ToolRepository(self.repo.db,self.repo.chat).authorize_invocation(context,context.tool_call_id,
                'preview_reservation' if (await session.get(BusinessPreview,preview_id)).kind=='reservation' else 'preview_bill',session=session)
            call = await session.scalar(select(ToolCall).where(ToolCall.id == context.tool_call_id).with_for_update())
            if call is None or call.status != 'running':
                raise AppError('TOOL_AUDIT_UNAVAILABLE', '预览审计关联无效。', 503)
            call.result_summary = {**(call.result_summary or {}), 'preview_id': preview_id, 'preview_committed': True}
            return
        if getattr(context, 'step_no', None) is None: return
        call=await session.scalar(select(ToolCall).where(ToolCall.run_id==context.run_id,
            ToolCall.user_id==context.user_id,ToolCall.conversation_id==context.conversation_id,
            ToolCall.task_id==context.task_id,ToolCall.step_no==context.step_no,ToolCall.status=='running'))
        if call is None: raise AppError('TOOL_AUDIT_UNAVAILABLE','预览审计关联无效。',503)
        call.result_summary={'preview_id':preview_id,'preview_committed':True}

    async def get(self, user, identity):
        async with self.repo.db.session() as session:
            return preview_view(await self.repo.owned_preview(session,user,identity), await db_now(session))

    async def list_previews(self, user, conversation_id=None):
        async with self.repo.db.session() as session:
            if conversation_id:
                await self.repo.chat.owned(session,user,conversation_id)
            query = select(BusinessPreview).where(BusinessPreview.user_id == user)
            if conversation_id:
                query = query.where(BusinessPreview.conversation_id == conversation_id)
            rows = (await session.scalars(query.order_by(BusinessPreview.created_at.desc(),BusinessPreview.id).limit(100))).all()
            now = await db_now(session)
            return [preview_view(row,now) for row in rows]

    async def cancel(self, user, identity):
        async with self.repo.transaction() as session:
            row = await self.repo.owned_preview(session,user,identity,lock=True)
            if row.status == 'confirmed':
                raise AppError('PREVIEW_ALREADY_CONFIRMED','该预览已经确认，请查看结果。',409)
            if row.status == 'pending_confirmation':
                row.status = 'cancelled'
                session.add(BusinessEvent(id=str(uuid4()),user_id=user,preview_id=row.id,kind=row.kind,action='cancelled'))
            return preview_view(row,await db_now(session))

    async def confirm(self, user, kind, request):
        # No write retry. On a uniqueness race, only reconcile the committed result.
        try:
            async with self.repo.transaction() as session:
                # Match prepare's conversation → preview lock order before touching drafts.
                current = await self.repo.owned_preview(session,user,request.preview_id)
                if current.conversation_id:
                    await self.repo.chat.owned(session,user,current.conversation_id,lock=True)
                row = await self.repo.owned_preview(session,user,request.preview_id,lock=True)
                if row.kind != kind:
                    raise AppError('PREVIEW_NOT_FOUND','预览不存在。',404)
                existing = await session.scalar(select(BusinessPreview).where(
                    BusinessPreview.user_id == user, BusinessPreview.idempotency_key == request.idempotency_key))
                if existing and existing.id != row.id:
                    raise AppError('IDEMPOTENCY_CONFLICT','该确认编号已经用于其他预览。',409)
                if row.status == 'confirmed':
                    if row.idempotency_key != request.idempotency_key:
                        raise AppError('PREVIEW_ALREADY_CONFIRMED','该预览已确认，请读取已有结果。',409)
                    return row.result
                now = await db_now(session)
                if row.status != 'pending_confirmation':
                    raise AppError('PREVIEW_CANCELLED','该预览已取消，请重新预览。',409)
                if row.expires_at <= now:
                    raise AppError('PREVIEW_EXPIRED','预览已过期，请重新预览。',409)
                fields = validate_fields(kind,row.fields)
                identity = str(uuid4())
                if kind == 'reservation':
                    await self.repo.venue(session,fields['venue_id'],lock=True)
                    if await self.repo.occupied(session,fields):
                        raise AppError('SLOT_UNAVAILABLE','该模拟时段已被预约，请选择其他时段。',409)
                    session.add(Reservation(id=identity,user_id=user,preview_id=row.id,**fields))
                    result = dict(reservation_id=identity,**fields,status='confirmed',simulated=True)
                else:
                    session.add(Bill(id=identity,user_id=user,preview_id=row.id,**fields))
                    result = dict(bill_id=identity,**fields,status='created',simulated=True)
                row.status, row.result, row.idempotency_key = 'confirmed', result, request.idempotency_key
                session.add(BusinessEvent(id=str(uuid4()),user_id=user,preview_id=row.id,kind=kind,action='confirmed',result_id=identity))
                if row.conversation_id:
                    await session.execute(delete(BusinessDraft).where(BusinessDraft.conversation_id == row.conversation_id,
                        BusinessDraft.user_id == user,BusinessDraft.kind == kind))
                await session.flush()
                return result
        except IntegrityError:
            async with self.repo.db.session() as session:
                row = await session.scalar(select(BusinessPreview).where(BusinessPreview.user_id == user,
                    BusinessPreview.idempotency_key == request.idempotency_key))
                if row:
                    if row.id == request.preview_id and row.kind == kind and row.status == 'confirmed':
                        return row.result
                    raise AppError('IDEMPOTENCY_CONFLICT','该确认编号已经用于其他预览。',409) from None
            raise AppError('BUSINESS_CONFLICT','业务状态已变化，请刷新后重新预览。',409) from None
