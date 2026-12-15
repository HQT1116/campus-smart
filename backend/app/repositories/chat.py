"""Short SQL transactions. Conversation row locks serialize all run mutations."""
import hashlib
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select, func
from app.adapters.database import db_now
from app.core.errors import AppError
from app.models.chat import Conversation, Message, ChatRun

LIVE = ("pending", "running")


def timestamp(value):
    return value.isoformat(timespec="microseconds") + "Z" if value else None


def message_view(m):
    return {"id": m.id, "run_id": m.run_id, "role": m.role, "content": m.content,
            "status": m.status, "seq": m.seq, "metadata": m.message_metadata,
            "created_at": timestamp(m.created_at), "updated_at": timestamp(m.updated_at)}


def conversation_view(c):
    return {"conversation_id": c.id, "title": c.title, "active_run_id": c.active_run_id,
            "created_at": timestamp(c.created_at), "updated_at": timestamp(c.updated_at)}


class ChatRepository:
    def __init__(self, database, settings):
        self.db, self.settings = database, settings

    async def owned(self, session, user, cid, lock=False):
        query = select(Conversation).where(Conversation.id == cid, Conversation.user_id == user)
        if lock:
            query = query.with_for_update()
        c = (await session.execute(query)).scalar_one_or_none()
        if c is None:
            raise AppError("CONVERSATION_NOT_FOUND", "会话不存在。", 404)
        return c

    async def create(self, user, title):
        async with self.db.session() as s, s.begin():
            c = Conversation(id=str(uuid4()), user_id=user, title=title)
            s.add(c)
            await s.flush()
            return conversation_view(c)

    async def conversations(self, user, page, size):
        async with self.db.session() as s:
            total = await s.scalar(select(func.count()).select_from(Conversation).where(Conversation.user_id == user))
            rows = (await s.scalars(select(Conversation).where(Conversation.user_id == user)
                    .order_by(Conversation.updated_at.desc(), Conversation.id.desc()).offset((page-1)*size).limit(size))).all()
            return {"items": [conversation_view(c) for c in rows], "total": total, "page": page, "page_size": size}

    async def history(self, user, cid, limit, before=None):
        async with self.db.session() as s:
            await self.owned(s, user, cid)
            q = select(Message).where(Message.conversation_id == cid)
            if before:
                q = q.where(Message.seq < before)
            rows = list((await s.scalars(q.order_by(Message.seq.desc()).limit(limit+1))).all())
            more = len(rows) > limit
            rows = list(reversed(rows[:limit]))
            from app.repositories.tools import ToolRepository
            tool_rows = await ToolRepository(self.db, self).list_for_runs(user, cid, list({m.run_id for m in rows}), session=s)
            items = [dict(message_view(m), tool_calls=tool_rows.get(m.run_id, []) if m.role == 'assistant' else []) for m in rows]
            return {"items": items, "has_more": more,
                    "next_before_seq": rows[0].seq if more and rows else None}

    async def snapshot(self, user, rid):
        async with self.db.session() as s:
            r = await s.get(ChatRun, rid)
            if r is None or r.user_id != user:
                raise AppError("RUN_NOT_FOUND", "运行不存在。", 404)
            await self.owned(s, user, r.conversation_id)
            u, a = await s.get(Message, r.user_message_id), await s.get(Message, r.assistant_message_id)
            from app.repositories.tools import ToolRepository
            tool_rows = await ToolRepository(self.db, self).list_for_runs(user, r.conversation_id, [rid], session=s)
            return {"run_id": r.id, "conversation_id": r.conversation_id, "status": r.status,
                    "user_message_id": r.user_message_id, "assistant_message_id": r.assistant_message_id,
                    "user_message": dict(message_view(u), tool_calls=[]),
                    "assistant_message": dict(message_view(a), tool_calls=tool_rows.get(rid, [])),
                    "error_code": r.error_code, "error_message": r.error_message,
                    "usage": r.usage, "model": r.model, "updated_at": timestamp(r.updated_at)}

    async def _expire(self, s, c, now):
        if not c.active_run_id:
            return
        r = await s.get(ChatRun, c.active_run_id)
        if r and r.status in LIVE and r.lease_expires_at <= now:
            r.status, r.error_code, r.error_message = "interrupted", "RUN_EXPIRED", "生成已中断，请重新发送。"
            r.finished_at = r.updated_at = now
            a = await s.get(Message, r.assistant_message_id)
            a.status, a.updated_at = "interrupted", now
            c.active_run_id = None
        elif not r or r.status not in LIVE:
            c.active_run_id = None

    async def accept(self, user, cid, key, text, answer_mode="chat"):
        digest = hashlib.sha256((cid + "\0" + answer_mode + "\0" + text).encode()).hexdigest()
        async with self.db.session() as s, s.begin():
            c = await self.owned(s, user, cid, lock=True)
            existing = await s.scalar(select(ChatRun).where(ChatRun.conversation_id == cid, ChatRun.client_request_id == key))
            if existing:
                expected = digest if existing.payload_hash_version == 2 else hashlib.sha256((cid + "\0" + text).encode()).hexdigest()
                if existing.payload_hash != expected or (existing.payload_hash_version == 1 and answer_mode != "chat"):
                    raise AppError("IDEMPOTENCY_CONFLICT", "该请求编号已经用于其他内容。", 409)
                code = "CHAT_REQUEST_RUNNING" if existing.status in LIVE else "CHAT_REQUEST_FINISHED"
                raise AppError(code, "请读取已有运行的状态。", 409,
                    {"run_id": existing.id, "status": existing.status, "snapshot_url": f"/api/v1/chat/runs/{existing.id}"})
            now = await db_now(s)
            await self._expire(s, c, now)
            if c.active_run_id:
                raise AppError("CONVERSATION_BUSY", "当前会话正在生成回答。", 409, {"run_id": c.active_run_id})
            rid, uid, aid = str(uuid4()), str(uuid4()), str(uuid4())
            r = ChatRun(id=rid, conversation_id=cid, user_id=user, client_request_id=key, payload_hash=digest,
                        payload_hash_version=2,
                        lease_expires_at=now+timedelta(seconds=self.settings.run_lease_seconds), status="pending",
                        created_at=now, updated_at=now)
            s.add(r)
            await s.flush()
            s.add_all([Message(id=uid, conversation_id=cid, run_id=rid, seq=c.next_message_seq, role="user", content=text, status="completed", created_at=now, updated_at=now),
                       Message(id=aid, conversation_id=cid, run_id=rid, seq=c.next_message_seq+1, role="assistant", content="", status="pending", created_at=now, updated_at=now)])
            await s.flush()
            r.user_message_id, r.assistant_message_id = uid, aid
            c.next_message_seq += 2
            c.active_run_id = rid
            c.updated_at = c.last_message_at = now
            if c.title == "新对话":
                c.title = text[:40]
            return {"run_id": rid, "conversation_id": cid, "user_message_id": uid, "assistant_message_id": aid, "answer_mode":answer_mode}

    async def _live(self, s, user, cid, rid):
        c = await self.owned(s, user, cid, lock=True)
        r = await s.get(ChatRun, rid)
        now = await db_now(s)
        if not r or c.active_run_id != rid or r.status not in LIVE or r.lease_expires_at <= now:
            raise AppError("RUN_EXPIRED", "运行已终止，请刷新查看状态。", 409)
        return c, r, now

    async def start(self, user, cid, rid):
        async with self.db.session() as s, s.begin():
            _, r, now = await self._live(s, user, cid, rid)
            r.status, r.started_at, r.updated_at = "running", now, now

    async def checkpoint(self, user, cid, rid, text):
        async with self.db.session() as s, s.begin():
            _, r, now = await self._live(s, user, cid, rid)
            a = await s.get(Message, r.assistant_message_id)
            a.content, a.status, a.updated_at = text, "streaming", now
            r.updated_at = now

    async def save_metadata(self, user, cid, rid, metadata):
        async with self.db.session() as s, s.begin():
            _, r, now = await self._live(s, user, cid, rid)
            a = await s.get(Message, r.assistant_message_id)
            a.message_metadata, a.updated_at = metadata, now

    async def finish(self, user, cid, rid, text, status, usage=None, code=None, message=None, model=None, metadata=None):
        async with self.db.session() as s, s.begin():
            c, r, now = await self._live(s, user, cid, rid)
            a = await s.get(Message, r.assistant_message_id)
            a.content, a.status, a.updated_at = text, status, now
            if metadata is not None:
                a.message_metadata = metadata
            r.status, r.usage, r.model = status, usage, model
            r.error_code, r.error_message = code, message
            r.finished_at = r.updated_at = now
            c.active_run_id, c.updated_at = None, now
            if status == "completed":
                c.context_version += 1

    async def state(self, user, cid):
        async with self.db.session() as s:
            c = await self.owned(s, user, cid)
            return {"context_version": c.context_version, "summary_text": c.summary_text or "",
                    "summary_through_seq": c.summary_through_seq}

    def completed_query(self, cid, after):
        return select(Message).join(ChatRun, (Message.run_id == ChatRun.id) & (Message.conversation_id == ChatRun.conversation_id)).where(
            Message.conversation_id == cid, ChatRun.status == "completed", Message.status == "completed", Message.seq > after)

    async def completed(self, user, cid, after=0, limit=16, oldest=False):
        async with self.db.session() as s:
            await self.owned(s, user, cid)
            q = self.completed_query(cid, after).order_by(Message.seq.asc() if oldest else Message.seq.desc()).limit(limit)
            rows = list((await s.scalars(q)).all())
            if not oldest:
                rows.reverse()
            return [{"role": m.role, "content": m.content, "seq": m.seq, "run_id": m.run_id} for m in rows]

    async def completed_count(self, user, cid, after):
        async with self.db.session() as s:
            await self.owned(s, user, cid)
            return await s.scalar(select(func.count()).select_from(self.completed_query(cid, after).subquery()))

    async def save_summary(self, user, cid, version, text, through, run_id):
        async with self.db.session() as s, s.begin():
            c = await self.owned(s, user, cid, lock=True)
            r = await s.get(ChatRun, run_id)
            if (c.context_version != version or c.summary_through_seq >= through
                or c.active_run_id != run_id or not r or r.status not in LIVE
                or r.lease_expires_at <= await db_now(s)):
                return False
            c.summary_text, c.summary_through_seq = text, through
            c.summary_updated_at = await db_now(s)
            c.context_version += 1
            return True

    async def recover(self):
        if not self.db.engine:
            return
        async with self.db.session() as s:
            now = await db_now(s)
            rows = (await s.execute(select(ChatRun.user_id, ChatRun.conversation_id).where(
                ChatRun.status.in_(LIVE), ChatRun.lease_expires_at <= now).limit(100))).all()
        for user, cid in rows:
            async with self.db.session() as s, s.begin():
                c = await self.owned(s, user, cid, lock=True)
                await self._expire(s, c, await db_now(s))
