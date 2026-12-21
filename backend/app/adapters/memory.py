import json
import logging
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal
from redis.asyncio import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry

log = logging.getLogger(__name__)


class CachedMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant"]
    content: str
    seq: int = Field(gt=0)
    run_id: str


class ContextCache(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    context_version: int = Field(ge=0)
    summary_text: str = ""
    summary_through_seq: int = Field(ge=0)
    messages: list[CachedMessage]


class WorkingContextCache(BaseModel):
    model_config=ConfigDict(extra='forbid')
    schema_version: Literal[2]=2
    memory_policy: Literal['three_level_v1']='three_level_v1'
    context_version: int = Field(ge=0)
    working_archived_through_seq: int = Field(ge=0)
    messages: list[CachedMessage]


CAS_SCRIPT = """
local old = redis.call('GET', KEYS[1])
if old then
  local ok, value = pcall(cjson.decode, old)
  if ok and type(value) == 'table' and tonumber(value.context_version) then
    if tonumber(value.context_version) > tonumber(ARGV[2]) then return 0 end
  end
end
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[3])
return 1
"""

TOUCH_SCRIPT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
return redis.call('EXPIRE', KEYS[1], ARGV[2])
"""


class RedisMemoryStore:
    def __init__(self, settings, client=None):
        self.settings = settings
        self.client = client or (Redis.from_url(settings.redis_url, decode_responses=True,
            socket_connect_timeout=settings.redis_connect_timeout_seconds,
            socket_timeout=settings.redis_socket_timeout_seconds,
            retry=Retry(NoBackoff(), 0)) if settings.redis_url else None)

    def key(self, user, cid):
        return f"campus:{self.settings.app_env}:chat:v1:{user}:{cid}:context"

    async def get(self, user, cid, version):
        if self.client is None:
            return None
        try:
            raw = await self.client.get(self.key(user, cid))
            if raw is None:
                return None
            value = ContextCache.model_validate_json(raw)
            if value.context_version != version or len(value.messages) > self.settings.memory_max_messages:
                return None
            rows = value.messages
            if len(rows) % 2 or any(rows[i].role != "user" or rows[i+1].role != "assistant"
                or rows[i].run_id != rows[i+1].run_id or rows[i+1].seq != rows[i].seq+1
                for i in range(0, len(rows), 2)):
                return None
            if any(m.seq <= value.summary_through_seq for m in rows) or any(a.seq >= b.seq for a,b in zip(rows,rows[1:])):
                return None
            if not await self.client.eval(TOUCH_SCRIPT, 1, self.key(user, cid), raw, self.settings.memory_ttl_seconds):
                return None
            return value.model_dump()
        except Exception:
            log.info("memory_cache_miss reason=unavailable_or_invalid")
            return None

    async def put(self, user, cid, value):
        if self.client is None:
            return
        try:
            checked = ContextCache.model_validate(value)
            await self.client.eval(CAS_SCRIPT, 1, self.key(user, cid), checked.model_dump_json(),
                                   checked.context_version, self.settings.memory_ttl_seconds)
        except Exception:
            log.info("memory_cache_write_failed")

    async def close(self):
        if self.client:
            await self.client.aclose()

    def working_key(self,user,cid):
        return f'campus:{self.settings.app_env}:chat:v2:{user}:{cid}:context'

    async def get_working(self,user,cid,version,cursor):
        if self.client is None: return None
        try:
            key=self.working_key(user,cid)
            raw=await self.client.get(key)
            if raw is None: return None
            value=WorkingContextCache.model_validate_json(raw)
            if value.context_version!=version or value.working_archived_through_seq!=cursor or len(value.messages)>self.settings.memory_max_messages: return None
            rows=value.messages
            if any(m.seq<=cursor for m in rows) or any(a.seq>=b.seq for a,b in zip(rows,rows[1:])): return None
            if not await self.client.eval(TOUCH_SCRIPT,1,key,raw,self.settings.memory_ttl_seconds): return None
            return value.model_dump()['messages']
        except Exception: return None

    async def put_working(self,user,cid,state,rows):
        if self.client is None: return
        try:
            value=WorkingContextCache(context_version=state['context_version'],
                working_archived_through_seq=state['working_archived_through_seq'],messages=rows)
            await self.client.eval(CAS_SCRIPT,1,self.working_key(user,cid),value.model_dump_json(),value.context_version,self.settings.memory_ttl_seconds)
        except Exception:
            log.info('memory_working_cache_write_failed')
