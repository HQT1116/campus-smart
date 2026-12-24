"""Redis public cache and globally shared arXiv single-connection limiter."""
import asyncio
import json
import secrets
from contextlib import asynccontextmanager
from time import monotonic
from app.core.errors import AppError

ACQUIRE = """
local now = redis.call('TIME')
local ms = now[1]*1000+math.floor(now[2]/1000)
if redis.call('EXISTS',KEYS[1]) == 1 then return 50 end
local next = tonumber(redis.call('GET',KEYS[2]) or '0')
if ms < next then return next-ms end
redis.call('SET',KEYS[1],ARGV[1],'PX',ARGV[2],'NX')
redis.call('SET',KEYS[2],ms+tonumber(ARGV[3]),'PX',tonumber(ARGV[3])+1000)
return 0
"""
RELEASE = """
if redis.call('GET',KEYS[1]) == ARGV[1] then return redis.call('DEL',KEYS[1]) end
return 0
"""


class RedisPaperCache:
    def __init__(self, redis, settings):
        self.redis,self.settings=redis,settings
        self.namespace=f'campus:{settings.app_env}:papers:'
        # Global across environments using the same Redis; cache entries are isolated.
        self.limiter='campus:arxiv:upstream:'

    async def get(self,key):
        raw=await self.redis.get(self.namespace+key)
        return json.loads(raw) if raw is not None else None

    async def put(self,key,value,ttl):
        await self.redis.set(self.namespace+key,json.dumps(value,ensure_ascii=False,allow_nan=False),ex=ttl)

    @asynccontextmanager
    async def upstream(self,deadline):
        token=secrets.token_urlsafe(24)
        acquired=False
        try:
            while True:
                remaining=deadline-monotonic()
                if remaining<=0: raise AppError('PAPER_RATE_LIMITED','论文请求等待超过本轮期限。',503)
                try:
                    wait=await self.redis.eval(ACQUIRE,2,self.limiter+'lease',self.limiter+'next_start',token,
                        30000, int(self.settings.arxiv_min_interval_seconds*1000))
                except Exception:
                    raise AppError('PAPER_UPSTREAM_UNAVAILABLE','论文共享限流暂时不可用。',503) from None
                if wait==0:
                    acquired=True
                    break
                await asyncio.sleep(min(float(wait)/1000,remaining,.1))
            async with asyncio.timeout(min(20,deadline-monotonic())):
                yield
        finally:
            if acquired:
                try: await self.redis.eval(RELEASE,1,self.limiter+'lease',token)
                except Exception: pass  # Lease expires; never delete another holder's lock.
