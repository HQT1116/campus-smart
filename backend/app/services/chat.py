import asyncio
import contextlib
import json
import logging
from time import monotonic

from app.core.errors import AppError, current_request_id
from app.schemas.agent import (AgentContext, AutoMessageMetadata, RoutingSummary,
    ExecutionSummary, KnowledgeMetadata, EFFECTIVE_MODES, TextDelta)
from app.services.agents.general import GeneralAgent
from app.services.agents.knowledge import KnowledgeAgent
from app.services.agents.answer import answer_events

log = logging.getLogger(__name__)


def stored_metadata(value):
    if not value or not value.get('routing') or value['routing'].get('schema_version')!=2: return value
    if 'execution_kind' in value: return value
    from app.schemas.chat_metadata_v5 import SingleMetadata,wrap_loop,wrap_parallel
    if value.get('strategy')=='planner_loop': return wrap_loop(value)
    if 'orchestration' in value: return wrap_parallel(value)
    return SingleMetadata(routing=value['routing'],state=dict(agent_id=value['execution']['agent_id'],
        answer_status=value['answer_status'],execution=value['execution'],knowledge=value.get('knowledge'),
        academic=value.get('academic'),preview_ids=value['preview_ids'])).model_dump()


class ChatService:
    def __init__(self, repo, memory, model, settings, rag=None, agent=None, *, intent=None, dispatcher=None, orchestrator=None, planner_loop=None, compaction=None,profiles=None):
        self.repo, self.memory, self.model, self.settings = repo, memory, model, settings
        self.tasks = set()
        self.rag = rag
        self.agent = agent
        self.intent, self.dispatcher = intent, dispatcher
        self.orchestrator=orchestrator
        self.planner_loop=planner_loop
        self.compaction=compaction
        self.profiles=profiles

    async def accept(self, user, cid, key, text, answer_mode="chat"):
        if self.model is None:
            raise AppError("LLM_NOT_CONFIGURED", "请先填写 LLM_BASE_URL、LLM_API_KEY 和 LLM_MODEL。", 503)
        if answer_mode == "knowledge" and self.rag is None:
            raise AppError("RAG_NOT_CONFIGURED", "校园资料服务尚未配置。", 503)
        if answer_mode == 'tools' and (not self.settings.agent_enabled or self.agent is None):
            raise AppError('AGENT_NOT_CONFIGURED', '校园服务查询尚未启用。', 503)
        if answer_mode == 'auto' and (not self.settings.intent_enabled or self.intent is None):
            raise AppError('INTENT_NOT_CONFIGURED', '意图路由尚未启用。', 503)
        self.memory.validate_input(text, answer_mode)
        return await self.repo.accept(user, cid, key, text, answer_mode)

    @staticmethod
    def _done(ids, usage, metadata):
        metadata=stored_metadata(metadata)
        result = {"message_id":ids["assistant_message_id"], "status":"completed", "usage":usage}
        if metadata and metadata.get('schema_version')==5:
            from app.schemas.planner_public import public_metadata
            result.update(metadata_schema_version=5,metadata=public_metadata(metadata))
        elif metadata and metadata.get('schema_version')==4:
            from app.schemas.planner_public import public_metadata
            result.update(metadata_schema_version=4,metadata=public_metadata(metadata))
        elif metadata and metadata.get('schema_version')==3:
            result.update(metadata_schema_version=3,answer_status=metadata['answer_status'],
                orchestration=metadata['orchestration'],preview_ids=metadata['preview_ids'])
        elif metadata and metadata.get('answer_mode') == 'auto':
            result.update(answer_status=metadata['answer_status'], execution=metadata['execution'], preview_ids=metadata['preview_ids'])
            if metadata.get('knowledge'):
                result['cited_source_ids'] = metadata['knowledge']['cited_source_ids']
        elif metadata:
            result.update(answer_status=metadata["answer_status"], cited_source_ids=metadata["cited_source_ids"])
        return result

    async def _refresh(self, user, cid, rid):
        try:
            await self.memory.refresh(user, cid)
        except Exception as exc:
            log.info("memory_refresh_failed run_id=%s error_type=%s", rid, type(exc).__name__)

    async def _maintain(self,context,*,reserve_final=False):
        for service in (self.compaction,self.profiles if not reserve_final else None):
            if service is None: continue
            try:
                remaining=context.deadline-monotonic()
                if remaining>1:
                    async with asyncio.timeout(min(remaining-.1,self.settings.memory_compaction_timeout_seconds)):
                        if service is self.compaction: await service.process_one(context,reserve_final=reserve_final)
                        else: await service.process_one(context)
            except asyncio.CancelledError: raise
            except Exception as exc:
                log.info('memory_maintenance_deferred run_id=%s error_type=%s',context.run_id,type(exc).__name__)

    async def _failure(self, user, ids, text, status, code, message, metadata=None, execution_elapsed_ms=None):
        metadata=stored_metadata(metadata)
        # A connection failure during COMMIT can be ambiguous: inspect first.
        async with asyncio.timeout(5):
            snapshot = await self.repo.snapshot(user, ids["run_id"])
            if snapshot["status"] == "completed":
                return snapshot
            if snapshot["status"] not in ("pending", "running"):
                return snapshot
            await self.repo.finish(user, ids["conversation_id"], ids["run_id"], text, status,
                                   code=code, message=message, model=self.settings.llm_model, metadata=metadata,
                                   execution_elapsed_ms=execution_elapsed_ms)
            return None

    async def _explicit(self, mode, context, emit):
        if mode == 'knowledge':
            source = KnowledgeAgent(self.memory, self.rag, self.model, self.settings).stream(context)
        elif mode == 'tools':
            messages = await self.memory.build(context.user_id, context.conversation_id, context.message, context.run_id, tools=True)
            messages=await self.memory.recall_messages(context,'tools_agent',messages)
            source = answer_events(self.agent.stream(context.user_id, context.ids(), messages, emit), 'venue_agent', self.settings)
        else:
            source = GeneralAgent(self.memory, self.model, self.settings).stream(context)
        try:
            async for event in source:
                yield event
        finally:
            await source.aclose()

    async def _prompt(self, text):
        yield TextDelta(content=text)

    async def _produce(self, user, ids, text, queue):
        partial, saved, last_save, usage, model = "", 0, monotonic(), None, self.settings.llm_model
        cid, rid = ids["conversation_id"], ids["run_id"]
        started = monotonic()
        persisting = False
        terminal = "unknown"
        first_text = None
        metadata = None
        execution_started = None
        multi = None
        budget_token=None
        scoped_tokens=[]
        try:
            async with asyncio.timeout(self.settings.chat_total_timeout_seconds):
                await self.repo.start(user, cid, rid)
                mode = ids.get('answer_mode', 'chat')
                if self.settings.mcp_enabled or self.settings.three_level_memory_enabled or (mode=='auto' and self.settings.planner_loop_enabled):
                    from app.services.run_budget import current_budget,RunBudgetState
                    multi_budget=mode=='auto' and self.settings.multi_agent_enabled
                    budget_token=current_budget.set(RunBudgetState(self.settings.orchestration_max_llm_calls if multi_budget else 12,
                        self.settings.orchestration_max_tool_calls if multi_budget else 8,started+self.settings.chat_total_timeout_seconds))
                context = AgentContext(user_id=user, message=text, deadline=started+self.settings.chat_total_timeout_seconds,
                    **{k:ids[k] for k in ('conversation_id','run_id','user_message_id','assistant_message_id')})
                async def emit(kind, payload):
                    await queue.put((kind, payload))
                if self.settings.three_level_memory_enabled:
                    from app.services.run_budget import current_memory_context,current_memory_emit,current_prepared_memory
                    scoped_tokens=[(current_memory_context,current_memory_context.set(context)),(current_memory_emit,current_memory_emit.set(emit))]
                    await self._maintain(context,reserve_final=True)
                    prepared=await self.memory.prepare(user,cid,rid)
                    scoped_tokens.append((current_prepared_memory,current_prepared_memory.set((user,cid,rid,prepared))))
                if mode == 'auto':
                    metadata = AutoMessageMetadata().model_dump()
                    route = await self.intent.route(user, cid, text)
                    Summary,Execution,Modes=RoutingSummary,ExecutionSummary,EFFECTIVE_MODES
                    if route.schema_version==2:
                        from app.schemas.agent_v5 import RoutingSummary as Summary,ExecutionSummary as Execution,EFFECTIVE_MODES as Modes
                    metadata['routing'] = Summary.from_route(route).model_dump()
                    await self.repo.save_metadata(user, cid, rid, stored_metadata(metadata))
                    await queue.put(('routing_result', {'routing':metadata['routing']}))
                    # A complete routing outage is explicitly handed to the
                    # multi-agent orchestrator. The feature flag still gates
                    # ordinary multi-intent requests, but must not turn a
                    # three-branch failure into a misleading split prompt.
                    if route.route_type=='multi_agent' and (self.settings.multi_agent_enabled or route.source == 'fallback'):
                        selected=self.planner_loop if self.settings.planner_loop_enabled else self.orchestrator
                        multi=selected.new_run()
                        source=multi.stream(context,route)
                        try:
                            async for event in source:
                                if event.type=='message_delta':
                                    partial=event.payload['content']
                                    await self.repo.checkpoint(user,cid,rid,partial)
                                    await queue.put(('message_delta',{'message_id':ids['assistant_message_id'],'content':partial}))
                                else:
                                    await queue.put((event.type,event.payload))
                        finally:
                            await source.aclose()
                        metadata=stored_metadata(multi.metadata.model_dump())
                        persisting=True
                        await self.repo.finish(user,cid,rid,partial,'completed',usage=None,model=model,metadata=metadata)
                        terminal='completed'
                        await self._maintain(context)
                        await self._refresh(user,cid,rid)
                        await queue.put(('done',self._done(ids,None,metadata)))
                        return
                    if route.route_type == 'single_agent':
                        agent_id = route.target_agents[0]
                        effective = Modes[agent_id]
                        metadata['execution'] = Execution(agent_id=agent_id, effective_mode=effective).model_dump()
                        if effective == 'knowledge' and self.rag is None:
                            raise AppError('RAG_NOT_CONFIGURED', '校园资料服务尚未配置。', 503)
                        if effective == 'tools' and not self.settings.agent_enabled:
                            raise AppError('AGENT_NOT_CONFIGURED', '校园服务查询尚未启用。', 503)
                        self.dispatcher.registry.get(agent_id)
                        self.memory.validate_input(text, effective)
                        await self.repo.assert_live(user, cid, rid)
                        execution_started = monotonic()
                        metadata['execution']['status'] = 'running'
                        await self.repo.save_metadata(user, cid, rid, stored_metadata(metadata))
                        await queue.put(('agent_start', {'execution':metadata['execution'].copy()}))
                        source = self.dispatcher.stream(context, route)
                    else:
                        metadata['execution'] = Execution(status='skipped', elapsed_ms=0).model_dump()
                        metadata['answer_status'] = 'needs_split' if route.route_type == 'multi_agent' else 'needs_clarification'
                        source = self._prompt('这个问题包含多个事项。当前自动模式一次处理一个事项，请拆分后分别发送。'
                            if route.route_type == 'multi_agent' else route.clarification_question)
                else:
                    source = self._explicit(mode, context, emit)
                pending, result = None, None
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
                            event = pending.result()
                        except StopAsyncIteration:
                            break
                        pending = None
                        if event.kind == 'text_delta':
                            if first_text is None:
                                first_text = monotonic()-started
                            partial += event.content
                            if len(partial.encode('utf-8')) > self.settings.chat_output_max_tokens*32:
                                raise AppError('OUTPUT_LIMIT_REACHED', '回答超过输出限制，请缩小问题范围。')
                            if len(partial)-saved >= self.settings.checkpoint_characters or monotonic()-last_save >= self.settings.checkpoint_interval_seconds:
                                await self.repo.checkpoint(user, cid, rid, partial)
                                saved, last_save = len(partial), monotonic()
                            await queue.put(('message_delta', {'message_id':ids['assistant_message_id'], 'content':event.content}))
                        elif event.kind == 'retrieval_result':
                            knowledge = KnowledgeMetadata(knowledge_base_revision=event.knowledge_base_revision,
                                sources=event.sources, degraded_steps=event.degraded_steps).model_dump()
                            if mode == 'auto':
                                metadata['knowledge'] = knowledge
                            else:
                                metadata = knowledge
                            await self.repo.save_metadata(user, cid, rid, stored_metadata(metadata))
                            payload = event.model_dump(exclude={'kind','needs_clarification'})
                            if event.needs_clarification:
                                payload['needs_clarification'] = True
                            await queue.put(('retrieval_result',payload))
                        elif event.kind=='academic_result':
                            metadata['academic']=event.academic.model_dump()
                            await self.repo.save_metadata(user,cid,rid,stored_metadata(metadata))
                            await queue.put(('academic_result',{'academic':event.academic.model_dump()}))
                        elif event.kind in ('tool_start','tool_result'):
                            await queue.put((event.kind, event.activity.model_dump()))
                        else:
                            result = event.result
                            model, usage = result.model or model, result.usage
                        pending = asyncio.create_task(anext(source))
                finally:
                    if pending is not None:
                        pending.cancel()
                        await asyncio.gather(pending, return_exceptions=True)
                    await source.aclose()
                if mode == 'auto':
                    if result:
                        metadata.update(answer_status=result.answer_status, preview_ids=result.preview_ids)
                        metadata['execution'].update(status='completed', elapsed_ms=round((monotonic()-execution_started)*1000))
                    if metadata.get('knowledge'):
                        metadata['knowledge'].update(answer_status='answered' if result.answer_status == 'answered' else 'insufficient_evidence',
                            cited_source_ids=result.cited_source_ids)
                    if metadata.get('academic') and result:
                        metadata['academic']['cited_source_ids']=result.cited_source_ids
                    metadata = stored_metadata(metadata) if route.schema_version==2 else AutoMessageMetadata.model_validate(metadata).model_dump()
                elif metadata:
                    metadata.update(answer_status='answered' if result.answer_status == 'answered' else 'insufficient_evidence',
                                    cited_source_ids=result.cited_source_ids)
                persisting = True
                kwargs = {"metadata":metadata} if metadata is not None else {}
                await self.repo.finish(user, cid, rid, partial, "completed", usage=usage, model=model, **kwargs)
                terminal = "completed"
                await self._maintain(context)
                await self._refresh(user,cid,rid)
                await queue.put(("done", self._done(ids,usage,metadata)))
        except asyncio.CancelledError:
            if multi and multi.committed_metadata: metadata=multi.committed_metadata.model_dump()
            terminal = "interrupted" if terminal != "completed" else terminal
            cleanup = asyncio.create_task(self._failure(user, ids, partial, "interrupted", "CLIENT_DISCONNECTED", "生成已停止。", metadata,
                round((monotonic()-execution_started)*1000) if execution_started is not None else 0))
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await asyncio.shield(cleanup)
            raise
        except Exception as exc:
            if multi and multi.committed_metadata: metadata=multi.committed_metadata.model_dump()
            if persisting:
                code, message = "RESULT_PERSIST_FAILED", "回答保存状态待确认，请刷新查询运行状态。"
            elif isinstance(exc, AppError):
                code, message = exc.code, exc.message
                stage = ('问题识别' if code.startswith('INTENT_') else
                    '任务规划或复评' if code.startswith('PLANNER_') else
                    '资料检索或阅读' if code.startswith(('RAG_', 'KNOWLEDGE_', 'EMBEDDING_')) else
                    '回答生成' if code.startswith('MODEL_') else '本轮处理')
                message = stage + '失败：' + message
            elif isinstance(exc, TimeoutError) or "Timeout" in type(exc).__name__:
                code, message = ('CHAT_TIMEOUT' if multi else 'MODEL_TIMEOUT'), "本轮处理超时，请查看已保存结果后重新发送。"
            else:
                code, message = "CHAT_DEPENDENCY_ERROR", "模型或存储暂时不可用，请稍后查看运行状态。"
            recovered = None
            try:
                recovered = await self._failure(user, ids, partial, "failed", code, message, metadata,
                    round((monotonic()-execution_started)*1000) if execution_started is not None else 0)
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
                        'AGENT_STEP_LIMIT','AGENT_TOOL_LIMIT','AGENT_CONTEXT_LIMIT','AGENT_RESPONSE_INVALID',
                        'AGENT_TARGET_NOT_AVAILABLE','AGENT_DISPATCH_INVALID')}))
            log.info("chat_failure run_id=%s error_type=%s code=%s", rid, type(exc).__name__, code)
        finally:
            for variable,token in reversed(scoped_tokens): variable.reset(token)
            if budget_token is not None:
                from app.services.run_budget import current_budget
                current_budget.reset(budget_token)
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
