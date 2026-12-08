import json
import pytest
from app.adapters.memory import RedisMemoryStore
from app.core.config import Settings
from app.core.errors import AppError
from app.services.memory import MemoryService, SYSTEM, prompt_tokens


class RedisStub:
    def __init__(self, value=None, fail=False):
        self.value, self.fail, self.writes = value, fail, []
    async def get(self, key):
        if self.fail:
            raise ConnectionError()
        return self.value
    async def eval(self, *args):
        if self.fail:
            raise ConnectionError()
        self.writes.append(args)
        return 1
    async def aclose(self):
        pass


def cache_data(version=2):
    return {"schema_version":1,"context_version":version,"summary_text":"","summary_through_seq":0,
        "messages":[{"role":"user","content":"hello","seq":1,"run_id":"run"},
                    {"role":"assistant","content":"hi","seq":2,"run_id":"run"}]}


@pytest.mark.parametrize("data", ["broken", json.dumps(cache_data(1)), json.dumps({**cache_data(),"schema_version":99}),
    json.dumps({**cache_data(),"messages":cache_data()["messages"][:1]})])
async def test_invalid_or_stale_cache_is_a_miss(data):
    cache=RedisMemoryStore(Settings(_env_file=None),client=RedisStub(data))
    assert await cache.get("user","conversation",2) is None


async def test_valid_cache_and_versioned_atomic_write():
    client=RedisStub(json.dumps(cache_data()))
    cache=RedisMemoryStore(Settings(_env_file=None),client=client)
    assert (await cache.get("u","c",2))["messages"][0]["content"] == "hello"
    await cache.put("u","c",cache_data())
    script,numkeys,key,raw,version,ttl=client.writes[-1]
    assert key == "campus:development:chat:v1:u:c:context" and version==2 and ttl==1800
    assert "tonumber(value.context_version) > tonumber(ARGV[2])" in script


async def test_redis_outage_is_nonfatal():
    cache=RedisMemoryStore(Settings(_env_file=None),client=RedisStub(fail=True))
    assert await cache.get("u","c",2) is None
    await cache.put("u","c",cache_data())


async def test_context_budget_drops_whole_old_turns():
    rows=[]
    for i in range(4):
        rows += [{"role":"user","content":f"q{i}"+"x"*150,"seq":i*2+1,"run_id":str(i)},
                 {"role":"assistant","content":f"a{i}"+"x"*150,"seq":i*2+2,"run_id":str(i)}]
    class Repo:
        async def state(self,*args):
            return {"context_version":1,"summary_text":"","summary_through_seq":0}
        async def completed_count(self,*args):
            return 8
        async def completed(self,*args,**kwargs):
            return rows
    settings=Settings(_env_file=None,chat_input_token_budget=1000)
    memory=MemoryService(Repo(),RedisMemoryStore(settings),None,settings)
    result=await memory.build("u","c","current","run")
    assert prompt_tokens(result)<=1000
    assert result[0]["content"]==SYSTEM and result[-1]["content"]=="current"
    assert len(result[1:-1]) % 2 == 0
    assert result[-2]["content"].startswith("a3")
    assert not any(m["content"].startswith("q0") for m in result)


def test_current_input_is_rejected_without_truncation():
    settings=Settings(_env_file=None)
    memory=MemoryService(None,None,None,settings)
    with pytest.raises(AppError):
        memory.validate_input("中"*2000)


async def test_large_summary_does_not_displace_recent_complete_turn():
    class Repo:
        async def state(self, *args):
            return {"context_version":1, "summary_text":"s"*1200, "summary_through_seq":0}
        async def completed_count(self, *args):
            return 2
        async def completed(self, *args, **kwargs):
            return cache_data()["messages"]
    settings=Settings(_env_file=None,chat_input_token_budget=1000)
    result=await MemoryService(Repo(),RedisMemoryStore(settings),None,settings).build("u","c","current","run")
    assert [m["content"] for m in result[1:]] == ["hello","hi","current"]
    assert prompt_tokens(result)<=1000


async def test_only_valid_cache_hit_refreshes_ttl():
    client=RedisStub(json.dumps(cache_data()))
    cache=RedisMemoryStore(Settings(_env_file=None),client=client)
    assert await cache.get("u","c",2) is not None
    assert len(client.writes)==1
    script,_,key,raw,ttl=client.writes[0]
    assert "EXPIRE" in script and raw==client.value and ttl==1800
    assert key==cache.key("u","c")
    client.writes.clear()
    assert await cache.get("u","c",3) is None
    assert client.writes==[]


async def test_cache_changed_during_read_is_treated_as_miss():
    class ReplacedRedis(RedisStub):
        async def eval(self,*args):
            return 0
    cache=RedisMemoryStore(Settings(_env_file=None),client=ReplacedRedis(json.dumps(cache_data())))
    assert await cache.get("u","c",2) is None


async def test_injected_token_counter_controls_input_and_context_budget():
    class Counter:
        method="test_exact"
        estimated=False
        def count_text(self,text):
            return len(text)
        def count_messages(self,messages):
            return sum(self.count_text(m["content"]) for m in messages)
    settings=Settings(_env_file=None,chat_single_input_max_tokens=10)
    memory=MemoryService(None,None,None,settings,counter=Counter())
    memory.validate_input("中"*10)
    with pytest.raises(AppError):
        memory.validate_input("中"*11)
