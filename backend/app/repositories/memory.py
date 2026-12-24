"""SQL authority for private memories. External calls never run in a transaction."""
import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta,datetime,timezone
from uuid import uuid4,uuid5,NAMESPACE_URL
from sqlalchemy import select,func,and_,or_
from sqlalchemy.exc import IntegrityError
from app.adapters.database import db_now
from app.core.errors import AppError
from app.models.chat import Message,ChatRun,Conversation
from app.models.memory import MemoryUserState,MemoryCompaction,MemoryRecord,MemoryAccessAudit,MemoryOperation
from app.schemas.memory import WorkingMessage,CompactionDraft,MemoryHit,MemoryActivity,HistoryMessage
from app.services.memory_preferences import same_preference,preference_rank,normalized


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()


def source_hash(messages):
    return digest([m.model_dump() for m in messages])


def working(row):
    return WorkingMessage(id=row.id,run_id=row.run_id,seq=row.seq,role=row.role,content=row.content,
        source_time=row.created_at.isoformat()+'Z')


@dataclass(frozen=True)
class CompactionClaim:
    id: str
    user_id: str
    conversation_id: str
    token: str
    messages: tuple[WorkingMessage,...]
    phase: str
    draft: CompactionDraft | None

    @property
    def source_ids(self): return tuple(m.id for m in self.messages)


class MemoryRepository:
    def __init__(self,database,chat_repo,settings):
        self.db,self.chat,self.settings=database,chat_repo,settings
        from app.repositories.memory_profiles import MemoryProfileRepository
        self.profiles=MemoryProfileRepository(self)

    def owner_key(self,user): return digest([self.settings.app_env,user])

    async def user_state(self,session,user,lock=False):
        # An initial nonlocking read avoids conflicting gap locks for a new user.
        state=await session.get(MemoryUserState,user)
        if state is None:
            try:
                async with session.begin_nested():
                    state=MemoryUserState(user_id=user,revision=0,forget_before_by_key={})
                    session.add(state)
                    await session.flush()
            except IntegrityError:
                state=await session.scalar(select(MemoryUserState).where(MemoryUserState.user_id==user).with_for_update())
                if state is None: raise
        if lock: state=await session.scalar(select(MemoryUserState).where(MemoryUserState.user_id==user)
            .with_for_update().execution_options(populate_existing=True))
        return state

    async def revision(self,user):
        async with self.db.session() as s:
            state=await s.get(MemoryUserState,user)
            return state.revision if state else 0

    async def enqueue_if_due(self,session,user,cid,rid):
        if not self.settings.three_level_memory_enabled: return None
        c=await self.chat.owned(session,user,cid,lock=True)
        if c.memory_policy!='three_level_v1': return None
        await session.flush()
        old=await session.scalar(select(MemoryCompaction).where(MemoryCompaction.conversation_id==cid,
            MemoryCompaction.expected_cursor==c.working_archived_through_seq))
        if old: return old.id
        rows=list((await session.scalars(self.chat.completed_query(cid,c.working_archived_through_seq)
            .order_by(Message.seq).limit(15))).all())
        if len(rows)<15: return None
        messages=tuple(working(m) for m in rows[:5]);now=await db_now(session)
        task=MemoryCompaction(id=str(uuid4()),user_id=user,conversation_id=cid,created_by_run_id=rid,
            expected_cursor=c.working_archived_through_seq,target_cursor=messages[-1].seq,
            source_message_ids=[m.id for m in messages],source_hash=source_hash(messages),phase='pending',
            attempt_count=0,created_at=now,updated_at=now)
        session.add(task)
        await session.flush()
        return task.id

    async def working_messages(self,user,cid,limit,oldest=False):
        async with self.db.session() as s:
            c=await self.chat.owned(s,user,cid)
            q=self.chat.completed_query(cid,c.working_archived_through_seq).order_by(Message.seq if oldest else Message.seq.desc()).limit(limit)
            rows=list((await s.scalars(q)).all())
            if not oldest: rows.reverse()
            return [working(m) for m in rows]

    async def claim(self,user,cid,owner_token):
        async with self.db.session() as s,s.begin():
            c=await self.chat.owned(s,user,cid,lock=True)
            now=await db_now(s)
            task=await s.scalar(select(MemoryCompaction).where(MemoryCompaction.conversation_id==cid,
                MemoryCompaction.user_id==user,MemoryCompaction.expected_cursor==c.working_archived_through_seq).with_for_update())
            if (not task or task.phase in ('committed','blocked') or task.attempt_count>=3
                or (task.next_attempt_at and task.next_attempt_at>now)
                or (task.lease_expires_at and task.lease_expires_at>now)): return None
            rows=list((await s.scalars(self.chat.completed_query(cid,task.expected_cursor)
                .where(Message.id.in_(task.source_message_ids)).order_by(Message.seq))).all())
            messages=tuple(working(m) for m in rows)
            if len(messages)!=5 or source_hash(messages)!=task.source_hash:
                task.phase,task.error_code='blocked','MEMORY_SOURCE_CHANGED'
                return None
            task.claim_token=owner_token;task.lease_expires_at=now+timedelta(seconds=30)
            task.attempt_count+=1;task.updated_at=now
            return CompactionClaim(task.id,user,cid,owner_token,messages,task.phase,
                CompactionDraft.model_validate(task.draft) if task.draft else None)

    async def _locked_claim(self,s,claim):
        c=await self.chat.owned(s,claim.user_id,claim.conversation_id,lock=True)
        state=await self.user_state(s,claim.user_id,True)
        task=await s.get(MemoryCompaction,claim.id,with_for_update=True)
        now=await db_now(s)
        if (not task or task.user_id!=claim.user_id or task.claim_token!=claim.token
            or not task.lease_expires_at or task.lease_expires_at<=now
            or task.phase in ('blocked','committed') or c.working_archived_through_seq!=task.expected_cursor):
            raise AppError('MEMORY_CLAIM_EXPIRED','记忆维护领取已失效。',409)
        return c,state,task,now

    async def existing_preferences(self,user):
        async with self.db.session() as s:
            now=await db_now(s)
            rows=(await s.scalars(select(MemoryRecord).where(MemoryRecord.user_id==user,
                MemoryRecord.kind=='preference',MemoryRecord.status=='active',MemoryRecord.expires_at>now))).all()
            return {r.preference_key:r.value for r in rows}

    async def save_extracted(self,claim,draft):
        if set(draft.source_message_ids)!=set(claim.source_ids):
            raise AppError('MEMORY_EXTRACTION_SOURCE_INVALID','记忆来源校验失败。',503)
        async with self.db.session() as s,s.begin():
            c,state,task,now=await self._locked_claim(s,claim)
            if task.phase!='pending': return
            async def add(kind,text,key=None,value=None,basis=None,confidence=None,ids=None):
                identity=str(uuid5(NAMESPACE_URL,task.id+':'+(key or 'episodic')))
                if await s.get(MemoryRecord,identity): return
                candidates=(await s.scalars(select(MemoryRecord).where(MemoryRecord.user_id==claim.user_id,
                    MemoryRecord.preference_key==key).order_by(MemoryRecord.record_version.desc()).with_for_update())).all() if key else []
                version=(candidates[0].record_version+1) if candidates else 1
                source_time=max(m.source_time for m in claim.messages if not ids or m.id in ids)
                from datetime import datetime
                time=datetime.fromisoformat(source_time.rstrip('Z'))
                s.add(MemoryRecord(id=identity,user_id=claim.user_id,kind=kind,preference_key=key,value=value,
                    text=text,record_version=version,revision=0,basis=basis,confidence=confidence,status='staged',
                    compaction_id=task.id,source_conversation_id=claim.conversation_id,source_message_ids=ids or list(claim.source_ids),
                    source_hash=task.source_hash,source_time=time,content_hash=digest(text),embedding_profile=self.settings.embedding_profile,
                    model_id=self.settings.llm_model,expires_at=now+timedelta(days=self.settings.memory_episode_retention_days
                        if kind=='episodic' else self.settings.memory_preference_retention_days)))
            await add('episodic',draft.summary)
            task.draft=draft.model_copy(update={'preferences':[]}).model_dump();task.phase='extracted';task.updated_at=now

    def record_snapshot(self,row):
        return dict(id=row.id,user_id=row.user_id,owner_key=self.owner_key(row.user_id),kind=row.kind,text=row.text,
            record_version=row.record_version,content_hash=row.content_hash,embedding_profile=row.embedding_profile,
            source_conversation_id=row.source_conversation_id or '')

    async def staged_records(self,claim):
        async with self.db.session() as s:
            await self.chat.owned(s,claim.user_id,claim.conversation_id)
            rows=(await s.scalars(select(MemoryRecord).where(MemoryRecord.compaction_id==claim.id,
                MemoryRecord.user_id==claim.user_id,MemoryRecord.status=='staged'))).all()
            return [self.record_snapshot(r) for r in rows]

    async def mark_indexed(self,claim):
        async with self.db.session() as s,s.begin():
            _,_,task,now=await self._locked_claim(s,claim)
            if task.phase=='extracted': task.phase='indexed';task.updated_at=now

    async def commit_archive(self,claim):
        async with self.db.session() as s,s.begin():
            c,state,task,now=await self._locked_claim(s,claim)
            if task.phase!='indexed': return False
            rows=(await s.scalars(self.chat.completed_query(claim.conversation_id,task.expected_cursor)
                .where(Message.id.in_(task.source_message_ids)).order_by(Message.seq))).all()
            if source_hash(tuple(working(m) for m in rows))!=task.source_hash: return False
            records=(await s.scalars(select(MemoryRecord).where(MemoryRecord.compaction_id==task.id,
                MemoryRecord.user_id==claim.user_id,MemoryRecord.status=='staged'))).all()
            if not any(r.kind=='episodic' for r in records): return False
            state.revision+=1
            for record in records:
                if record.kind=='preference':
                    old=await s.scalar(select(MemoryRecord).where(MemoryRecord.user_id==claim.user_id,
                        MemoryRecord.preference_key==record.preference_key,MemoryRecord.status=='active',MemoryRecord.expires_at>now).with_for_update())
                    forgotten=(state.forget_before_by_key or {}).get(record.preference_key)
                    loses=forgotten and record.source_time.isoformat()+'Z'<=forgotten
                    if old:
                        loses=loses or same_preference(old.value,record.value) or preference_rank(old.basis)>preference_rank(record.basis) or (
                            old.basis==record.basis and old.source_time>=record.source_time)
                    if loses:
                        record.status='superseded'
                        self.queue_cleanup(s,record)
                        continue
                    if old:
                        old.status='superseded';record.supersedes_record_id=old.id
                        self.queue_cleanup(s,old)
                record.status='active';record.revision=state.revision;record.updated_at=now
            c.working_archived_through_seq=task.target_cursor;c.context_version+=1
            task.phase='committed';task.claim_token=None;task.lease_expires_at=None;task.error_code=None;task.updated_at=now
            await self.profiles.enqueue(s,claim.user_id)
            await self.enqueue_if_due(s,claim.user_id,claim.conversation_id,task.created_by_run_id)
            return True

    def queue_cleanup(self,s,record):
        s.add(MemoryOperation(id=str(uuid4()),user_id=record.user_id,operation_kind='delete',idempotency_key=str(uuid4()),
            payload_hash=digest(['cleanup',record.id]),target_record_id=record.id,phase='pending',attempt_count=0))

    async def record_failure(self,claim,code):
        async with self.db.session() as s,s.begin():
            await self.chat.owned(s,claim.user_id,claim.conversation_id,lock=True)
            task=await s.get(MemoryCompaction,claim.id,with_for_update=True)
            if task and task.user_id==claim.user_id and task.claim_token==claim.token and task.phase!='committed':
                task.claim_token=None;task.lease_expires_at=None;task.error_code=code
                task.next_attempt_at=await db_now(s)+timedelta(seconds=10 if task.attempt_count==1 else 60)
                if task.attempt_count>=3: task.phase='blocked'

    async def reset_retry(self,user,cid):
        async with self.db.session() as s,s.begin():
            await self.chat.owned(s,user,cid,lock=True)
            rows=(await s.scalars(select(MemoryCompaction).where(MemoryCompaction.user_id==user,
                MemoryCompaction.conversation_id==cid,MemoryCompaction.phase!='committed'))).all()
            for task in rows:
                task.next_attempt_at=None;task.claim_token=None;task.lease_expires_at=None;task.attempt_count=0
                if task.phase=='blocked': task.phase='extracted' if task.draft else 'pending'

    async def resolve_hits(self,user,candidates,max_revision,now=None):
        async with self.db.session() as s:
            now=now or await db_now(s)
            rows=(await s.scalars(select(MemoryRecord).where(MemoryRecord.id.in_([x['id'] for x in candidates]),
                MemoryRecord.user_id==user,MemoryRecord.status=='active',MemoryRecord.deleted_at.is_(None),
                MemoryRecord.expires_at>now,MemoryRecord.revision<=max_revision))).all()
            by_id={r.id:r for r in rows};result=[]
            for candidate in candidates:
                r=by_id.get(candidate['id'])
                if (not r or r.content_hash!=candidate['content_hash'] or r.record_version!=candidate['record_version']
                    or r.embedding_profile!=self.settings.embedding_profile): continue
                result.append(MemoryHit(memory_id=r.id,kind=r.kind,text=r.text,record_version=r.record_version,
                    source_conversation_id=r.source_conversation_id,source_message_ids=r.source_message_ids,
                    source_time=r.source_time.isoformat()+'Z',basis=r.basis))
            return result

    async def hit_candidates(self,user,ids):
        async with self.db.session() as s:
            rows=(await s.scalars(select(MemoryRecord).where(MemoryRecord.user_id==user,MemoryRecord.id.in_(ids)))).all()
            return [dict(id=r.id,content_hash=r.content_hash,record_version=r.record_version) for r in rows]

    async def history_page(self,user,cid,run_id,args,snapshot,anchor=None):
        def utc(value): return datetime.fromisoformat(value.replace('Z','+00:00')).astimezone(timezone.utc).replace(tzinfo=None)
        async with self.db.session() as s:
            await self.chat.owned(s,user,cid)
            cutoff=utc(snapshot)
            query=select(Message).join(ChatRun,and_(Message.run_id==ChatRun.id,
                Message.conversation_id==ChatRun.conversation_id)).join(Conversation,Message.conversation_id==Conversation.id).where(
                Conversation.user_id==user,ChatRun.user_id==user,ChatRun.status=='completed',Message.status=='completed',
                Message.role.in_(['user','assistant']),ChatRun.id!=run_id,Message.created_at<=cutoff,ChatRun.finished_at<=cutoff)
            if args.scope=='current_conversation': query=query.where(Message.conversation_id==cid)
            if args.role!='all': query=query.where(Message.role==args.role)
            if args.start_time: query=query.where(Message.created_at>=utc(args.start_time))
            if args.end_time: query=query.where(Message.created_at<utc(args.end_time))
            if args.keywords:
                predicates=[func.lower(Message.content).contains(k.lower(),autoescape=True) for k in args.keywords]
                query=query.where(and_(*predicates) if args.keyword_match=='all' else or_(*predicates))
            total=await s.scalar(select(func.count()).select_from(query.subquery()))
            columns=[Message.created_at,Message.conversation_id,Message.seq,Message.id]
            if anchor:
                values=[utc(anchor[0]),anchor[1],anchor[2],anchor[3]]
                query=query.where(or_(*[and_(*[columns[j]==values[j] for j in range(i)],
                    columns[i]>values[i] if args.order=='asc' else columns[i]<values[i]) for i in range(4)]))
            query=query.order_by(*[column.asc() if args.order=='asc' else column.desc() for column in columns])
            rows=(await s.scalars(query.limit(args.limit+1))).all()
            messages=[HistoryMessage(**working(row).model_dump(),conversation_id=row.conversation_id) for row in rows]
            return messages,total

    async def conversation_start_hit(self,user,cid,max_revision):
        # The first committed batch is the anchor. Never substitute the oldest
        # remaining live episode when the actual first episode is unavailable.
        async with self.db.session() as s:
            await self.chat.owned(s,user,cid)
            now=await db_now(s)
            record=await s.scalar(select(MemoryRecord).join(MemoryCompaction,
                MemoryRecord.compaction_id==MemoryCompaction.id).where(
                MemoryCompaction.user_id==user,MemoryCompaction.conversation_id==cid,
                MemoryCompaction.expected_cursor==0,MemoryCompaction.phase=='committed',
                MemoryRecord.user_id==user,MemoryRecord.source_conversation_id==cid,
                MemoryRecord.kind=='episodic',MemoryRecord.status=='active',
                MemoryRecord.deleted_at.is_(None),MemoryRecord.expires_at>now,
                MemoryRecord.revision<=max_revision,MemoryRecord.embedding_profile==self.settings.embedding_profile))
            candidate=(dict(id=record.id,content_hash=record.content_hash,record_version=record.record_version)
                if record else None)
        if not candidate or not await self.source_messages(user,candidate['id'],candidate['record_version'],max_revision): return []
        return await self.resolve_hits(user,[candidate],max_revision)

    async def source_messages(self,user,memory_id,version,max_revision):
        async with self.db.session() as s:
            now=await db_now(s)
            record=await s.scalar(select(MemoryRecord).where(MemoryRecord.id==memory_id,
                MemoryRecord.user_id==user,MemoryRecord.kind=='episodic',MemoryRecord.status=='active',
                MemoryRecord.deleted_at.is_(None),MemoryRecord.expires_at>now,
                MemoryRecord.record_version==version,MemoryRecord.revision<=max_revision,
                MemoryRecord.embedding_profile==self.settings.embedding_profile))
            if not record or digest(record.text)!=record.content_hash or not record.source_conversation_id: return []
            try: conversation=await self.chat.owned(s,user,record.source_conversation_id)
            except AppError as error:
                if error.status==404: return []
                raise
            task=await s.get(MemoryCompaction,record.compaction_id) if record.compaction_id else None
            if (not task or task.user_id!=user or task.conversation_id!=conversation.id or task.phase!='committed'
                or task.source_message_ids!=record.source_message_ids or len(record.source_message_ids)!=5
                or task.source_hash!=record.source_hash or conversation.working_archived_through_seq<task.target_cursor): return []
            rows=(await s.scalars(self.chat.completed_query(conversation.id,task.expected_cursor)
                .where(Message.id.in_(record.source_message_ids),Message.seq<=task.target_cursor,ChatRun.user_id==user)
                .order_by(Message.seq))).all()
            messages=[working(row) for row in rows]
            if len(messages)!=5 or [m.id for m in messages]!=record.source_message_ids or source_hash(messages)!=record.source_hash: return []
            return messages

    async def audit(self,context,consumer,operation,status,count=0,code=None,elapsed=0,query=None):
        async with self.db.session() as s,s.begin():
            await self.chat.owned(s,context.user_id,context.conversation_id)
            run=await s.get(ChatRun,context.run_id)
            if not run or run.user_id!=context.user_id or run.conversation_id!=context.conversation_id:
                raise AppError('RUN_NOT_FOUND','运行不存在。',404)
            row=MemoryAccessAudit(id=str(uuid4()),user_id=context.user_id,run_id=context.run_id,
                conversation_id=context.conversation_id,consumer_id=consumer,action_kind=operation,status=status,
                result_count=count,error_code=code,elapsed_ms=elapsed,query_digest=digest(query) if query else None)
            s.add(row)
            return self.activity(row)

    def activity(self,row):
        return MemoryActivity(activity_id=row.id,operation=row.action_kind,consumer_id=row.consumer_id,
            status=row.status,result_count=row.result_count or 0,elapsed_ms=row.elapsed_ms or 0,error_code=row.error_code).model_dump()

    async def activities(self,user,run_ids,session=None):
        if session is None:
            async with self.db.session() as s: return await self.activities(user,run_ids,s)
        rows=(await session.scalars(select(MemoryAccessAudit).where(MemoryAccessAudit.user_id==user,
            MemoryAccessAudit.run_id.in_(run_ids)).order_by(MemoryAccessAudit.created_at))).all()
        result={}
        for row in rows: result.setdefault(row.run_id,[]).append(self.activity(row))
        return result

    def management_view(self,r):
        return dict(id=r.id,kind=r.kind,preference_key=r.preference_key,value=r.value,text=r.text,
            record_version=r.record_version,basis=r.basis,confidence=r.confidence,
            source_conversation_id=r.source_conversation_id,source_message_ids=r.source_message_ids,
            source_time=r.source_time.isoformat()+'Z',expires_at=r.expires_at.isoformat()+'Z')

    async def list_records(self,user,kind,page,size,conversation_id=None):
        async with self.db.session() as s:
            if conversation_id:
                await self.chat.owned(s,user,conversation_id)
            now=await db_now(s)
            condition=[MemoryRecord.user_id==user,MemoryRecord.status=='active',MemoryRecord.deleted_at.is_(None),MemoryRecord.expires_at>now]
            if kind: condition.append(MemoryRecord.kind==kind)
            if conversation_id:
                condition.append(or_(MemoryRecord.kind=='preference',MemoryRecord.source_conversation_id==conversation_id))
            total=await s.scalar(select(func.count()).select_from(MemoryRecord).where(*condition))
            rows=(await s.scalars(select(MemoryRecord).where(*condition).order_by(MemoryRecord.source_time.desc(),MemoryRecord.id)
                .offset((page-1)*size).limit(size))).all()
            return dict(items=[self.management_view(r) for r in rows],total=total,page=page,page_size=size)

    async def detail(self,user,identity):
        async with self.db.session() as s:
            r=await s.get(MemoryRecord,identity);now=await db_now(s)
            if not r or r.user_id!=user or r.status!='active' or r.deleted_at or r.expires_at<=now:
                raise AppError('MEMORY_NOT_FOUND','记忆不存在。',404)
            return self.management_view(r)

    async def operation(self,s,user,key,payload):
        op=await s.scalar(select(MemoryOperation).where(MemoryOperation.user_id==user,MemoryOperation.idempotency_key==key).with_for_update())
        if op and op.payload_hash!=digest(payload): raise AppError('IDEMPOTENCY_CONFLICT','幂等键已用于其他请求。',409)
        return op

    async def prepare_edit(self,user,preference_key,value,expected,key):
        async with self.db.session() as s,s.begin():
            state=await self.user_state(s,user,True);now=await db_now(s)
            payload=['edit',preference_key,value,expected]
            op=await self.operation(s,user,key,payload)
            if op:
                if op.phase=='committed': return None,op.result
                if op.phase=='blocked': raise AppError('MEMORY_VERSION_CONFLICT','画像版本已变化。',409)
                row=await s.get(MemoryRecord,op.target_record_id)
                return self.record_snapshot(row),None
            old=await s.scalar(select(MemoryRecord).where(MemoryRecord.user_id==user,MemoryRecord.kind=='preference',
                MemoryRecord.preference_key==preference_key,MemoryRecord.status=='active',MemoryRecord.expires_at>now).with_for_update())
            if (old.record_version if old else 0)!=expected: raise AppError('MEMORY_VERSION_CONFLICT','画像版本已变化，请刷新后重试。',409)
            op=MemoryOperation(id=str(uuid4()),user_id=user,operation_kind='edit',idempotency_key=key,payload_hash=digest(payload),
                target_record_id=old.id if old else str(uuid4()),phase='pending',attempt_count=0)
            s.add(op)
            if old and same_preference(old.value,value):
                op.phase='committed';op.result=self.management_view(old)
                return None,op.result
            versions=(await s.scalars(select(MemoryRecord.record_version).where(MemoryRecord.user_id==user,
                MemoryRecord.preference_key==preference_key).order_by(MemoryRecord.record_version.desc()).with_for_update())).all()
            version=1+(versions[0] if versions else 0)
            row=MemoryRecord(id=str(uuid5(NAMESPACE_URL,user+':'+key)),user_id=user,kind='preference',preference_key=preference_key,
                value=value,text=preference_key+': '+value,record_version=version,revision=0,basis='manual',confidence=1.,status='staged',
                source_conversation_id=old.source_conversation_id if old else None,
                source_message_ids=list(old.source_message_ids) if old else [],source_hash=digest(payload),source_time=now,content_hash=digest(preference_key+': '+value),
                embedding_profile=self.settings.embedding_profile,model_id='',supersedes_record_id=old.id if old else None,
                expires_at=now+timedelta(days=self.settings.memory_preference_retention_days))
            s.add(row);op.target_record_id=row.id
            await s.flush()
            return self.record_snapshot(row),None

    async def commit_edit(self,user,key):
        async with self.db.session() as s,s.begin():
            state=await self.user_state(s,user,True);now=await db_now(s)
            op=await s.scalar(select(MemoryOperation).where(MemoryOperation.user_id==user,MemoryOperation.idempotency_key==key).with_for_update())
            if op.phase=='committed': return op.result
            row=await s.get(MemoryRecord,op.target_record_id)
            old=await s.scalar(select(MemoryRecord).where(MemoryRecord.user_id==user,MemoryRecord.preference_key==row.preference_key,
                MemoryRecord.status=='active',MemoryRecord.expires_at>now).with_for_update())
            forgotten=(state.forget_before_by_key or {}).get(row.preference_key)
            if (old.id if old else None)!=row.supersedes_record_id or (forgotten and row.source_time.isoformat()+'Z'<=forgotten):
                # Commit the blocked marker before reporting the conflict to the caller.
                op.phase='blocked';row.status='superseded';self.queue_cleanup(s,row)
                return None
            if old: old.status='superseded';self.queue_cleanup(s,old)
            state.revision+=1;row.revision=state.revision;row.status='active';row.updated_at=now
            op.phase='committed';op.result=self.management_view(row)
            return op.result

    async def forget(self,user,identity,expected,key):
        async with self.db.session() as s,s.begin():
            state=await self.user_state(s,user,True);now=await db_now(s)
            payload=['forget',identity,expected];op=await self.operation(s,user,key,payload)
            if op and op.phase=='committed': return op.result
            row=await s.get(MemoryRecord,identity,with_for_update=True)
            if not row or row.user_id!=user or row.status!='active' or row.deleted_at or row.expires_at<=now:
                raise AppError('MEMORY_NOT_FOUND','记忆不存在。',404)
            if row.record_version!=expected: raise AppError('MEMORY_VERSION_CONFLICT','记忆版本已变化。',409)
            row.status='deleted';row.deleted_at=now;row.updated_at=now;state.revision+=1
            if row.preference_key:
                state.forget_before_by_key={**(state.forget_before_by_key or {}),row.preference_key:now.isoformat()+'Z'}
            self.queue_cleanup(s,row)
            result=dict(id=identity,status='deleted',record_version=row.record_version)
            s.add(MemoryOperation(id=str(uuid4()),user_id=user,operation_kind='forget',idempotency_key=key,
                payload_hash=digest(payload),target_record_id=identity,phase='committed',result=result,attempt_count=0))
            return result

    async def due_compactions(self,limit,user=None,cid=None):
        async with self.db.session() as s:
            now=await db_now(s)
            q=select(MemoryCompaction).where(MemoryCompaction.phase.in_(('pending','extracted','indexed')),
                (MemoryCompaction.next_attempt_at.is_(None))|(MemoryCompaction.next_attempt_at<=now),
                (MemoryCompaction.lease_expires_at.is_(None))|(MemoryCompaction.lease_expires_at<=now))
            if user: q=q.where(MemoryCompaction.user_id==user)
            if cid: q=q.where(MemoryCompaction.conversation_id==cid)
            tasks=(await s.scalars(q.order_by(MemoryCompaction.created_at).limit(limit))).all()
            result=[]
            for t in tasks:
                run=await s.get(ChatRun,t.created_by_run_id)
                if run: result.append(dict(user_id=t.user_id,conversation_id=t.conversation_id,run_id=run.id,
                    user_message_id=run.user_message_id,assistant_message_id=run.assistant_message_id))
            return result

    async def repair_records(self,limit,after=None,user=None):
        async with self.db.session() as s:
            now=await db_now(s)
            q=select(MemoryRecord).where(MemoryRecord.status=='active',MemoryRecord.deleted_at.is_(None),
                MemoryRecord.expires_at>now,MemoryRecord.embedding_profile==self.settings.embedding_profile)
            if after: q=q.where(MemoryRecord.id>after)
            if user: q=q.where(MemoryRecord.user_id==user)
            rows=(await s.scalars(q.order_by(MemoryRecord.id).limit(limit))).all()
            return [self.record_snapshot(r) for r in rows]

    async def expired_ids(self,limit,user=None):
        async with self.db.session() as s:
            now=await db_now(s)
            q=select(MemoryRecord.id).where(MemoryRecord.status=='active',MemoryRecord.expires_at<=now)
            if user: q=q.where(MemoryRecord.user_id==user)
            return list((await s.scalars(q.order_by(MemoryRecord.expires_at).limit(limit))).all())

    async def expire_records(self,limit,user=None):
        ids=await self.expired_ids(limit,user)
        count=0
        for identity in ids:
            async with self.db.session() as s,s.begin():
                row=await s.get(MemoryRecord,identity)
                state=await self.user_state(s,row.user_id,True)
                if row.status!='active' or row.expires_at>await db_now(s): continue
                row.status='expired';row.deleted_at=await db_now(s);state.revision+=1
                if row.preference_key: state.forget_before_by_key={**state.forget_before_by_key,row.preference_key:row.deleted_at.isoformat()+'Z'}
                self.queue_cleanup(s,row);count+=1
        return count

    async def cleanup_operations(self,limit):
        async with self.db.session() as s:
            rows=(await s.scalars(select(MemoryOperation).where(MemoryOperation.operation_kind=='delete',
                MemoryOperation.phase=='pending').order_by(MemoryOperation.id).limit(limit))).all()
            return [dict(operation_id=r.id,user_id=r.user_id,record_id=r.target_record_id) for r in rows]

    async def complete_cleanup(self,identity):
        async with self.db.session() as s,s.begin():
            op=await s.get(MemoryOperation,identity,with_for_update=True)
            if not op or op.operation_kind!='delete': return
            row=await s.get(MemoryRecord,op.target_record_id)
            if row and row.status!='active':
                row.text='';row.value=None;row.source_message_ids=[]
                if row.compaction_id:
                    task=await s.get(MemoryCompaction,row.compaction_id)
                    if task and task.phase=='committed': task.draft=None
                if row.profile_job_id:
                    from app.models.memory import MemoryProfileJob
                    task=await s.get(MemoryProfileJob,row.profile_job_id)
                    if task and task.phase=='committed': task.draft=None
            op.phase='committed'
