import asyncio
from app.core.errors import AppError
from app.services.memory_preferences import valid_value,normalized


class MemoryManagementService:
    def __init__(self,repo,embedding,vector,settings): self.repo,self.embedding,self.vector,self.settings=repo,embedding,vector,settings

    async def edit(self,user,preference_key,value,expected,key):
        if not valid_value(preference_key,value): raise AppError('VALIDATION_ERROR','偏好值不符合支持的类型。',400)
        value=normalized(value) if preference_key in ('response_language','answer_length','answer_format','preferred_time_of_day') else value.strip()
        record,result=await self.repo.prepare_edit(user,preference_key,value,expected,key)
        if result: return result
        try:
            async with asyncio.timeout(self.settings.memory_compaction_timeout_seconds):
                vectors=await self.embedding.embed([record['text']])
                await self.vector.upsert([record],vectors)
                if not await self.vector.verify([record]): raise ValueError('Index verification')
                result=await self.repo.commit_edit(user,key)
                if result is None: raise AppError('MEMORY_VERSION_CONFLICT','画像版本已变化，请刷新。',409)
                return result
        except AppError: raise
        except Exception: raise AppError('MEMORY_INDEX_UNAVAILABLE','画像暂未更新，请稍后使用相同请求重试。',503) from None

    async def delete(self,user,identity,expected,key):
        return await self.repo.forget(user,identity,expected,key)
