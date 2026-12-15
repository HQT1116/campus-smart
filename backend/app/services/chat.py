import asyncio
import contextlib
import json
import logging
import re
from time import monotonic

from app.core.errors import AppError, current_request_id

log = logging.getLogger(__name__)


class ChatService:
    def __init__(self, repo, memory, model, settings, rag=None, agent=None):
        self.repo, self.memory, self.model, self.settings = repo, memory, model, settings
        self.tasks = set()
        self.rag = rag
        self.agent = agent

    async def accept(self, user, cid, key, text, answer_mode="chat"):
        if self.model is None:
            raise AppError("LLM_NOT_CONFIGURED", "请先填写 LLM_BASE_URL、LLM_API_KEY 和 LLM_MODEL。", 503)
        if answer_mode == "knowledge" and self.rag is None:
            raise AppError("RAG_NOT_CONFIGURED", "校园资料服务尚未配置。", 503)
        if answer_mode == 'tools' and (not self.settings.agent_enabled or self.agent is None):
            raise AppError('AGENT_NOT_CONFIGURED', '校园服务查询尚未启用。', 503)
        self.memory.validate_input(text, answer_mode)
        return await self.repo.accept(user, cid, key, text, answer_mode)

    @staticmethod
    def _done(ids, usage, metadata):
        result = {"message_id":ids["assistant_message_id"], "status":"completed", "usage":usage}
        if metadata:
            result.update(answer_status=metadata["answer_status"], cited_source_ids=metadata["cited_source_ids"])
        return result

    async def _refresh(self, user, cid, rid):
        try:
            await self.memory.refresh(user, cid)
        except Exception as exc:
            log.info("memory_refresh_failed run_id=%s error_type=%s", rid, type(exc).__name__)

    async def _failure(self, user, ids, text, status, code, message):
        # A connection failure during COMMIT can be ambiguous: inspect first.
        async with asyncio.timeout(5):
            snapshot = await self.repo.snapshot(user, ids["run_id"])
            if snapshot["status"] == "completed":
                return snapshot
            if snapshot["status"] not in ("pending", "running"):
                return snapshot
            await self.repo.finish(user, ids["conversation_id"], ids["run_id"], text, status,
                                   code=code, message=message, model=self.settings.llm_model)
            return None

    async def _produce(self, user, ids, text, queue):
        partial, saved, last_save, usage, model = "", 0, monotonic(), None, self.settings.llm_model
        cid, rid = ids["conversation_id"], ids["run_id"]
        started = monotonic()
        persisting = False
        terminal = "unknown"
        first_text = None
        metadata = None
        try:
            async with asyncio.timeout(self.settings.chat_total_timeout_seconds):
                await self.repo.start(user, cid, rid)
                if ids.get("answer_mode") == "knowledge":
                    if self.settings.rag_rewrite_enabled:
                        history = await self.memory.retrieval_history(user, cid)
                        retrieval = await self.rag.retrieve(text, history=history)
                    else:
                        retrieval = await self.rag.retrieve(text)
                    if hasattr(retrieval, "model_dump"):
                        retrieval = retrieval.model_dump()
                    messages, sources = await self.memory.build_knowledge(user, cid, text, rid, retrieval["items"])
                    metadata = {"schema_version":1,"answer_mode":"knowledge",
                        "answer_status":"pending","knowledge_base_revision":retrieval["revision"],
                        "sources":sources,"cited_source_ids":[]}
                    if retrieval.get('degraded_steps'):
                        metadata['degraded_steps'] = retrieval['degraded_steps']
                    await self.repo.save_metadata(user, cid, rid, metadata)
                    await queue.put(("retrieval_result",{"status":"matched" if sources else "no_evidence",
                        "knowledge_base_revision":retrieval["revision"], "sources":sources,
                        "degraded_steps":retrieval.get("degraded_steps",[]),
                        **({'needs_clarification': True} if retrieval.get('needs_clarification') else {})}))
                    if not sources:
                        partial = "现有校园资料不足以回答这个问题，请补充具体信息或查阅学校官方资料。"
                        if retrieval.get('needs_clarification'):
                            partial = '请补充具体的场所、事项或时间，以便我检索对应的校园资料。'
                        metadata = {**metadata,"answer_status":"insufficient_evidence"}
                        await queue.put(("message_delta",{"message_id":ids["assistant_message_id"],"content":partial}))
                        persisting = True
                        await self.repo.finish(user,cid,rid,partial,"completed",metadata=metadata)
                        terminal = "completed"
                        await self._refresh(user,cid,rid)
                        await queue.put(("done",self._done(ids,None,metadata)))
                        return
                elif ids.get('answer_mode') == 'tools':
                    messages = await self.memory.build(user, cid, text, rid, tools=True)
                else:
                    messages = await self.memory.build(user, cid, text, rid)
                finish = None
                async def emit(kind, payload):
                    await queue.put((kind, payload))
                source = self.agent.stream(user, ids, messages, emit) if ids.get('answer_mode') == 'tools' else self.model.stream(messages)
                pending = None
                try:
                    pending = asyncio.create_task(anext(source))
                    while True:
                        delay = max(0, self.settings.checkpoint_interval_seconds-(monotonic()-last_save)) if len(partial)>saved else None
                        ready, _ = await asyncio.wait({pending}, timeout=delay)
                        if not ready:
                            await self.repo.checkpoint(user, cid, rid, partial)
                            saved, last_save = len(partial), monotonic()
                            continue
                        try:
                            chunk = pending.result()
                        except StopAsyncIteration:
                            break
                        pending = None
                        if chunk.model:
                            model = chunk.model
                        if chunk.usage:
                            usage = chunk.usage
                        if chunk.content:
                            if first_text is None:
                                first_text = monotonic()-started
                            if finish:
                                raise AppError("MODEL_PROTOCOL_ERROR", "模型返回了无效的流状态。")
                            partial += chunk.content
                            if len(partial.encode("utf-8")) > self.settings.chat_output_max_tokens*32:
                                raise AppError("OUTPUT_LIMIT_REACHED", "回答超过输出限制，请缩小问题范围。")
                            if len(partial)-saved >= self.settings.checkpoint_characters or monotonic()-last_save >= self.settings.checkpoint_interval_seconds:
                                await self.repo.checkpoint(user, cid, rid, partial)
                                saved, last_save = len(partial), monotonic()
                            await queue.put(("message_delta", {"message_id":ids["assistant_message_id"], "content":chunk.content}))
                        if chunk.finish_reason:
                            finish = chunk.finish_reason
                        pending = asyncio.create_task(anext(source))
                finally:
                    if pending is not None:
                        pending.cancel()
                        await asyncio.gather(pending, return_exceptions=True)
                    if hasattr(source, "aclose"):
                        await source.aclose()
                if finish == "length":
                    raise AppError("OUTPUT_LIMIT_REACHED", "回答因长度限制被截断，请缩小问题范围。")
                if finish != "stop" or not partial.strip():
                    raise AppError("MODEL_STREAM_INCOMPLETE", "模型连接提前结束或没有返回完整回答。")
                if metadata is not None:
                    cited = list(dict.fromkeys(re.findall(r"\[(S[0-9]+)\]",partial)))
                    valid = {s["source_id"] for s in metadata["sources"]}
                    if not cited or not set(cited) <= valid:
                        raise AppError("RAG_CITATION_INVALID","回答来源未通过校验，请核对参考资料后重新提问。",503)
                    metadata = {**metadata,"answer_status":"answered","cited_source_ids":cited}
                persisting = True
                kwargs = {"metadata":metadata} if metadata is not None else {}
                await self.repo.finish(user, cid, rid, partial, "completed", usage=usage, model=model, **kwargs)
                terminal = "completed"
                await self._refresh(user,cid,rid)
                await queue.put(("done", self._done(ids,usage,metadata)))
        except asyncio.CancelledError:
            terminal = "interrupted" if terminal != "completed" else terminal
            cleanup = asyncio.create_task(self._failure(user, ids, partial, "interrupted", "CLIENT_DISCONNECTED", "生成已停止。"))
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await asyncio.shield(cleanup)
            raise
        except Exception as exc:
            if persisting:
                code, message = "RESULT_PERSIST_FAILED", "回答保存状态待确认，请刷新查询运行状态。"
            elif isinstance(exc, AppError):
                code, message = exc.code, exc.message
            elif isinstance(exc, TimeoutError) or "Timeout" in type(exc).__name__:
                code, message = "MODEL_TIMEOUT", "模型响应超时，请稍后重新发送。"
            else:
                code, message = "CHAT_DEPENDENCY_ERROR", "模型或存储暂时不可用，请稍后查看运行状态。"
            recovered = None
            try:
                recovered = await self._failure(user, ids, partial, "failed", code, message)
            except Exception:
                code, message = "RESULT_PERSIST_FAILED", "回答保存状态待确认，请刷新查询运行状态。"
            if recovered and recovered["status"] == "completed":
                terminal = "completed"
                await queue.put(("done", self._done(ids,recovered["usage"],recovered["assistant_message"].get("metadata"))))
            else:
                terminal = recovered["status"] if recovered else "failed"
                await queue.put(("error", {"code":code, "message":message,
                    "retryable":code not in ("MODEL_AUTH_ERROR", "MODEL_REQUEST_REJECTED", "EMBEDDING_AUTH_ERROR",
                        "EMBEDDING_REQUEST_REJECTED","EMBEDDING_INPUT_INVALID",
                        "EMBEDDING_RESPONSE_INVALID","EMBEDDING_PROFILE_MISMATCH","RAG_CITATION_INVALID",
                        'MODEL_TOOL_RESPONSE_INVALID','TOOL_NOT_ALLOWED','TOOL_ARGUMENTS_INVALID',
                        'AGENT_STEP_LIMIT','AGENT_TOOL_LIMIT','AGENT_CONTEXT_LIMIT')}))
            log.info("chat_failure run_id=%s error_type=%s code=%s", rid, type(exc).__name__, code)
        finally:
            safe_usage = {k:v for k,v in (usage or {}).items() if k in ("prompt_tokens","completion_tokens","total_tokens") and isinstance(v,int)}
            log.info("chat_finished request_id=%s run_id=%s conversation_id=%s elapsed_ms=%d first_text_ms=%s status=%s usage=%s",
                     current_request_id.get(), rid, cid, (monotonic()-started)*1000,
                     round(first_text*1000) if first_text is not None else None, terminal, safe_usage)

    async def events(self, user, ids, text, request_id):
        sequence = 0

        def frame(kind, payload):
            nonlocal sequence
            sequence += 1
            event = {"type":kind, "request_id":request_id, "run_id":ids["run_id"],
                     "conversation_id":ids["conversation_id"], "event_seq":sequence, **payload}
            return f"id: {ids['run_id']}:{sequence}\nevent: {kind}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"

        queue = asyncio.Queue(maxsize=32)
        task = asyncio.create_task(self._produce(user, ids, text, queue))
        self.tasks.add(task)
        try:
            yield frame("accepted", {"user_message_id":ids["user_message_id"], "assistant_message_id":ids["assistant_message_id"]})
            while True:
                try:
                    kind, payload = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield frame(kind, payload)
                if kind in ("done", "error"):
                    break
        finally:
            if not task.done():
                task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
            if task.cancelled():
                # A task cancelled before its coroutine starts cannot run its own finally block.
                with contextlib.suppress(Exception, asyncio.CancelledError):
                    await asyncio.shield(self._failure(user, ids, "", "interrupted", "CLIENT_DISCONNECTED", "生成已停止。"))
            self.tasks.discard(task)

    async def close(self):
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
