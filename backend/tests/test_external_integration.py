"""Opt-in tests: dedicated migrated *_test MySQL database and separate Redis keys."""
import asyncio
import os
from uuid import uuid4
import pytest
from sqlalchemy import delete
from sqlalchemy.engine import make_url
from app.adapters.database import Database
from app.adapters.memory import RedisMemoryStore
from app.core.config import Settings
from app.core.errors import AppError
from app.models.chat import Conversation, ChatRun, Message
from app.repositories.chat import ChatRepository


@pytest.mark.skipif(not os.getenv("TEST_MYSQL_URL"),reason="TEST_MYSQL_URL not configured")
async def test_mysql_row_lock_accepts_only_one_concurrent_run():
    url=os.environ["TEST_MYSQL_URL"]
    assert make_url(url).database.endswith("_test"), "Use a dedicated *_test database"
    settings=Settings(_env_file=None,mysql_url=url)
    db=Database(url)
    repo=ChatRepository(db,settings)
    user="integration_"+uuid4().hex
    cid=(await repo.create(user,"Integration"))["conversation_id"]
    try:
        results=await asyncio.gather(repo.accept(user,cid,str(uuid4()),"first"),repo.accept(user,cid,str(uuid4()),"second"),return_exceptions=True)
        assert sum(isinstance(r,dict) for r in results)==1
        error=next(r for r in results if isinstance(r,Exception))
        assert isinstance(error,AppError) and error.code=="CONVERSATION_BUSY"
        winner=next(r for r in results if isinstance(r,dict))
        await repo.finish(user,cid,winner["run_id"],"completed","completed")
    finally:
        async with db.session() as s,s.begin():
            await s.execute(delete(Message).where(Message.conversation_id==cid))
            await s.execute(delete(ChatRun).where(ChatRun.conversation_id==cid))
            await s.execute(delete(Conversation).where(Conversation.id==cid,Conversation.user_id==user))
        await db.close()


@pytest.mark.skipif(not os.getenv("TEST_REDIS_URL"),reason="TEST_REDIS_URL not configured")
async def test_redis_atomic_cache_version_and_ttl():
    settings=Settings(_env_file=None,redis_url=os.environ["TEST_REDIS_URL"],app_env="integration_"+uuid4().hex)
    cache=RedisMemoryStore(settings)
    key=cache.key("test","test")
    try:
        value={"schema_version":1,"context_version":2,"summary_text":"","summary_through_seq":0,"messages":[]}
        await cache.put("test","test",value)
        await cache.put("test","test",{**value,"context_version":1})
        assert (await cache.get("test","test",2))["context_version"]==2
        assert 0<await cache.client.ttl(key)<=settings.memory_ttl_seconds
    finally:
        await cache.client.delete(key)
        await cache.close()
