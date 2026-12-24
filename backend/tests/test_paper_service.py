from time import monotonic
import pytest
from test_papers import ATOM


class Cache:
    def __init__(self): self.values={}; self.ttls=[]; self.entries=0
    async def get(self, key): return self.values.get(key)
    async def put(self, key, value, ttl): self.values[key]=value; self.ttls.append(ttl)
    def upstream(self, deadline):
        from contextlib import asynccontextmanager
        @asynccontextmanager
        async def enter():
            self.entries+=1
            yield
        return enter()


async def test_cache_hit_keeps_real_versions_and_does_not_enter_upstream_limiter():
    import httpx
    from app.adapters.arxiv import ArxivProvider
    from app.services.papers import PaperService
    from app.schemas.papers import PaperSearchArgs, PaperGetArgs
    from app.core.config import Settings
    count=[]
    async def handler(request): count.append(request); return httpx.Response(200, content=ATOM)
    provider=ArxivProvider(transport=httpx.MockTransport(handler))
    cache=Cache()
    service=PaperService(provider,cache,Settings(_env_file=None))
    first=await service.search(PaperSearchArgs(query='retrieval'),deadline=monotonic()+5)
    second=await service.search(PaperSearchArgs(query='retrieval'),deadline=monotonic()+5)
    assert first['cache_status']=='miss' and second['cache_status']=='hit'
    assert len(count)==1 and cache.entries==1 and cache.ttls==[900]
    paper=await service.get(PaperGetArgs(paper_id='2301.12345',version=3),deadline=monotonic()+5)
    assert paper['paper']['version']==3 and cache.ttls[-1]==86400
    await provider.close()


async def test_corrupt_cached_identity_and_query_are_never_served():
    import httpx
    from app.adapters.arxiv import ArxivProvider
    from app.services.papers import PaperService
    from app.schemas.papers import PaperSearchArgs,PaperGetArgs
    from app.core.config import Settings
    requests=[]
    async def handler(request):requests.append(request);return httpx.Response(200,content=ATOM)
    provider=ArxivProvider(transport=httpx.MockTransport(handler));cache=Cache()
    service=PaperService(provider,cache,Settings(_env_file=None))
    search=PaperSearchArgs(query='retrieval')
    await service.search(search,deadline=monotonic()+5)
    cache.values[service._key('search',search)]['query_filters']['query']='different'
    await service.search(search,deadline=monotonic()+5)
    get=PaperGetArgs(paper_id='2301.12345',version=3)
    await service.get(get,deadline=monotonic()+5)
    cached=cache.values[service._key('get',get)]['paper']
    cached.update(paper_id='2301.99999',abs_url='https://arxiv.org/abs/2301.99999v3')
    result=await service.get(get,deadline=monotonic()+5)
    assert result['paper']['paper_id']=='2301.12345' and len(requests)==4
    await provider.close()
