"""Public paper caching and bounded result projection."""
import asyncio
import hashlib
import json
from app.schemas.papers import PaperSearchResult, PaperGetResult, PaperRecord
from app.core.errors import AppError


class PaperService:
    def __init__(self, provider, cache, settings): self.provider,self.cache,self.settings=provider,cache,settings

    def _key(self, operation, arguments):
        return operation+':v1:'+hashlib.sha256(json.dumps(arguments.model_dump(),sort_keys=True,ensure_ascii=False).encode()).hexdigest()

    async def _cached(self, key, schema):
        try:
            value = await self.cache.get(key)
            if value is None or self._size(value)>self.settings.academic_result_max_bytes: return None
            return schema.model_validate(value).model_dump()
        except Exception: return None

    async def _save(self, key, value, ttl):
        try: await self.cache.put(key,value,ttl)
        except Exception: pass

    async def search(self, args, *, deadline):
        key = self._key('search',args)
        cached = await self._cached(key, PaperSearchResult)
        if cached is not None and cached['query_filters']==args.model_dump(): return {**cached,'cache_status':'hit'}
        async with asyncio.timeout_at(deadline), self.cache.upstream(deadline):
            raw = await self.provider.search(args)
        if len(raw['items'])>args.limit or raw['total_matches']<len(raw['items']):
            raise AppError('PAPER_RESPONSE_INVALID','论文分页元数据无效。',503)
        items=[]
        for record in raw['items']:
            paper=PaperRecord.model_validate(record).model_dump()
            candidate = self._search_result(args,items+[paper],raw)
            if self._size(candidate)>self.settings.academic_result_max_bytes:
                if not items:
                    # Preserve the first ranked record and explicitly mark an abstract prefix.
                    while len(paper['abstract'])>1 and self._size(self._search_result(args,[paper],raw))>self.settings.academic_result_max_bytes:
                        paper['abstract']=paper['abstract'][:max(1,len(paper['abstract'])//2)]
                        paper['abstract_complete']=False
                    if self._size(self._search_result(args,[paper],raw))>self.settings.academic_result_max_bytes:
                        raise AppError('PAPER_RESULT_LIMIT','论文元数据超过容量。',503)
                    items.append(paper)
                break
            items.append(paper)
        result=PaperSearchResult.model_validate(self._search_result(args,items,raw)).model_dump()
        await self._save(key,result,self.settings.paper_search_cache_ttl_seconds if items else self.settings.paper_empty_cache_ttl_seconds)
        return result

    def _search_result(self,args,items,raw):
        end=args.offset+len(items)
        more=end<raw['total_matches']
        return dict(items=items,returned_count=len(items),total_matches=raw['total_matches'],offset=args.offset,
            next_offset=end if more and items and end<50 else None,has_more=more,
            coverage='bounded_window' if more and end>=50 else 'page',query_filters=args.model_dump(),
            cache_status='miss',fetched_at=raw['fetched_at'])

    def _size(self,value): return len(json.dumps(value,ensure_ascii=False,allow_nan=False).encode())

    async def get(self,args,*,deadline):
        key=self._key('get',args)
        cached=await self._cached(key,PaperGetResult)
        if cached is not None and cached['paper']['paper_id']==args.paper_id and (args.version is None or cached['paper']['version']==args.version):
            return {**cached,'cache_status':'hit'}
        async with asyncio.timeout_at(deadline), self.cache.upstream(deadline):
            paper=PaperRecord.model_validate(await self.provider.get(args)).model_dump()
        if paper['paper_id']!=args.paper_id or args.version is not None and paper['version']!=args.version:
            raise AppError('PAPER_RESPONSE_INVALID','论文标识与请求不一致。',503)
        result=dict(paper=paper,cache_status='miss',fetched_at=paper['fetched_at'])
        while self._size(result)>self.settings.academic_result_max_bytes and len(paper['abstract'])>1:
            paper['abstract']=paper['abstract'][:max(1,len(paper['abstract'])//2)]
            paper['abstract_complete']=False
        if self._size(result)>self.settings.academic_result_max_bytes: raise AppError('PAPER_RESULT_LIMIT','论文元数据超过容量。',503)
        result=PaperGetResult.model_validate(result).model_dump()
        await self._save(key,result,self.settings.paper_version_cache_ttl_seconds if args.version is not None else self.settings.paper_latest_cache_ttl_seconds)
        return result
