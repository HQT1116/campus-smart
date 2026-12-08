"""Offline adapter tests: MockTransport, no real model or network access."""
import json

import httpx
import pytest

from app.adapters.llm import OpenAIModel
from app.core.config import Settings
from app.core.errors import AppError


def make_settings():
    return Settings(_env_file=None, llm_model="test-model", llm_api_key="test-key",
                    llm_base_url="https://example.invalid/v1")


def model_with(handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OpenAIModel(make_settings(), http_client=client)


def sse(*payloads):
    return "".join("data: " + json.dumps(payload) + "\n\n" for payload in payloads) + "data: [DONE]\n\n"


def chunk(delta, finish_reason=None, usage=None):
    payload = {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": "test-model",
               "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}]}
    if usage is not None:
        payload["usage"] = usage
    return payload


def completion(content, finish_reason):
    return {"id": "c1", "object": "chat.completion", "created": 1, "model": "test-model",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": finish_reason}]}


async def test_stream_yields_content_usage_and_ignores_reasoning():
    body = sse(
        chunk({"role": "assistant", "reasoning_content": "let me think"}),
        chunk({"content": "你好"}),
        chunk({"content": "，世界"}),
        chunk({}, finish_reason="stop", usage={"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}),
    )

    def handler(request):
        assert request.url.path.endswith("/chat/completions")
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode("utf-8"))

    model = model_with(handler)
    try:
        chunks = [item async for item in model.stream([{"role": "user", "content": "hi"}])]
    finally:
        await model.close()

    assert "".join(item.content for item in chunks) == "你好，世界"
    assert all("think" not in item.content for item in chunks)
    assert chunks[-1].finish_reason == "stop"
    assert chunks[-1].usage["total_tokens"] == 8
    assert chunks[-1].model == "test-model"


async def test_summarize_requires_stop_and_content():
    def stopped(request):
        return httpx.Response(200, json=completion("用户叫小明。", "stop"))

    model = model_with(stopped)
    try:
        assert await model.summarize([{"role": "user", "content": "summarize"}]) == "用户叫小明。"
    finally:
        await model.close()


@pytest.mark.parametrize("status,code",[(401,"MODEL_AUTH_ERROR"),(403,"MODEL_AUTH_ERROR"),
    (429,"MODEL_RATE_LIMITED"),(500,"MODEL_UNAVAILABLE"),(400,"MODEL_REQUEST_REJECTED")])
async def test_model_http_errors_are_structured_sanitized_and_not_retried(status,code):
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(status,json={"error":{"message":"private provider detail"}})
    model=model_with(handler)
    try:
        with pytest.raises(AppError) as caught:
            _=[item async for item in model.stream([{"role":"user","content":"hi"}])]
        assert caught.value.code==code
        assert "private" not in caught.value.message
        assert len(calls)==1
    finally:
        await model.close()

async def test_truncated_summary_is_rejected():
    def truncated(request):
        return httpx.Response(200, json=completion("半句话", "length"))

    model = model_with(truncated)
    try:
        with pytest.raises(ValueError):
            await model.summarize([{"role": "user", "content": "summarize"}])
    finally:
        await model.close()


@pytest.mark.parametrize("failure,code",[(httpx.ConnectError,"MODEL_CONNECTION_ERROR"),
    (httpx.ReadTimeout,"MODEL_TIMEOUT")])
async def test_model_network_errors_are_structured(failure,code):
    calls=[]
    def handler(request):
        calls.append(request)
        raise failure("private address",request=request)
    model=model_with(handler)
    try:
        with pytest.raises(AppError) as caught:
            _=[item async for item in model.stream([{"role":"user","content":"hi"}])]
        assert caught.value.code==code
        assert len(calls)==1
    finally:
        await model.close()
