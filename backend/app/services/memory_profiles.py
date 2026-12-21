"""Independent bounded profile maintenance after the chat answer is persisted."""
import asyncio
import contextlib
from time import monotonic
from uuid import uuid4
from pydantic import ValidationError
from app.adapters.tokens import Utf8TokenCounter
from app.core.errors import AppError
from app.schemas.memory import ProfileDraft,CompactionOutcome
from app.services.run_budget import current_budget


class MemoryProfileService:
    def __init__(self,repo,extraction,embedding,vector,settings):
        self.repo,self.extraction,self.embedding,self.vector,self.settings=repo,extraction,embedding,vector,settings

    async def process_one(self,context):
        if not self.settings.three_level_memory_enabled: return CompactionOutcome(status='skipped')
        remaining=context.deadline-monotonic();budget=current_budget.get()
        if remaining<1 or (budget is not None and (budget.profile_attempted or budget.llm_calls>=budget.llm_limit)):
            return CompactionOutcome(status='deferred')
        claim=await self.repo.profiles.claim(context.user_id,str(uuid4()))
        if claim is None: return CompactionOutcome(status='skipped')
        if budget is not None: budget.profile_attempted=True
        started=monotonic()
        try:
            async with asyncio.timeout(min(remaining,self.settings.memory_compaction_timeout_seconds)):
                if claim.draft is None:
                    if sum(Utf8TokenCounter().count_text(m.content) for m in claim.messages)>self.settings.memory_compaction_input_max_tokens:
                        raise AppError('MEMORY_PROFILE_INPUT_LIMIT','固定画像来源超过提取预算。',400)
                    existing=await self.repo.existing_preferences(context.user_id)
                    async with asyncio.timeout(self.settings.memory_compaction_llm_timeout_seconds):
                        raw=await self.extraction.extract(list(claim.messages),claim.source_ids,existing)
                    try: draft=ProfileDraft.model_validate(raw)
                    except ValidationError:
                        raise AppError('MEMORY_PROFILE_SCHEMA_INVALID','画像字段未通过校验。',503) from None
                    await self.repo.profiles.save_extracted(claim,draft)
                records=await self.repo.profiles.staged_records(claim)
                if claim.phase!='indexed':
                    verified=not records
                    if records and claim.phase=='extracted':
                        try: verified=await self.vector.verify(records)
                        except Exception: pass
                    if not verified:
                        await self.vector.upsert(records,await self.embedding.embed([r['text'] for r in records]))
                        if not await self.vector.verify(records):
                            raise AppError('MEMORY_INDEX_INCONSISTENT','画像索引核验失败。',503)
                    await self.repo.profiles.mark_indexed(claim)
                count=await self.repo.profiles.commit(claim)
            with contextlib.suppress(Exception):
                activity=await self.repo.audit(context,'maintenance','profile','succeeded' if count else 'empty',count,elapsed=round((monotonic()-started)*1000))
                from app.services.memory_search import publish
                await publish(activity)
            return CompactionOutcome(status='committed')
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                async with asyncio.timeout(2): await self.repo.profiles.record_failure(claim,'MEMORY_INTERRUPTED')
            raise
        except Exception as error:
            code=error.code if isinstance(error,AppError) else 'MEMORY_PROFILE_UNAVAILABLE'
            with contextlib.suppress(Exception):
                async with asyncio.timeout(2):
                    await self.repo.profiles.record_failure(claim,code)
                    activity=await self.repo.audit(context,'maintenance','profile','deferred',code=code,elapsed=round((monotonic()-started)*1000))
                    from app.services.memory_search import publish
                    await publish(activity)
            return CompactionOutcome(status='failed',error_code=code)
