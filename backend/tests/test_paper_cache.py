import asyncio
from time import monotonic
import pytest
from app.core.errors import AppError


class Redis:
    def __init__(self): self.held=None;self.started=False;self.released=[]
    async def eval(self,script,count,*args):
        if count==2:
            if self.held: return 10
            if not self.started:
                self.started=True
                return 5
            self.held=args[2];return 0
        token=args[1]
        if self.held==token:self.held=None;self.released.append(token);return 1
        return 0


async def test_shared_limiter_waits_and_releases_only_its_lease():
    from app.adapters.paper_cache import RedisPaperCache
    from app.core.config import Settings
    redis=Redis();cache=RedisPaperCache(redis,Settings(_env_file=None))
    async with cache.upstream(monotonic()+1):
        assert redis.held is not None
    assert redis.held is None and len(redis.released)==1
    redis.held='other'
    with pytest.raises(AppError) as error:
        async with cache.upstream(monotonic()+.01): pass
    assert error.value.code=='PAPER_RATE_LIMITED' and redis.held=='other'
