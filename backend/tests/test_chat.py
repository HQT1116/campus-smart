import json
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import create_app
from app.core.config import Settings
from app.adapters.llm import ModelChunk


class Model:
    def __init__(self):
        self.inputs = []
        self.fail = False

    async def stream(self, messages):
        self.inputs.append(messages)
        yield ModelChunk(content="你好，小明")
        if self.fail:
            raise TimeoutError("provider timeout")
        yield ModelChunk(finish_reason="stop", usage={"total_tokens": 12})

    async def summarize(self, messages):
        return "用户叫小明。"


@pytest.fixture
async def setup(tmp_path):
    settings = Settings(_env_file=None, mysql_url=f"sqlite+aiosqlite:///{tmp_path / 'chat.db'}", llm_model="test", llm_api_key="test", llm_base_url="https://example.invalid/v1")
    model = Model()
    app = create_app(settings, llm=model)
    from app.models.chat import Base
    async with app.state.database.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, model, app


async def conversation(client):
    response = await client.post("/api/v1/conversations", json={})
    assert response.status_code == 201
    return response.json()["data"]["conversation_id"]


async def send(client, cid, text="我叫小明", key=None):
    return await client.post("/api/v1/chat/stream", json={"conversation_id": cid, "client_request_id": key or str(uuid4()), "message": text})


@pytest.mark.asyncio
async def test_chat_persists_and_builds_real_multiturn_context(setup):
    client, model, app = setup
    cid = await conversation(client)
    response = await send(client, cid)
    assert response.status_code == 200
    assert "event: accepted" in response.text
    assert "event: done" in response.text
    await send(client, cid, "我叫什么")
    assert any(m["content"] == "我叫小明" for m in model.inputs[-1])
    messages = (await client.get(f"/api/v1/conversations/{cid}/messages")).json()["data"]["items"]
    assert len(messages) == 4
    assert all(m["status"] == "completed" for m in messages)
    assert response.headers["x-request-id"] != "local-request"


async def test_routing_history_keeps_recent_archived_messages_and_checks_owner(setup):
    from sqlalchemy import update
    from app.models.chat import Conversation
    from app.core.errors import AppError
    client,model,app=setup
    cid=await conversation(client)
    await send(client,cid,'根据上传文档解释方案')
    async with app.state.database.session() as session,session.begin():
        await session.execute(update(Conversation).where(Conversation.id==cid).values(
            memory_policy='three_level_v1',working_archived_through_seq=2))
    rows=await app.state.repo.routing_history('demo-user',cid,limit=8)
    assert [r['role'] for r in rows]==['user','assistant']
    assert rows[0]['content']=='根据上传文档解释方案'
    with pytest.raises(AppError) as error: await app.state.repo.routing_history('other',cid)
    assert error.value.status==404


@pytest.mark.asyncio
async def test_duplicate_and_conflicting_requests_do_not_generate_twice(setup):
    client, model, _ = setup
    cid = await conversation(client)
    key = str(uuid4())
    await send(client, cid, key=key)
    duplicate = await send(client, cid, key=key)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "CHAT_REQUEST_FINISHED"
    conflict = await send(client, cid, text="different", key=key)
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert len(model.inputs) == 1


@pytest.mark.asyncio
async def test_user_isolation_and_input_validation(setup):
    client, _, _ = setup
    cid = await conversation(client)
    hidden = await client.get(f"/api/v1/conversations/{cid}/messages", headers={"X-Demo-User-Id": "other"})
    assert hidden.status_code == 404
    invalid = await client.post("/api/v1/chat/stream", json={"conversation_id":cid,"message":"hello","client_request_id":str(uuid4()),"user_id":"other"})
    assert invalid.status_code == 400


@pytest.mark.asyncio
async def test_failed_answer_is_not_reused_as_memory(setup):
    client, model, _ = setup
    cid = await conversation(client)
    model.fail = True
    response = await send(client, cid, text="failed turn")
    assert "event: error" in response.text and "event: done" not in response.text
    model.fail = False
    await send(client, cid, text="new turn")
    assert not any(m["content"] == "failed turn" for m in model.inputs[-1])


@pytest.mark.asyncio
async def test_new_conversation_does_not_share_memory(setup):
    client, model, _ = setup
    await send(client, await conversation(client), text="private name")
    await send(client, await conversation(client), text="new chat")
    assert not any(m["content"] == "private name" for m in model.inputs[-1])


def events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


async def test_snapshot_pagination_and_run_ownership(setup):
    client, _, _ = setup
    cid = await conversation(client)
    response = await send(client, cid)
    records = events(response)
    assert [e["type"] for e in records] == ["accepted", "message_delta", "done"]
    assert [e["event_seq"] for e in records] == [1,2,3]
    rid = records[0]["run_id"]
    snapshot = await client.get(f"/api/v1/chat/runs/{rid}")
    assert snapshot.json()["data"]["assistant_message"]["content"] == "你好，小明"
    assert (await client.get(f"/api/v1/chat/runs/{rid}", headers={"X-Demo-User-Id":"other"})).status_code == 404
    page = (await client.get(f"/api/v1/conversations/{cid}/messages?limit=1")).json()["data"]
    assert page["has_more"] and page["items"][0]["seq"] == 2
    older = (await client.get(f"/api/v1/conversations/{cid}/messages?before_seq=2&limit=1")).json()["data"]
    assert not older["has_more"] and older["items"][0]["seq"] == 1


@pytest.mark.parametrize("reason,code", [(None,"MODEL_STREAM_INCOMPLETE"),("length","OUTPUT_LIMIT_REACHED")])
async def test_provider_eof_and_truncation_are_failures(setup, reason, code):
    client, model, _ = setup
    async def incomplete(messages):
        yield ModelChunk(content="未完成")
        if reason:
            yield ModelChunk(finish_reason=reason)
    model.stream = incomplete
    response = await send(client, await conversation(client))
    records = events(response)
    assert records[-1]["type"] == "error" and records[-1]["code"] == code
    snapshot = (await client.get(f"/api/v1/chat/runs/{records[0]['run_id']}")).json()["data"]
    assert snapshot["status"] == "failed"
    assert snapshot["assistant_message"]["content"] == "未完成"


async def test_busy_lease_recovery_and_stale_worker_fencing(setup):
    from datetime import timedelta
    from app.models.chat import ChatRun, utcnow
    from app.core.errors import AppError
    client, _, app = setup
    cid = await conversation(client)
    repo = app.state.repo
    ids = await repo.accept("demo-user", cid, str(uuid4()), "first")
    response = await send(client, cid)
    assert response.status_code == 409 and response.json()["error"]["code"] == "CONVERSATION_BUSY"
    async with app.state.database.session() as session, session.begin():
        run = await session.get(ChatRun, ids["run_id"])
        run.lease_expires_at = utcnow()-timedelta(seconds=1)
    await repo.recover()
    snapshot = await repo.snapshot("demo-user", ids["run_id"])
    assert snapshot["status"] == "interrupted"
    assert "event: done" in (await send(client,cid)).text
    with pytest.raises(AppError, match="运行已终止"):
        await repo.finish("demo-user",cid,ids["run_id"],"stale","completed")


async def test_rolling_summary_preserves_raw_history_and_recent_turns(setup):
    client, model, app = setup
    cid = await conversation(client)
    calls=[]
    async def summarize(messages):
        calls.append(messages)
        return "早期事实：用户叫小明"
    model.summarize=summarize
    for i in range(7):
        assert "event: done" in (await send(client,cid,text=f"turn-{i}")).text
    state=await app.state.repo.state("demo-user",cid)
    assert state["summary_through_seq"] == 4 and len(calls) == 1
    assert any("早期事实" in m["content"] for m in model.inputs[-1])
    assert not any(m["content"] == "turn-0" for m in model.inputs[-1])
    assert any(m["content"] == "turn-2" for m in model.inputs[-1])
    history=(await client.get(f"/api/v1/conversations/{cid}/messages")).json()["data"]["items"]
    assert len(history)==14


async def test_summary_failure_keeps_coverage_and_chat_works(setup):
    client, model, app = setup
    async def broken(messages):
        raise TimeoutError()
    model.summarize=broken
    cid=await conversation(client)
    for i in range(7):
        assert "event: done" in (await send(client,cid,text=f"turn-{i}")).text
    assert (await app.state.repo.state("demo-user",cid))["summary_through_seq"] == 0


async def test_cancelled_stream_saves_partial_and_releases_conversation(setup):
    import asyncio
    client, model, app=setup
    async def slow(messages):
        yield ModelChunk(content="部分回答")
        await asyncio.Event().wait()
    model.stream=slow
    cid=await conversation(client)
    service=app.state.chat
    ids=await service.accept("demo-user",cid,str(uuid4()),"hello")
    stream=service.events("demo-user",ids,"hello","request-test")
    assert "accepted" in await anext(stream)
    assert "message_delta" in await anext(stream)
    await stream.aclose()
    snapshot=await app.state.repo.snapshot("demo-user",ids["run_id"])
    assert snapshot["status"] == "interrupted" and snapshot["assistant_message"]["content"] == "部分回答"


async def test_disconnect_immediately_after_accepted_releases_run(setup):
    client, _, app=setup
    cid=await conversation(client)
    ids=await app.state.chat.accept("demo-user",cid,str(uuid4()),"hello")
    stream=app.state.chat.events("demo-user",ids,"hello","test")
    await anext(stream)
    await stream.aclose()
    assert (await app.state.repo.snapshot("demo-user",ids["run_id"]))["status"] == "interrupted"


async def test_final_commit_unknown_but_completed_does_not_overwrite_success(setup):
    client, _, app=setup
    real=app.state.repo.finish
    async def ambiguous(*args, **kwargs):
        await real(*args, **kwargs)
        raise ConnectionError("commit acknowledgement lost")
    app.state.repo.finish=ambiguous
    response=await send(client,await conversation(client))
    assert events(response)[-1]["type"] == "done"


async def test_summary_cannot_be_saved_by_expired_or_different_run(setup):
    client, _, app=setup
    cid=await conversation(client)
    state=await app.state.repo.state("demo-user",cid)
    assert not await app.state.repo.save_summary("demo-user",cid,state["context_version"],"stale summary",2,run_id=str(uuid4()))


async def test_checkpoint_saves_while_model_waits_without_more_text(setup,monkeypatch):
    import asyncio
    client,model,app=setup
    app.state.settings.checkpoint_interval_seconds=0.03
    clock=[0.0]
    monkeypatch.setattr("app.services.chat.monotonic",lambda:clock[0])
    monkeypatch.setattr("app.services.model_recovery.monotonic",lambda:clock[0])
    saved=asyncio.Event()
    closed=asyncio.Event()
    real=app.state.repo.checkpoint
    async def checkpoint(*args):
        await real(*args)
        saved.set()
    app.state.repo.checkpoint=checkpoint
    async def paused(messages):
        try:
            yield ModelChunk(content="暂停前的文本")
            clock[0]=0.1
            await asyncio.Event().wait()
        finally:
            closed.set()
    model.stream=paused
    cid=await conversation(client)
    ids=await app.state.chat.accept("demo-user",cid,str(uuid4()),"hello")
    stream=app.state.chat.events("demo-user",ids,"hello","test")
    try:
        await anext(stream)
        await anext(stream)
        await asyncio.wait_for(saved.wait(),1)
        snapshot=await app.state.repo.snapshot("demo-user",ids["run_id"])
        assert snapshot["assistant_message"]["content"]=="暂停前的文本"
        assert snapshot["assistant_message"]["status"]=="streaming"
    finally:
        await stream.aclose()
    assert closed.is_set()
    assert (await app.state.repo.snapshot("demo-user",ids["run_id"]))["status"]=="interrupted"


async def test_success_refreshes_cache_and_next_turn_hits_without_history_reload(setup):
    client,_,app=setup
    class Cache:
        def __init__(self):
            self.value=None
        async def get(self,u,c,v):
            return self.value if self.value and self.value["context_version"]==v else None
        async def put(self,u,c,value):
            self.value=value
    cache=Cache()
    app.state.memory.cache=cache
    cid=await conversation(client)
    assert "event: done" in (await send(client,cid)).text
    state=await app.state.repo.state("demo-user",cid)
    assert cache.value["context_version"]==state["context_version"]
    assert len(cache.value["messages"])==2
    original=app.state.repo.completed
    async def no_history(*args,**kwargs):
        raise AssertionError("valid cache should supply recent history")
    app.state.repo.completed=no_history
    try:
        context=await app.state.memory.build("demo-user",cid,"follow up","unused")
        assert any(m["content"]=="我叫小明" for m in context)
    finally:
        app.state.repo.completed=original


async def test_post_commit_cache_refresh_failure_does_not_change_success(setup):
    client,_,app=setup
    async def broken(*args):
        raise ConnectionError("cache refresh unavailable")
    app.state.memory.refresh=broken
    response=await send(client,await conversation(client))
    assert events(response)[-1]["type"]=="done"


async def test_final_write_failure_uses_documented_error_and_never_done(setup):
    client,_,app=setup
    real=app.state.repo.finish
    async def broken(*args,**kwargs):
        status=args[4] if len(args)>4 else kwargs.get("status")
        if status=="completed":
            raise ConnectionError("write failed")
        return await real(*args,**kwargs)
    app.state.repo.finish=broken
    records=events(await send(client,await conversation(client)))
    assert records[-1]["type"]=="error"
    assert records[-1]["code"]=="RESULT_PERSIST_FAILED"
    snapshot=await app.state.repo.snapshot("demo-user",records[0]["run_id"])
    assert snapshot["status"]=="failed"


async def test_cache_refresh_timeout_is_nonfatal(setup):
    import asyncio
    client,_,app=setup
    original=app.state.memory.refresh
    async def short_refresh(*args):
        async with asyncio.timeout(0.02):
            await original(*args)
    class Cache:
        async def get(self,*args):
            return None
        async def put(self,*args):
            if args[-1]["context_version"]>0:
                await asyncio.Event().wait()
    app.state.memory.cache=Cache()
    app.state.memory.refresh=short_refresh
    records=events(await send(client,await conversation(client)))
    assert records[-1]["type"]=="done"
    assert (await app.state.repo.snapshot("demo-user",records[0]["run_id"]))["status"]=="completed"


async def test_unavailable_database_during_final_write_returns_persist_error(setup):
    client,_,app=setup
    async def broken(*args,**kwargs):
        raise ConnectionError("private database address")
    app.state.repo.finish=broken
    app.state.repo.snapshot=broken
    records=events(await send(client,await conversation(client)))
    assert records[-1]["type"]=="error"
    assert records[-1]["code"]=="RESULT_PERSIST_FAILED"
    assert "private" not in records[-1]["message"]


async def test_cache_is_never_read_for_another_users_conversation(setup):
    from app.core.errors import AppError
    client,_,app=setup
    class ForbiddenCache:
        async def get(self,*args):
            pytest.fail("cache access before ownership check")
    app.state.memory.cache=ForbiddenCache()
    cid=await conversation(client)
    with pytest.raises(AppError) as caught:
        await app.state.memory.build("other",cid,"hello","run")
    assert caught.value.status==404


async def test_observation_logs_are_useful_without_message_content(setup,caplog):
    import logging
    client,_,_=setup
    cid=await conversation(client)
    with caplog.at_level(logging.INFO,logger="app"):
        response=await send(client,cid,text="private-sentinel-123456")
    assert events(response)[-1]["type"]=="done"
    assert "private-sentinel" not in caplog.text
    for field in ("first_text_ms=","status=completed","counter=utf8_bytes","estimated=True","request_id="):
        assert field in caplog.text


@pytest.mark.parametrize("code,retryable",[("MODEL_AUTH_ERROR",False),("MODEL_REQUEST_REJECTED",False),
    ("MODEL_RATE_LIMITED",True)])
async def test_model_error_event_and_persisted_error_agree(setup,code,retryable):
    from app.core.errors import AppError
    client,model,app=setup
    async def failure(messages):
        yield ModelChunk(content="部分回答")
        raise AppError(code,"脱敏错误",503)
    model.stream=failure
    records=events(await send(client,await conversation(client)))
    assert records[-1]["type"]=="error"
    assert records[-1]["code"]==code and records[-1]["retryable"] is retryable
    snapshot=await app.state.repo.snapshot("demo-user",records[0]["run_id"])
    assert snapshot["status"]=="failed" and snapshot["error_code"]==code
    assert snapshot["assistant_message"]["content"]=="部分回答"


async def test_oversized_summary_does_not_advance_coverage(setup):
    client,model,app=setup
    async def large(messages):
        return "中"*200
    model.summarize=large
    cid=await conversation(client)
    for i in range(7):
        assert "event: done" in (await send(client,cid,text=f"turn-{i}")).text
    assert (await app.state.repo.state("demo-user",cid))["summary_through_seq"]==0
