"""Read-only intent classification and deterministic agent target selection."""
import asyncio
import logging
from time import monotonic

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.adapters.intent import IntentClassifier, classification_messages
from app.adapters.tokens import Utf8TokenCounter
from app.core.errors import AppError, current_request_id
from app.schemas.intent import IntentClassification, IntentRoute, IntentScores, TARGET_AGENTS

log = logging.getLogger(__name__)
SIMPLE_EXPRESSIONS = frozenset(('你好', '您好', '谢谢', '感谢', '再见', 'hello', 'hi', 'thanks', 'thank you', 'bye', 'goodbye'))
CLARIFICATION = '请说明你要查询的具体事项，或分别列出需要办理的任务。'


class IntentRoutingService:
    def __init__(self, repo, classifier: IntentClassifier | None, settings):
        self.repo, self.classifier, self.settings = repo, classifier, settings
        self.counter = Utf8TokenCounter()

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
            async with asyncio.timeout(self.settings.intent_timeout_seconds):
                state = await self.repo.state(user, cid)
                # Authorization always precedes the prefilter and external calls.
                if text.casefold().rstrip('。.!！?？～~') in SIMPLE_EXPRESSIONS:
                    classification = Classification(
                        scores=Scores(general=1, knowledge=0, venue=0, billing=0,**({'academic':0} if self.settings.academic_enabled else {})), needs_clarification=False)
                    source = 'prefilter'
                else:
                    source = 'llm'
                    if self.classifier is None:
                        raise AppError('LLM_NOT_CONFIGURED', '请先配置意图分类使用的模型。', 503)
                    rows = await self.repo.completed(user, cid, state['summary_through_seq'], limit=8)
                    messages = self._messages(text, state, rows)
                    try:
                        raw = await self.classifier.classify_intent(messages)
                        # Validate even injected adapters rather than trusting their return type.
                        classification = Classification.model_validate(raw.model_dump() if hasattr(raw,'model_dump') else raw)
                    except (ValidationError, ValueError, TypeError):
                        raise AppError('INTENT_RESPONSE_INVALID', '意图分类结果格式无效。', 503) from None
                    except (AppError, TimeoutError):
                        raise
                    except Exception:
                        raise AppError('INTENT_UNAVAILABLE', '意图分类服务暂时不可用。', 503) from None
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
