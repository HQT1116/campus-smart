"""Validate one model stream and translate it into the shared agent contract."""
from app.core.errors import AppError
from app.schemas.agent import TextDelta, CompletedEvent, AgentResult


async def answer_events(source, agent_id, settings, *, finalize=None):
    text, finish, model, usage = '', None, None, None
    try:
        async for chunk in source:
            if chunk.model:
                model = chunk.model
            if chunk.usage:
                usage = {key:value for key,value in chunk.usage.items()
                    if key in ('prompt_tokens','completion_tokens','total_tokens')
                    and type(value) is int and value >= 0}
            if chunk.content:
                if finish:
                    raise AppError('MODEL_PROTOCOL_ERROR', '模型返回了无效的流状态。', 503)
                text += chunk.content
                if len(text.encode('utf-8')) > settings.chat_output_max_tokens * 32:
                    raise AppError('OUTPUT_LIMIT_REACHED', '回答超过输出限制，请缩小问题范围。')
                yield TextDelta(content=chunk.content)
            if chunk.finish_reason:
                finish = chunk.finish_reason
        if finish == 'length':
            raise AppError('OUTPUT_LIMIT_REACHED', '回答因长度限制被截断，请缩小问题范围。')
        if finish != 'stop' or not text.strip():
            raise AppError('MODEL_STREAM_INCOMPLETE', '模型连接提前结束或没有返回完整回答。')
        extra = finalize(text) if finalize else {}
        yield CompletedEvent(result=AgentResult(agent_id=agent_id, model=model, usage=usage,
            **{'answer_status':'answered', **extra}))
    finally:
        if hasattr(source, 'aclose'):
            await source.aclose()
