"""SQL authority for unified retrieval; private vector candidates never supply text."""
from sqlalchemy import select,func,literal,and_,or_,union_all,case
from app.models.chat import Message,ChatRun,Conversation
from app.models.memory import MemoryRecord
from app.adapters.database import db_now
from app.schemas.memory_retrieval import utc
from app.repositories.memory import digest
from app.core.errors import AppError


def key(row):
    return (row['source_time'],row['conversation_id'] or '',row.get('seq') or 0,row['kind'],row['id'])


class RetrievalRepository:
    def __init__(self,repo): self.repo,self.db=repo,repo.db

    async def queries(self,s,context,args,state,keywords):
        await self.repo.chat.owned(s,context.user_id,context.conversation_id)
        cutoff=utc(state['snapshot']).replace(tzinfo=None);start,end=args.interval()
        start=start.replace(tzinfo=None) if start else None;end=end.replace(tzinfo=None) if end else None
        now=await db_now(s)
        message=select(Message).join(ChatRun,and_(Message.run_id==ChatRun.id,Message.conversation_id==ChatRun.conversation_id)).join(Conversation,Message.conversation_id==Conversation.id).where(
            Conversation.user_id==context.user_id,ChatRun.user_id==context.user_id,ChatRun.status=='completed',
            Message.status=='completed',Message.role.in_(['user','assistant']),ChatRun.id!=context.run_id,
            Message.created_at<=cutoff,ChatRun.finished_at<=cutoff)
        record=select(MemoryRecord).outerjoin(Conversation,MemoryRecord.source_conversation_id==Conversation.id).where(
            MemoryRecord.user_id==context.user_id,MemoryRecord.status=='active',MemoryRecord.deleted_at.is_(None),
            MemoryRecord.expires_at>now,MemoryRecord.revision<=state['revision'],MemoryRecord.created_at<=cutoff,
            MemoryRecord.embedding_profile==self.repo.settings.embedding_profile,
            or_(MemoryRecord.source_conversation_id.is_(None),Conversation.user_id==context.user_id))
        if args.scope=='current_conversation':
            message=message.where(Message.conversation_id==context.conversation_id)
            record=record.where(MemoryRecord.source_conversation_id==context.conversation_id)
        if args.role!='all': message=message.where(Message.role==args.role)
        if start:
            message=message.where(Message.created_at>=start);record=record.where(MemoryRecord.source_time>=start)
        if end:
            message=message.where(Message.created_at<end);record=record.where(MemoryRecord.source_time<end)
        queries={}
        for kind in args.targets:
            model=Message if kind=='chat_message' else MemoryRecord
            query=message if kind=='chat_message' else record.where(MemoryRecord.kind==kind)
            content=model.content if kind=='chat_message' else model.text
            matches=[func.lower(content).contains(k.lower(),autoescape=True) for k in args.keywords] if keywords else []
            if matches: query=query.where(and_(*matches) if args.keyword_match=='all' else or_(*matches))
            queries[kind]=(query,sum((case((p,1),else_=0) for p in matches),literal(0)))
        return queries

    def row(self,model,kind):
        if kind=='chat_message':
            return dict(id=model.id,kind=kind,content=model.content,source_time=model.created_at.isoformat()+'Z',
                conversation_id=model.conversation_id,role=model.role,seq=model.seq,source_message_ids=[model.id],record_version=None)
        if digest(model.text)!=model.content_hash: raise AppError('MEMORY_RETRIEVAL_CHANGED','记忆内容校验失败。',503)
        return dict(id=model.id,kind=kind,content=model.text,source_time=model.source_time.isoformat()+'Z',
            conversation_id=model.source_conversation_id,role=None,seq=None,source_message_ids=model.source_message_ids,
            record_version=model.record_version)

    async def hydrate_in(self,s,queries,keys):
        found={}
        for kind,(query,_) in queries.items():
            ids=[identity for k,identity in keys if k==kind]
            if not ids: continue
            model=Message if kind=='chat_message' else MemoryRecord
            for row in (await s.scalars(query.where(model.id.in_(ids)))).all(): found[(kind,row.id)]=self.row(row,kind)
        return [found[k] for k in keys if k in found]

    async def page(self,context,args,state,anchor=None,ranked=False):
        async with self.db.session() as s:
            queries=await self.queries(s,context,args,state,args.mode in ('keyword','hybrid'))
            parts=[]
            for kind,(query,rank) in queries.items():
                model=Message if kind=='chat_message' else MemoryRecord
                stamp=Message.created_at if kind=='chat_message' else MemoryRecord.source_time
                cid=Message.conversation_id if kind=='chat_message' else func.coalesce(MemoryRecord.source_conversation_id,'')
                seq=Message.seq if kind=='chat_message' else literal(0)
                parts.append(query.with_only_columns(stamp.label('stamp'),cid.label('cid'),seq.label('seq'),
                    literal(kind).label('kind'),model.id.label('id'),rank.label('rank')))
            source=union_all(*parts).subquery()
            total=await s.scalar(select(func.count()).select_from(source))
            columns=[source.c.stamp,source.c.cid,source.c.seq,source.c.kind,source.c.id]
            query=select(source)
            if anchor:
                values=[utc(anchor[0]).replace(tzinfo=None),*anchor[1:]]
                query=query.where(or_(*[and_(*[columns[j]==values[j] for j in range(i)],
                    columns[i]>values[i] if args.order=='asc' else columns[i]<values[i]) for i in range(5)]))
            if ranked: query=query.order_by(source.c.rank.desc())
            query=query.order_by(*[c.asc() if args.order=='asc' else c.desc() for c in columns]).limit(100 if ranked else args.limit+1)
            keys=[(row.kind,row.id) for row in (await s.execute(query)).all()]
            return await self.hydrate_in(s,queries,keys),total

    async def hydrate(self,context,args,state,keys):
        async with self.db.session() as s:
            queries=await self.queries(s,context,args,state,False)
            return await self.hydrate_in(s,queries,keys)
