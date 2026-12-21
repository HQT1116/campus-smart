import asyncio
import contextlib
from time import monotonic
from uuid import uuid4
from pydantic import ValidationError
from app.adapters.tokens import Utf8TokenCounter
from app.core.errors import AppError
from app.schemas.memory import CompactionDraft,CompactionOutcome
from app.services.run_budget import current_budget


class MemoryCompactionService:
    def __init__(self,repo,extraction,embedding,vector,settings):
        self.repo,self.extraction,self.embedding,self.vector,self.settings=repo,extraction,embedding,vector,settings

    async def process_one(self,context,*,reserve_final=False):
        if not self.settings.three_level_memory_enabled: return CompactionOutcome(status='skipped')
        remaining=context.deadline-monotonic()
        if remaining<1: return CompactionOutcome(status='deferred')
        budget=current_budget.get()
        if reserve_final:
            remaining-=self.settings.orchestration_finalize_reserve_seconds
            if remaining<1 or (budget is not None and budget.llm_calls>=budget.llm_limit-2):
                return CompactionOutcome(status='deferred')
        if budget is not None and budget.compaction_attempted: return CompactionOutcome(status='deferred')
        claim=await self.repo.claim(context.user_id,context.conversation_id,str(uuid4()))
        if claim is None: return CompactionOutcome(status='skipped')
        if budget is not None: budget.compaction_attempted=True
        started=monotonic()
        try:
            async with asyncio.timeout(min(remaining,self.settings.memory_compaction_timeout_seconds)):
                draft=claim.draft
                if draft is None:
                    counter=Utf8TokenCounter()
                    if sum(counter.count_text(m.content) for m in claim.messages)>min(self.settings.memory_compaction_input_max_tokens,
                        self.settings.llm_context_window-self.settings.memory_compaction_output_max_tokens-self.settings.chat_token_reserve):
                        raise AppError('MEMORY_COMPACTION_INPUT_LIMIT','固定来源超过记忆提取预算。',400)
                    async with asyncio.timeout(self.settings.memory_compaction_llm_timeout_seconds):
                        raw=await self.extraction.extract(list(claim.messages),claim.source_ids,{})
                    if hasattr(raw,'model_dump'): raw=raw.model_dump()
                    try:
                        draft=CompactionDraft.model_validate(raw)
                    except ValidationError:
                        raise AppError('MEMORY_EXTRACTION_SCHEMA_INVALID','记忆提取字段未通过校验。',503) from None
                    if counter.count_text(draft.summary)>self.settings.memory_episode_max_tokens:
                        raise AppError('MEMORY_EXTRACTION_SUMMARY_LIMIT','记忆摘要超过预算。',503)
                    await self.repo.save_extracted(claim,draft)
                records=await self.repo.staged_records(claim)
                if claim.phase!='indexed':
                    verified=False
                    if claim.phase=='extracted':
                        try: verified=await self.vector.verify(records)
                        except Exception: pass
                    if not verified:
                        vectors=await self.embedding.embed([r['text'] for r in records])
                        await self.vector.upsert(records,vectors)
                        if not await self.vector.verify(records):
                            raise AppError('MEMORY_INDEX_INCONSISTENT','记忆索引核验失败。',503)
                    await self.repo.mark_indexed(claim)
                if not await self.repo.commit_archive(claim):
                    raise AppError('MEMORY_SOURCE_CHANGED','记忆来源已变化。',409)
                # The archive commit is authoritative even if activity transport fails.
                with contextlib.suppress(Exception):
                    activity=await self.repo.audit(context,'maintenance','compact','succeeded',len(records),elapsed=round((monotonic()-started)*1000))
                    from app.services.memory_search import publish
                    await publish(activity)
                return CompactionOutcome(status='committed')
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                async with asyncio.timeout(2): await self.repo.record_failure(claim,'MEMORY_INTERRUPTED')
            raise
        except Exception as exc:
            code=exc.code if isinstance(exc,AppError) else 'MEMORY_COMPACTION_UNAVAILABLE'
            with contextlib.suppress(Exception):
                async with asyncio.timeout(2):
                    await self.repo.record_failure(claim,code)
                    activity=await self.repo.audit(context,'maintenance','compact','deferred',code=code,elapsed=round((monotonic()-started)*1000))
                    from app.services.memory_search import publish
                    await publish(activity)
            return CompactionOutcome(status='failed',error_code=code)
