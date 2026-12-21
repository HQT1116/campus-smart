"""SQL profile jobs. All grouping and preference writes hold the user lock."""
from dataclasses import dataclass
from datetime import datetime,timedelta
from uuid import uuid4,uuid5,NAMESPACE_URL
from sqlalchemy import select,func
from app.adapters.database import db_now
from app.core.errors import AppError
from app.models.chat import Message,ChatRun,Conversation
from app.models.memory import MemoryCompaction,MemoryProfileJob,MemoryRecord
from app.schemas.memory import ProfileDraft
from app.services.memory_preferences import accept_candidate,same_preference,preference_rank,normalized,VALUES
from app.repositories.memory import working,source_hash,digest


@dataclass(frozen=True)
class ProfileClaim:
    id: str
    user_id: str
    token: str
    messages: tuple
    conversation_by_message: dict
    phase: str
    draft: ProfileDraft | None

    @property
    def source_ids(self): return tuple(m.id for m in self.messages)


class MemoryProfileRepository:
    def __init__(self,repo): self.repo,self.db,self.settings=repo,repo.db,repo.settings

    async def enqueue(self,s,user):
        # Caller holds memory_user_states(user). No conversation locks here.
        await s.flush()
        batches=list((await s.scalars(select(MemoryCompaction).where(
            MemoryCompaction.user_id==user,MemoryCompaction.phase=='committed',
            MemoryCompaction.profile_job_id.is_(None)).order_by(MemoryCompaction.updated_at,MemoryCompaction.id)
            .limit(5).with_for_update())).all())
        if len(batches)!=5: return None
        now=await db_now(s)
        task=MemoryProfileJob(id=str(uuid4()),user_id=user,compaction_ids=[b.id for b in batches],
            source_hash=digest([b.source_hash for b in batches]),phase='pending',attempt_count=0,created_at=now,updated_at=now)
        s.add(task);await s.flush()
        for batch in batches: batch.profile_job_id=task.id
        return task.id

    async def sources(self,s,task):
        messages=[];origins={};hashes=[]
        if len(task.compaction_ids)!=5 or len(set(task.compaction_ids))!=5: return (),{}
        for identity in task.compaction_ids:
            batch=await s.get(MemoryCompaction,identity,with_for_update=True)
            if not batch or batch.user_id!=task.user_id or batch.phase!='committed' or batch.profile_job_id!=task.id: return (),{}
            rows=list((await s.scalars(select(Message).join(ChatRun,Message.run_id==ChatRun.id)
                .join(Conversation,Message.conversation_id==Conversation.id).where(
                    Message.id.in_(batch.source_message_ids),Message.conversation_id==batch.conversation_id,
                    ChatRun.conversation_id==batch.conversation_id,ChatRun.user_id==task.user_id,
                    Conversation.user_id==task.user_id,ChatRun.status=='completed',Message.status=='completed',
                    Message.role.in_(('user','assistant'))).order_by(Message.seq))).all())
            group=tuple(working(m) for m in rows)
            if len(group)!=5 or [m.id for m in group]!=batch.source_message_ids or source_hash(group)!=batch.source_hash: return (),{}
            messages.extend(group);hashes.append(batch.source_hash)
            origins.update({m.id:batch.conversation_id for m in group})
        if len(origins)!=25 or digest(hashes)!=task.source_hash: return (),{}
        return tuple(messages),origins

    async def claim(self,user,token):
        async with self.db.session() as s,s.begin():
            await self.repo.user_state(s,user,True)
            await self.enqueue(s,user)
            now=await db_now(s)
            task=await s.scalar(select(MemoryProfileJob).where(MemoryProfileJob.user_id==user,
                MemoryProfileJob.phase.in_(('pending','extracted','indexed')),MemoryProfileJob.attempt_count<3,
                (MemoryProfileJob.next_attempt_at.is_(None))|(MemoryProfileJob.next_attempt_at<=now),
                (MemoryProfileJob.lease_expires_at.is_(None))|(MemoryProfileJob.lease_expires_at<=now))
                .order_by(MemoryProfileJob.created_at,MemoryProfileJob.id).limit(1).with_for_update())
            if task is None: return None
            messages,origins=await self.sources(s,task)
            if len(messages)!=25:
                task.phase,task.error_code='blocked','MEMORY_PROFILE_SOURCE_CHANGED'
                return None
            task.claim_token=token;task.lease_expires_at=now+timedelta(seconds=self.settings.memory_compaction_timeout_seconds+5)
            task.attempt_count+=1;task.updated_at=now
            return ProfileClaim(task.id,user,token,messages,origins,task.phase,
                ProfileDraft.model_validate(task.draft) if task.draft is not None else None)

    async def locked(self,s,claim):
        state=await self.repo.user_state(s,claim.user_id,True)
        task=await s.get(MemoryProfileJob,claim.id,with_for_update=True);now=await db_now(s)
        if (not task or task.user_id!=claim.user_id or task.claim_token!=claim.token
            or not task.lease_expires_at or task.lease_expires_at<=now or task.phase in ('committed','blocked')):
            raise AppError('MEMORY_CLAIM_EXPIRED','画像维护领取已失效。',409)
        return state,task,now

    async def current(self,s,user,key,now):
        return await s.scalar(select(MemoryRecord).where(MemoryRecord.user_id==user,MemoryRecord.kind=='preference',
            MemoryRecord.preference_key==key,MemoryRecord.status=='active',MemoryRecord.expires_at>now).with_for_update())

    def loses(self,state,old,key,value,basis,time):
        forgotten=(state.forget_before_by_key or {}).get(key)
        return bool((forgotten and time.isoformat()+'Z'<=forgotten) or (old and (same_preference(old.value,value)
            or preference_rank(old.basis)>preference_rank(basis) or (old.basis==basis and old.source_time>=time))))

    async def save_extracted(self,claim,draft):
        async with self.db.session() as s,s.begin():
            state,task,now=await self.locked(s,claim)
            if task.phase!='pending': return
            seen=set()
            for candidate in draft.preferences[:self.settings.memory_max_preference_candidates]:
                key=candidate.preference_key
                if key in seen or not accept_candidate(candidate,claim.messages,self.settings.memory_preference_min_confidence): continue
                seen.add(key)
                time=datetime.fromisoformat(max(m.source_time for m in claim.messages if m.id in candidate.source_message_ids).rstrip('Z'))
                old=await self.current(s,claim.user_id,key,now)
                if self.loses(state,old,key,candidate.value,candidate.basis,time): continue
                value=normalized(candidate.value) if key in VALUES else candidate.value.strip()
                version=await s.scalar(select(MemoryRecord.record_version).where(MemoryRecord.user_id==claim.user_id,
                    MemoryRecord.preference_key==key).order_by(MemoryRecord.record_version.desc()).limit(1).with_for_update())
                origins={claim.conversation_by_message[mid] for mid in candidate.source_message_ids}
                text=key+': '+value
                s.add(MemoryRecord(id=str(uuid5(NAMESPACE_URL,task.id+':'+key)),user_id=claim.user_id,kind='preference',
                    preference_key=key,value=value,text=text,record_version=(version or 0)+1,revision=0,
                    basis=candidate.basis,confidence=candidate.confidence,status='staged',profile_job_id=task.id,
                    source_conversation_id=next(iter(origins)) if len(origins)==1 else None,
                    source_message_ids=candidate.source_message_ids,source_hash=source_hash(claim.messages),source_time=time,
                    content_hash=digest(text),embedding_profile=self.settings.embedding_profile,model_id=self.settings.llm_model,
                    extraction_schema_version=2,expires_at=now+timedelta(days=self.settings.memory_preference_retention_days)))
            task.draft=draft.model_dump();task.phase='extracted';task.updated_at=now

    async def staged_records(self,claim):
        async with self.db.session() as s:
            rows=(await s.scalars(select(MemoryRecord).where(MemoryRecord.user_id==claim.user_id,
                MemoryRecord.profile_job_id==claim.id,MemoryRecord.status=='staged'))).all()
            return [self.repo.record_snapshot(r) for r in rows]

    async def mark_indexed(self,claim):
        async with self.db.session() as s,s.begin():
            _,task,now=await self.locked(s,claim)
            if task.phase=='extracted': task.phase='indexed';task.updated_at=now

    async def commit(self,claim):
        async with self.db.session() as s,s.begin():
            state,task,now=await self.locked(s,claim)
            if task.phase!='indexed': raise AppError('MEMORY_INDEX_INCONSISTENT','画像索引未就绪。',409)
            messages,_=await self.sources(s,task)
            if source_hash(messages)!=source_hash(claim.messages):
                raise AppError('MEMORY_PROFILE_SOURCE_CHANGED','画像来源已变化。',409)
            rows=list((await s.scalars(select(MemoryRecord).where(MemoryRecord.user_id==claim.user_id,
                MemoryRecord.profile_job_id==task.id,MemoryRecord.status=='staged').with_for_update())).all())
            count=0
            for row in rows:
                old=await self.current(s,claim.user_id,row.preference_key,now)
                if self.loses(state,old,row.preference_key,row.value,row.basis,row.source_time):
                    row.status='superseded';self.repo.queue_cleanup(s,row);continue
                if old: old.status='superseded';row.supersedes_record_id=old.id;self.repo.queue_cleanup(s,old)
                if not count: state.revision+=1
                row.status='active';row.revision=state.revision;row.updated_at=now;count+=1
            task.phase='committed';task.claim_token=None;task.lease_expires_at=None;task.error_code=None
            task.updated_at=now;task.draft=None
            return count

    async def record_failure(self,claim,code):
        async with self.db.session() as s,s.begin():
            await self.repo.user_state(s,claim.user_id,True)
            task=await s.get(MemoryProfileJob,claim.id,with_for_update=True)
            if task and task.user_id==claim.user_id and task.claim_token==claim.token and task.phase!='committed':
                task.claim_token=None;task.lease_expires_at=None;task.error_code=code
                task.next_attempt_at=await db_now(s)+timedelta(seconds=10 if task.attempt_count==1 else 60)
                if task.attempt_count>=3: task.phase='blocked'

    async def reset_retry(self,user):
        async with self.db.session() as s,s.begin():
            await self.repo.user_state(s,user,True);now=await db_now(s)
            rows=(await s.scalars(select(MemoryProfileJob).where(MemoryProfileJob.user_id==user,
                MemoryProfileJob.phase!='committed').with_for_update())).all()
            for task in rows:
                if task.lease_expires_at and task.lease_expires_at>now: continue
                task.next_attempt_at=None;task.claim_token=None;task.lease_expires_at=None;task.attempt_count=0
                if task.phase=='blocked': task.phase='extracted' if task.draft is not None else 'pending'

    async def due_users(self,limit,user=None):
        # Includes legacy committed batches; read-only and no paid dependencies.
        async with self.db.session() as s:
            now=await db_now(s)
            jobs=select(MemoryProfileJob.user_id).where(MemoryProfileJob.phase.in_(('pending','extracted','indexed')),
                MemoryProfileJob.attempt_count<3,(MemoryProfileJob.next_attempt_at.is_(None))|(MemoryProfileJob.next_attempt_at<=now),
                (MemoryProfileJob.lease_expires_at.is_(None))|(MemoryProfileJob.lease_expires_at<=now))
            ungrouped=select(MemoryCompaction.user_id).where(MemoryCompaction.phase=='committed',
                MemoryCompaction.profile_job_id.is_(None)).group_by(MemoryCompaction.user_id).having(func.count()>=5)
            if user: jobs=jobs.where(MemoryProfileJob.user_id==user);ungrouped=ungrouped.where(MemoryCompaction.user_id==user)
            eligible=jobs.union(ungrouped).subquery()
            users=list((await s.scalars(select(eligible.c.user_id).order_by(eligible.c.user_id).limit(limit))).all())
            result=[]
            for owner in users:
                run=await s.scalar(select(ChatRun).where(ChatRun.user_id==owner,ChatRun.status=='completed').order_by(ChatRun.finished_at.desc()).limit(1))
                if run: result.append(dict(user_id=owner,conversation_id=run.conversation_id,run_id=run.id,
                    user_message_id=run.user_message_id,assistant_message_id=run.assistant_message_id))
            return result
