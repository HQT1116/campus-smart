"""Explicit bounded maintenance. No model calls are made at startup or on GET."""
import argparse
import asyncio
import json
from time import monotonic
from app.core.config import Settings
from app.core.errors import AppError
from app.adapters.database import Database
from app.adapters.llm import OpenAIModel
from app.adapters.embedding import OpenAIEmbedding
from app.adapters.private_memory import PrivateMemoryVectorStore
from app.adapters.memory_extraction import MemoryExtractionModel
from app.repositories.chat import ChatRepository
from app.repositories.memory import MemoryRepository
from app.services.memory_compaction import MemoryCompactionService
from app.schemas.agent import AgentContext


def parser():
    p=argparse.ArgumentParser(description='私人记忆显式维护；使用有限批次，输出不包含私人正文。')
    p.add_argument('command',choices=['process-compactions','process-profiles','repair-index','expire'])
    p.add_argument('--limit',type=int,default=10)
    p.add_argument('--after',help='repair-index 的上一批最后记录 ID')
    p.add_argument('--user-id',help='只处理指定用户')
    p.add_argument('--conversation-id',help='process-compactions 仅处理指定会话')
    p.add_argument('--dry-run',action='store_true',help='只读列出数量；零模型、Embedding 和索引调用')
    p.add_argument('--reset-blocked',action='store_true',help='重置指定用户的失败画像；情景摘要还需指定会话')
    return p


async def execute(args,settings=None):
    cfg=settings or Settings()
    if not cfg.three_level_memory_enabled: raise AppError('MEMORY_DISABLED','请先配置三级记忆并完成迁移。',400)
    if not 1<=args.limit<=100: raise AppError('VALIDATION_ERROR','limit 范围为 1–100。',400)
    if args.command=='process-profiles' and args.conversation_id:
        raise AppError('VALIDATION_ERROR','画像按用户聚合，请使用 user-id 筛选。',400)
    if args.reset_blocked and (not args.user_id or args.command not in ('process-compactions','process-profiles')
        or (args.command=='process-compactions' and not args.conversation_id)):
        raise AppError('VALIDATION_ERROR','重置需要指定用户；情景摘要还需指定会话。',400)
    db=Database(cfg.mysql_url);chat=ChatRepository(db,cfg);repo=MemoryRepository(db,chat,cfg)
    model=embedding=vector=None
    try:
        if args.dry_run:
            if args.command=='process-compactions':
                rows=await repo.due_compactions(args.limit,args.user_id,args.conversation_id)
            elif args.command=='process-profiles': rows=await repo.profiles.due_users(args.limit,args.user_id)
            elif args.command=='repair-index': rows=await repo.repair_records(args.limit,args.after,args.user_id)
            else: rows=await repo.expired_ids(args.limit,args.user_id)
            return {'dry_run':True,'eligible':len(rows)}
        vector=PrivateMemoryVectorStore(cfg)
        result={}
        if args.command=='process-compactions':
            if args.reset_blocked: await repo.reset_retry(args.user_id,args.conversation_id)
            model=OpenAIModel(cfg);embedding=OpenAIEmbedding(cfg)
            service=MemoryCompactionService(repo,MemoryExtractionModel(model,cfg),embedding,vector,cfg)
            counts={}
            for row in await repo.due_compactions(args.limit,args.user_id,args.conversation_id):
                outcome=await service.process_one(AgentContext(**row,message='',deadline=monotonic()+cfg.memory_compaction_timeout_seconds))
                counts[outcome.status]=counts.get(outcome.status,0)+1
            result={'counts':counts}
        elif args.command=='process-profiles':
            from app.adapters.profile_extraction import ProfileExtractionModel
            from app.services.memory_profiles import MemoryProfileService
            if args.reset_blocked: await repo.profiles.reset_retry(args.user_id)
            model=OpenAIModel(cfg);embedding=OpenAIEmbedding(cfg)
            service=MemoryProfileService(repo,ProfileExtractionModel(model,cfg),embedding,vector,cfg)
            counts={}
            for row in await repo.profiles.due_users(args.limit,args.user_id):
                outcome=await service.process_one(AgentContext(**row,message='',deadline=monotonic()+cfg.memory_compaction_timeout_seconds))
                counts[outcome.status]=counts.get(outcome.status,0)+1
            result={'counts':counts}
        elif args.command=='repair-index':
            embedding=OpenAIEmbedding(cfg)
            rows=await repo.repair_records(args.limit,args.after,args.user_id)
            for row in rows:
                async with asyncio.timeout(cfg.memory_compaction_timeout_seconds):
                    try: verified=await vector.verify([row])
                    except AppError: verified=False
                    if not verified:
                        await vector.upsert([row],await embedding.embed([row['text']]))
                        if not await vector.verify([row]): raise AppError('MEMORY_INDEX_INCONSISTENT','索引核验失败。',503)
            result={'checked':len(rows),'next_after':rows[-1]['id'] if rows else None}
        else: result={'expired':await repo.expire_records(args.limit,args.user_id)}
        cleaned=0
        for op in await repo.cleanup_operations(args.limit):
            async with asyncio.timeout(cfg.memory_search_timeout_seconds):
                await vector.delete(repo.owner_key(op['user_id']),[op['record_id']])
                await repo.complete_cleanup(op['operation_id']);cleaned+=1
        return {**result,'cleaned':cleaned}
    finally:
        if model: await model.close()
        if embedding: await embedding.close()
        if vector: await vector.close()
        await db.close()


def main():
    try:
        print(json.dumps({'data':asyncio.run(execute(parser().parse_args())),'error':None},ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({'data':None,'error':{'code':exc.code if isinstance(exc,AppError) else 'MEMORY_MAINTENANCE_FAILED',
            'message':exc.message if isinstance(exc,AppError) else '记忆维护失败，请检查依赖和迁移。'}},ensure_ascii=False))
        return 1


if __name__=='__main__': raise SystemExit(main())
