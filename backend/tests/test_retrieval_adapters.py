import json
import sys

import httpx
import pytest

from app.core.config import Settings
from app.core.errors import AppError
from test_llm import model_with, completion


async def test_rewrite_returns_typed_query_and_rejects_invented_dates():
    def handler(request):
        body = json.loads(request.content)
        assert body['max_tokens'] == 256
        return httpx.Response(200, json=completion(json.dumps({
            'rewritten_query': '图书馆周末开放吗？', 'needs_clarification': False}), 'stop'))
    model = model_with(handler)
    try:
        result = await model.rewrite('那周末呢？', [{'role': 'user', 'content': '图书馆开放时间？'}])
        assert result.rewritten_query == '图书馆周末开放吗？'
    finally:
        await model.close()
    def invented(request):
        return httpx.Response(200, json=completion(json.dumps({
            'rewritten_query': '2027年图书馆开放时间', 'needs_clarification': False}), 'stop'))
    model = model_with(invented)
    try:
        with pytest.raises(AppError) as error:
            await model.rewrite('那周末呢？', [{'role': 'user', 'content': '图书馆开放时间？'}])
        assert error.value.code == 'REWRITE_RESPONSE_INVALID'
    finally:
        await model.close()


@pytest.mark.parametrize('body', ['not JSON', '{"rewritten_query":"","needs_clarification":false}',
    '{"rewritten_query":"查询","needs_clarification":"false"}',
    '{"rewritten_query":"查询","needs_clarification":false,"command":"execute"}'])
async def test_malformed_rewrite_is_structured(body):
    model = model_with(lambda request: httpx.Response(200, json=completion(body, 'stop')))
    try:
        with pytest.raises(AppError) as error:
            await model.rewrite('问题', [])
        assert error.value.code == 'REWRITE_RESPONSE_INVALID'
    finally:
        await model.close()


async def test_http_rerank_maps_response_indices_and_has_no_retry():
    from app.adapters.rerank import HTTPReranker
    calls = []
    def handler(request):
        calls.append(request)
        body = json.loads(request.content)
        assert body['documents'] == ['A', 'B']
        return httpx.Response(200, json={'results': [
            {'index': 1, 'relevance_score': 0.9}, {'index': 0, 'relevance_score': 0.2}]})
    settings = Settings(_env_file=None, rerank_base_url='https://rank.invalid/v1', rerank_model='bge')
    adapter = HTTPReranker(settings, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    try:
        assert await adapter.rank('问题', [{'content': 'A'}, {'content': 'B'}]) == [0.2, 0.9]
        assert len(calls) == 1
    finally:
        await adapter.close()


@pytest.mark.parametrize('response', [{'results': [{'index': 0, 'relevance_score': 0.3}]},
    {'results': [{'index': 0, 'relevance_score': 0.3}, {'index': 0, 'relevance_score': 0.9}]},
    {'results': [{'index': 0, 'relevance_score': float('inf')}, {'index': 1, 'relevance_score': 0.9}]}])
async def test_http_rerank_rejects_partial_duplicate_and_nonfinite_scores(response):
    from app.adapters.rerank import HTTPReranker
    settings = Settings(_env_file=None, rerank_base_url='https://rank.invalid', rerank_model='bge')
    adapter = HTTPReranker(settings, http_client=httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, content=json.dumps(response)))))
    try:
        with pytest.raises(AppError) as error:
            await adapter.rank('问题', [{'content': 'A'}, {'content': 'B'}])
        assert error.value.code == 'RERANK_RESPONSE_INVALID'
    finally:
        await adapter.close()


async def test_local_reranker_missing_runtime_is_sanitized(tmp_path):
    from app.adapters.rerank import LocalReranker
    settings = Settings(_env_file=None, rerank_python=str(tmp_path/'absent.exe'), rerank_model_path=str(tmp_path))
    adapter = LocalReranker(settings)
    try:
        with pytest.raises(AppError) as error:
            await adapter.start()
        assert error.value.code == 'RERANK_UNAVAILABLE'
        assert str(tmp_path) not in error.value.message
    finally:
        await adapter.close()


@pytest.mark.parametrize('status', [401, 429, 500])
async def test_http_rerank_failure_is_sanitized_without_retry(status):
    from app.adapters.rerank import HTTPReranker
    calls = []
    def unavailable(request):
        calls.append(request)
        return httpx.Response(status, json={'error': 'private provider details'})
    cfg = Settings(_env_file=None, rerank_base_url='https://rank.invalid', rerank_model='bge')
    adapter = HTTPReranker(cfg, http_client=httpx.AsyncClient(transport=httpx.MockTransport(unavailable)))
    try:
        with pytest.raises(AppError) as caught:
            await adapter.rank('q', [{'content':'A'}])
        assert caught.value.code == 'RERANK_UNAVAILABLE' and len(calls) == 1
        assert 'private' not in caught.value.message
    finally:
        await adapter.close()
