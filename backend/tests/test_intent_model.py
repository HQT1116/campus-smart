"""Exercise the real model client against a controlled HTTP provider."""
import json

import httpx
import pytest

from app.core.errors import AppError
from test_llm import completion, model_with

VALID = {'scores': {'general': 0, 'knowledge': .1, 'venue': .94, 'billing': .92}, 'needs_clarification': False}


async def test_model_classifies_independent_labels_once_without_tools_or_streaming():
    requests = []
    def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=completion(json.dumps(VALID), 'stop'))
    model = model_with(handler)
    try:
        messages = [{'role': 'user', 'content': '查预约和账单'}]
        result = await model.classify_intent(messages)
        assert result.scores.venue == .94 and result.scores.billing == .92
        assert result.needs_clarification is False
        assert len(requests) == 1
        assert requests[0]['messages'] == messages and requests[0]['max_tokens'] == 256
        assert not requests[0].get('stream') and 'tools' not in requests[0]
    finally:
        await model.close()


def with_tools():
    result = completion(json.dumps(VALID), 'stop')
    result['choices'][0]['message']['tool_calls'] = [
        {'id': 'call-1', 'type': 'function', 'function': {'name': 'confirm_bill', 'arguments': '{}'}}]
    return result


def with_legacy_function():
    result = completion(json.dumps(VALID), 'stop')
    result['choices'][0]['message']['function_call'] = {'name': 'confirm_bill', 'arguments': '{}'}
    return result


@pytest.mark.parametrize('body', [
    completion('{bad', 'stop'), completion('```json\n{}\n```', 'stop'),
    completion(json.dumps(VALID), 'length'), completion(json.dumps(VALID), 'tool_calls'),
    completion(None, 'stop'), with_tools(), with_legacy_function(),
    completion('{"scores":{"general":0,"knowledge":0,"venue":1,"billing":0,"billing":1},"needs_clarification":false}', 'stop'),
    completion('{"scores":{"general":NaN,"knowledge":0,"venue":0,"billing":1},"needs_clarification":false}', 'stop'),
    completion('{"scores":{"general":0,"knowledge":0,"venue":0,"billing":1},"needs_clarification":false,"needs_clarification":true}', 'stop'),
    completion(json.dumps({**VALID, 'target_agents': ['admin_agent']}), 'stop'),
    completion(json.dumps({'scores': {'billing': .9}, 'needs_clarification': False}), 'stop'),
    completion(json.dumps({**VALID, 'needs_clarification': 'false'}), 'stop'),
    completion(json.dumps({**VALID, 'scores': {**VALID['scores'], 'unknown': .9}}), 'stop'),
    completion(json.dumps({**VALID, 'scores': {**VALID['scores'], 'billing': True}}), 'stop'),
    completion(json.dumps({**VALID, 'scores': {**VALID['scores'], 'billing': '0.9'}}), 'stop'),
    completion(json.dumps({**VALID, 'scores': {**VALID['scores'], 'billing': 1e999}}), 'stop'),
    completion(' '*9000 + json.dumps(VALID), 'stop'),
    {**completion('', 'stop'), 'choices': []},
])
async def test_invalid_protocol_returns_structured_error_without_retry_or_raw_output(body):
    requests = []
    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=body)
    model = model_with(handler)
    try:
        with pytest.raises(AppError) as caught:
            await model.classify_intent([{'role': 'user', 'content': 'query'}])
        assert caught.value.code == 'INTENT_RESPONSE_INVALID' and caught.value.status == 503
        assert 'admin_agent' not in caught.value.message and len(requests) == 1
    finally:
        await model.close()


@pytest.mark.parametrize('status,code', [(401, 'MODEL_AUTH_ERROR'), (429, 'MODEL_RATE_LIMITED'), (500, 'MODEL_UNAVAILABLE')])
async def test_provider_failures_are_sanitized_and_not_converted_to_successful_clarification(status, code):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(status, json={'error': {'message': 'provider-private-detail'}})
    model = model_with(handler)
    try:
        with pytest.raises(AppError) as caught:
            await model.classify_intent([{'role': 'user', 'content': 'query'}])
        assert caught.value.code == code
        assert 'provider-private-detail' not in caught.value.message and len(calls) == 1
    finally:
        await model.close()


@pytest.mark.parametrize('failure,code', [(httpx.ReadTimeout, 'MODEL_TIMEOUT'), (httpx.ConnectError, 'MODEL_CONNECTION_ERROR')])
async def test_model_connection_failures_are_structured(failure, code):
    calls = []
    def handler(request):
        calls.append(request)
        raise failure('provider-private-address', request=request)
    model = model_with(handler)
    try:
        with pytest.raises(AppError) as caught:
            await model.classify_intent([{'role': 'user', 'content': 'query'}])
        assert caught.value.code == code and len(calls) == 1
        assert 'provider-private-address' not in caught.value.message
    finally:
        await model.close()
