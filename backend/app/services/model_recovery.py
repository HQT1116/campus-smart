"""Retry answer streams only before visible text, under the parent budget."""
import asyncio
import random
from dataclasses import replace
from time import monotonic

from app.core.errors import AppError
from app.services.run_budget import current_budget

TRANSIENT = frozenset(('MODEL_TIMEOUT', 'MODEL_CONNECTION_ERROR', 'MODEL_RATE_LIMITED',
    'MODEL_UNAVAILABLE', 'MODEL_STREAM_INCOMPLETE'))


async def resilient_stream(model, messages, settings, *, deadline=None):
    budget = current_budget.get()
    deadline = min(deadline or monotonic()+settings.chat_total_timeout_seconds,
                   budget.deadline if budget else float('inf'))
    emitted = False
    for attempt in range(2):
        if deadline-monotonic() <= .05:
            raise AppError('MODEL_TIMEOUT', '回答阶段剩余时间不足，请稍后重试。', 503)
        source = model.stream(messages)
        pending_model, pending_usage, ended = None, None, False
        try:
            while True:
                try:
                    # A transport may pull each delta in a different task.
                    # Never leave a task-bound timeout open across yield.
                    async with asyncio.timeout(max(.001, deadline-monotonic())):
                        chunk = await anext(source)
                except StopAsyncIteration:
                    break
                if not emitted:
                    if not chunk.content:
                        pending_model = chunk.model or pending_model
                        pending_usage = chunk.usage or pending_usage
                        ended = ended or bool(chunk.finish_reason)
                        continue
                    if ended:
                        raise AppError('MODEL_PROTOCOL_ERROR', '模型返回了无效的流状态。', 503)
                    chunk = replace(chunk, model=chunk.model or pending_model, usage=chunk.usage or pending_usage)
                emitted = emitted or bool(chunk.content)
                yield chunk
            if not emitted:
                raise AppError('MODEL_STREAM_INCOMPLETE', '模型没有返回回答。', 503)
            return
        except (AppError, TimeoutError) as error:
            exc = error if isinstance(error, AppError) else AppError('MODEL_TIMEOUT', '模型响应超时。', 503)
            if emitted or exc.code not in TRANSIENT:
                raise exc from None
            if attempt == 1:
                raise AppError(exc.code, '回答生成重试后仍失败：'+exc.message, exc.status) from None
            delay = settings.tool_retry_backoff_seconds * (2**attempt) * random.uniform(.8, 1.2)
            if deadline-monotonic() <= delay+.1:
                raise exc from None
            # OpenAIModel reserves a model request for each physical call;
            # the shared parent budget also bounds this second attempt.
            if delay: await asyncio.sleep(delay)
        finally:
            if hasattr(source, 'aclose'): await source.aclose()
