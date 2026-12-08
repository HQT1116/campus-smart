import logging
import json

import httpx
import pytest

from app.adapters.embedding import OpenAIEmbedding
from app.core.config import Settings
from app.core.errors import AppError


def settings(**kwargs):
    return Settings(_env_file=None, embedding_provider='openai_compatible', embedding_send_dimensions=True, embedding_base_url='https://example.invalid/v1',
                    embedding_api_key='test-key', embedding_model='test-embedding', embedding_dimensions=2, **kwargs)


def response(data):
    return {'object': 'list', 'model': 'test-embedding', 'data': data,
            'usage': {'prompt_tokens': 1, 'total_tokens': 1}}


async def test_embedding_batches_and_reorders_by_index():
    requests = []
    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        assert body['encoding_format'] == 'float'
        assert body['dimensions'] == 2
        data = [{'object': 'embedding', 'index': i, 'embedding': [float(i + 1), 1.0]}
                for i in reversed(range(len(body['input'])))]
        return httpx.Response(200, json=response(data))
    adapter = OpenAIEmbedding(settings(embedding_batch_size=2), http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    try:
        assert await adapter.embed(['one', 'two', 'three']) == [[1.0, 1.0], [2.0, 1.0], [1.0, 1.0]]
        assert [len(x['input']) for x in requests] == [2, 1]
    finally:
        await adapter.close()


@pytest.mark.parametrize('data', [[], [{'index': 0, 'embedding': [0, 0]}],
    [{'index': 0, 'embedding': [1]}], [{'index': 1, 'embedding': [1, 2]}],
    [{'index': 0, 'embedding': [1, float('inf')]}], [{'index': 0, 'embedding': ['1', 2]}]])
async def test_embedding_rejects_invalid_responses(data):
    def handler(request):
        return httpx.Response(200, content=json.dumps(response(data)).encode(), headers={'content-type': 'application/json'})
    adapter = OpenAIEmbedding(settings(), http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    try:
        with pytest.raises(AppError) as error:
            await adapter.embed(['one'])
        assert error.value.code == 'EMBEDDING_RESPONSE_INVALID'
    finally:
        await adapter.close()


@pytest.mark.parametrize('status,code', [(401, 'EMBEDDING_AUTH_ERROR'), (403, 'EMBEDDING_AUTH_ERROR'),
    (429, 'EMBEDDING_RATE_LIMITED'), (500, 'EMBEDDING_UNAVAILABLE'),
    (400, 'EMBEDDING_REQUEST_REJECTED'), (404, 'EMBEDDING_REQUEST_REJECTED'), (422, 'EMBEDDING_REQUEST_REJECTED')])
async def test_embedding_errors_are_sanitized_without_retry(status, code):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(status, json={'error': {'message': 'secret provider request'}})
    adapter = OpenAIEmbedding(settings(), http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    try:
        with pytest.raises(AppError) as error:
            await adapter.embed(['one'])
        assert error.value.code == code
        assert 'secret' not in error.value.message
        assert len(calls) == 1
    finally:
        await adapter.close()


def test_rag_configuration_is_independent_and_optional():
    disabled = Settings(_env_file=None)
    assert not disabled.embedding_configured
    assert not disabled.rag_enabled
    assert settings().embedding_profile == settings().embedding_profile
    assert settings().embedding_profile != Settings(_env_file=None, embedding_model='other').embedding_profile


@pytest.mark.parametrize('kwargs', [{'rag_chunk_overlap_chars': 500}, {'rag_top_k': 30},
    {'rag_enabled': True}, {'rag_max_cosine_distance': float('nan')}])
def test_invalid_rag_configuration_is_rejected(kwargs):
    with pytest.raises(ValueError):
        Settings(_env_file=None, **kwargs)


async def test_embedding_connection_failure_logs_cause_and_keeps_contract(caplog):
    def handler(request):
        raise httpx.ConnectError('All connection attempts failed')

    adapter = OpenAIEmbedding(settings(), http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    try:
        with caplog.at_level(logging.WARNING, logger='app.adapters.embedding'):
            with pytest.raises(AppError) as error:
                await adapter.embed(['one'])
        assert error.value.code == 'EMBEDDING_UNAVAILABLE'
        assert 'embedding_call_failed' in caplog.text
        assert 'ConnectError' in caplog.text
    finally:
        await adapter.close()
