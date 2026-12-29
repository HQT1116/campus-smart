"""Read-only intent classification and deterministic agent target selection."""
import asyncio
import logging
import json
from time import monotonic

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.adapters.intent import IntentClassifier, classification_messages
from app.services.intent_matchers import knowledge_request_evidence
from app.services.intent_context import routing_context
from app.adapters.tokens import Utf8TokenCounter
from app.core.errors import AppError, current_request_id
from app.schemas.intent import IntentClassification, IntentRoute, IntentScores, TARGET_AGENTS

log = logging.getLogger(__name__)
SIMPLE_EXPRESSIONS = frozenset(('你好', '您好', '谢谢', '感谢', '再见', 'hello', 'hi', 'thanks', 'thank you', 'bye', 'goodbye'))
CLARIFICATION = '请说明你要查询的具体事项，或分别列出需要办理的任务。'


class IntentRoutingService:
    def __init__(self, repo, classifier: IntentClassifier | None, settings, *,
                 semantic_matcher=None, keyword_matcher=None, catalog_provider=None):
        self.repo, self.classifier, self.settings = repo, classifier, settings
        self.semantic_matcher = semantic_matcher
        self.keyword_matcher = keyword_matcher
        self.catalog_provider = catalog_provider
        self.counter = Utf8TokenCounter()

    def _fallback_matchers(self):
        # Semantic matching is optional.  The default application wires it only
        # when an embedding endpoint is configured; tests can inject a stub.
        return self.semantic_matcher, self.keyword_matcher

    def classification_messages(self, text, history, summary):
        return classification_messages(text,history,summary,academic=self.settings.academic_enabled)

    def _messages(self, text, state, rows):
        budget = min(self.settings.intent_input_max_tokens, self.settings.input_budget,
                     self.settings.llm_context_window - 256 - self.settings.chat_token_reserve)
        messages = self.classification_messages(text, [], '')
        if self.counter.count_messages(messages) > budget:
            raise AppError('INPUT_TOO_LONG', '当前问题与分类上下文超过路由输入预算。')
        turns = []
        if state.get('memory_policy')=='three_level_v1':
            turns=[[{'role':r['role'],'content':r['content']}] for r in rows]
        for first, second in zip(rows, rows[1:]):
            if state.get('memory_policy')=='three_level_v1': break
            if first['role'] == 'user' and second['role'] == 'assistant' and first['run_id'] == second['run_id']:
                turns.append([{'role': r['role'], 'content': r['content']} for r in (first, second)])
        history = []
        for turn in reversed(turns[-8:] if state.get('memory_policy')=='three_level_v1' else turns[-4:]):
            trial = self.classification_messages(text, turn + history, '')
            if self.counter.count_messages(trial) > budget:
                break
            history = turn + history
        messages = self.classification_messages(text, history, '')
        if state['summary_text']:
            trial = self.classification_messages(text, history, state['summary_text'])
            if self.counter.count_messages(trial) <= budget:
                messages = trial
        return messages

    async def route(self, user: str, cid: str, text: str) -> IntentRoute:
        Classification,Scores,Route,targets=IntentClassification,IntentScores,IntentRoute,TARGET_AGENTS
        if self.settings.academic_enabled:
            from app.schemas.intent_v2 import IntentClassificationV2,IntentScoresV2,IntentRouteV2,TARGET_AGENTS as targets
            Classification,Scores,Route=IntentClassificationV2,IntentScoresV2,IntentRouteV2
        started = monotonic()
        route_type, source, error_type = 'failed', 'none', 'none'
        selected = []
        try:
            if not self.settings.intent_enabled:
                raise AppError('INTENT_NOT_CONFIGURED', '意图路由尚未启用。', 503)
            text = text.strip()
            if not text or len(text) > 8000:
                raise AppError('VALIDATION_ERROR', '消息必须为非空文本且不超过 8000 字符。')
            async with asyncio.timeout(self.settings.intent_timeout_seconds) as routing_timeout:
                state = await self.repo.state(user, cid)
                # Authorization always precedes the prefilter and external calls.
                if text.casefold().rstrip('。.!！?？～~') in SIMPLE_EXPRESSIONS:
                    classification = Classification(
                        scores=Scores(general=1, knowledge=0, venue=0, billing=0,**({'academic':0} if self.settings.academic_enabled else {})), needs_clarification=False)
                    source = 'prefilter'
                else:
                    history_reader = getattr(self.repo, 'routing_history', None)
                    rows = (await history_reader(user, cid, limit=8) if history_reader else
                            await self.repo.completed(user, cid, state['summary_through_seq'], limit=8))
                    focus = routing_context(text, rows)
                    messages = self._messages(text, state, rows)
                    semantic, keyword = self._fallback_matchers()
                    if semantic is None and keyword is None:
                        if self.classifier is None:
                            raise AppError('LLM_NOT_CONFIGURED', '请先配置意图分类使用的模型。', 503)
                        try:
                            raw = await self.classifier.classify_intent(messages)
                            classification = Classification.model_validate(raw.model_dump() if hasattr(raw, 'model_dump') else raw)
                        except (ValidationError, ValueError, TypeError):
                            raise AppError('INTENT_RESPONSE_INVALID', '意图分类结果格式无效。', 503) from None
                        except (AppError, TimeoutError):
                            raise
                        except Exception:
                            raise AppError('INTENT_UNAVAILABLE', '意图分类服务暂时不可用。', 503) from None
                        source = 'llm'
                        selected = [name for name, value in classification.scores.model_dump().items()
                                    if value >= self.settings.intent_min_confidence]
                        if classification.needs_clarification or not selected:
                            selected, route_type = [], 'clarification'
                            reason = 'ambiguous_intent' if classification.needs_clarification else 'low_confidence'
                        else:
                            route_type = 'single_agent' if len(selected) == 1 else 'multi_agent'
                            reason = 'single_intent' if len(selected) == 1 else 'multiple_intents'
                        return Route(route_type=route_type, intents=selected,
                            target_agents=[targets[name] for name in selected], scores=classification.scores,
                            reason_code=reason, clarification_question=CLARIFICATION if route_type == 'clarification' else None,
                            source='llm',
                            elapsed_ms=int((monotonic()-started)*1000), context_version=state['context_version'])
                    async def llm_branch():
                        if self.classifier is None:
                            raise AppError('LLM_NOT_CONFIGURED', '请先配置意图分类使用的模型。', 503)
                        enriched, catalog = messages, []
                        if self.catalog_provider is not None:
                            try:
                                async with asyncio.timeout(min(.3, self.settings.intent_timeout_seconds / 5)):
                                    catalog = await self.catalog_provider()
                            except Exception:
                                pass
                        if catalog or focus.focus:
                            payload = json.loads(messages[-1]['content'])
                            payload.update(conversation_focus=focus.focus, published_documents=catalog[:20])
                            trial = [messages[0], {'role':'user','content':json.dumps(payload, ensure_ascii=False)}]
                            if self.counter.count_messages(trial) <= min(self.settings.intent_input_max_tokens, self.settings.input_budget):
                                enriched = trial
                        async with asyncio.timeout(self.settings.intent_llm_timeout_seconds):
                            raw = await self.classifier.classify_intent(enriched)
                        return Classification.model_validate(raw.model_dump() if hasattr(raw, 'model_dump') else raw)

                    async def semantic_branch():
                        if semantic is None:
                            raise AppError('SEMANTIC_MATCHER_NOT_CONFIGURED', '意图语义匹配服务未配置。', 503)
                        async with asyncio.timeout(self.settings.intent_semantic_timeout_seconds):
                            raw = await semantic.classify(focus.matching_text)
                        if raw is None: return None
                        return Classification.model_validate(raw.model_dump() if hasattr(raw, 'model_dump') else raw)

                    async def keyword_branch():
                        if keyword is None:
                            raise AppError('KEYWORD_MATCHER_NOT_CONFIGURED', '意图关键词匹配服务未配置。', 503)
                        raw = await keyword.classify(focus.matching_text)
                        if raw is None: return None
                        return Classification.model_validate(raw.model_dump() if hasattr(raw, 'model_dump') else raw)

                    tasks = [asyncio.create_task(branch()) for branch in (llm_branch, semantic_branch, keyword_branch)]
                    try:
                        # After authorization/context reads, the collector owns
                        # the deadline. A simultaneous outer timer must not
                        # discard completed branches while cancelling peers.
                        routing_timeout.reschedule(None)
                        remaining = self.settings.intent_timeout_seconds - (monotonic() - started)
                        _, pending = await asyncio.wait(tasks, timeout=max(0, remaining - min(.1, remaining * .5)))
                        for task in pending:
                            task.cancel()
                        branches = await asyncio.gather(*tasks, return_exceptions=True)
                    finally:
                        for task in tasks:
                            if not task.done(): task.cancel()
                        await asyncio.gather(*tasks, return_exceptions=True)
                    usable = [item for item in branches if isinstance(item, Classification)]
                    outcomes=[('matched' if isinstance(item,Classification) else 'unmatched' if item is None else
                        item.code if isinstance(item,AppError) else type(item).__name__) for item in branches]
                    log.info('intent_branches llm=%s semantic=%s keyword=%s',*outcomes)
                    if not usable:
                        # No classifier can safely choose a specialist.  A
                        # multi-agent handoff is safer than pretending the
                        # request is an ordinary chat.
                        source = 'fallback'
                        scores = Scores(**{name: 1.0 for name in Scores.model_fields})
                        return Route(route_type='multi_agent', intents=list(Scores.model_fields),
                            target_agents=[targets[name] for name in Scores.model_fields], scores=scores,
                            reason_code='multiple_intents', clarification_question=None, source='fallback',
                            elapsed_ms=int((monotonic()-started)*1000), context_version=state['context_version'])
                    source = 'fusion'
                    # Weight the model slightly higher when it is available,
                    # while renormalizing the remaining branches after a
                    # failure. This keeps all three branches parallel and makes
                    # semantic/keyword results useful as a real fallback.
                    names = list(Scores.model_fields)
                    weights = (0.75, 0.15, 0.10)
                    available = [(item, weights[index]) for index, item in enumerate(branches) if isinstance(item, Classification)]
                    total_weight = sum(weight for _, weight in available)
                    fused = {name: sum(float(item.scores.model_dump()[name]) * weight for item, weight in available) / total_weight
                             for name in names}
                    # Preserve an explicit lookup request only when the
                    # keyword branch succeeded. Do not promote unrelated
                    # domains or discard an independent generic task.
                    keyword_result = branches[2] if len(branches) > 2 and isinstance(branches[2], Classification) else None
                    if keyword_result is not None:
                        evidence = knowledge_request_evidence(focus.matching_text)
                        if evidence.requested and keyword_result.scores.knowledge >= self.settings.intent_min_confidence:
                            fused['knowledge'] = max(fused['knowledge'], keyword_result.scores.knowledge)
                            if not evidence.independent_general:
                                fused['general'] = min(fused['general'], self.settings.intent_min_confidence - 0.01)
                    clarification = any(bool(item.needs_clarification) for item in usable)
                    classification = Classification(scores=Scores(**fused), needs_clarification=clarification)
                selected = [name for name, value in classification.scores.model_dump().items()
                            if value >= self.settings.intent_min_confidence]
                if classification.needs_clarification or not selected:
                    selected, route_type = [], 'clarification'
                    reason = 'ambiguous_intent' if classification.needs_clarification else 'low_confidence'
                else:
                    route_type = 'single_agent' if len(selected) == 1 else 'multi_agent'
                    reason = 'simple_expression' if source == 'prefilter' else 'single_intent' if len(selected) == 1 else 'multiple_intents'
                return Route(
                    route_type=route_type, intents=selected, target_agents=[targets[name] for name in selected],
                    scores=classification.scores, reason_code=reason, source=source,
                    clarification_question=CLARIFICATION if route_type == 'clarification' else None,
                    elapsed_ms=int((monotonic()-started)*1000), context_version=state['context_version'])
        except TimeoutError:
            error_type = 'INTENT_TIMEOUT'
            raise AppError('INTENT_TIMEOUT', '意图路由超时，请稍后重试。', 503) from None
        except AppError as exc:
            error_type = exc.code
            raise
        except asyncio.CancelledError:
            error_type = 'cancelled'
            raise
        except SQLAlchemyError as exc:
            error_type = type(exc).__name__
            raise
        finally:
            log.info('intent_route request_id=%s conversation_id=%s route_type=%s source=%s intents=%s targets=%s elapsed_ms=%d input_bytes=%d error_type=%s',
                     current_request_id.get(), cid, route_type, source, ','.join(selected),
                     ','.join(targets[name] for name in selected), int((monotonic()-started)*1000),
                     len(text.encode('utf-8')), error_type)
