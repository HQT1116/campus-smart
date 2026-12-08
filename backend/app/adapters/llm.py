from dataclasses import dataclass
from contextlib import asynccontextmanager
import httpx
from openai import AsyncOpenAI, APIStatusError, APIConnectionError, APITimeoutError
from app.core.errors import AppError


@asynccontextmanager
async def model_errors():
    try:
        yield
    except APITimeoutError:
        raise AppError("MODEL_TIMEOUT", "模型响应超时，请稍后重试。", 503) from None
    except APIConnectionError:
        raise AppError("MODEL_CONNECTION_ERROR", "暂时无法连接模型服务。", 503) from None
    except APIStatusError as exc:
        if exc.status_code in (401,403):
            code, message = "MODEL_AUTH_ERROR", "模型服务认证失败，请检查模型配置。"
        elif exc.status_code == 429:
            code, message = "MODEL_RATE_LIMITED", "模型服务请求受限，请稍后重试。"
        elif exc.status_code >= 500:
            code, message = "MODEL_UNAVAILABLE", "模型服务暂时不可用。"
        else:
            code, message = "MODEL_REQUEST_REJECTED", "模型服务拒绝请求，请检查配置或调整输入。"
        raise AppError(code, message, 503) from None


@dataclass(frozen=True)
class ModelChunk:
    content: str = ""
    finish_reason: str | None = None
    usage: dict | None = None
    model: str | None = None


class OpenAIModel:
    def __init__(self, settings, http_client=None):
        self.settings = settings
        kwargs = {"http_client": http_client} if http_client is not None else {}
        self.client = AsyncOpenAI(
            api_key=settings.llm_api_key.get_secret_value(),
            base_url=settings.llm_base_url,
            max_retries=0,
            timeout=httpx.Timeout(settings.llm_read_timeout_seconds, connect=settings.llm_connect_timeout_seconds),
            **kwargs,
        )

    async def stream(self, messages):
        async with model_errors():
            source = self._stream(messages)
            try:
                async for chunk in source:
                    yield chunk
            finally:
                await source.aclose()

    async def _stream(self, messages):
        stream = await self.client.chat.completions.create(
            model=self.settings.llm_model,
            messages=messages,
            stream=True,
            max_tokens=self.settings.chat_output_max_tokens,
            extra_body=self.settings.llm_extra_body or None,
        )
        try:
            async for chunk in stream:
                choice = chunk.choices[0] if chunk.choices else None
                yield ModelChunk(
                    content=(choice.delta.content or "") if choice else "",
                    finish_reason=choice.finish_reason if choice else None,
                    usage=chunk.usage.model_dump() if chunk.usage else None,
                    model=chunk.model,
                )
        finally:
            await stream.close()

    async def summarize(self, messages):
        async with model_errors():
            return await self._summarize(messages)

    async def _summarize(self, messages):
        response = await self.client.chat.completions.create(
            model=self.settings.llm_model,
            messages=messages,
            max_tokens=self.settings.memory_summary_max_tokens,
            extra_body=self.settings.llm_extra_body or None,
        )
        choice = response.choices[0]
        if choice.finish_reason != "stop" or not choice.message.content:
            raise ValueError("Summary did not complete")
        return choice.message.content

    async def close(self):
        await self.client.close()
