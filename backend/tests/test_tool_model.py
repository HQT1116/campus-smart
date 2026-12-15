import json

import httpx
import pytest

from app.core.errors import AppError
from test_llm import model_with, completion


def response(calls, reason='tool_calls'):
    body = completion(None, reason)
    body['choices'][0]['message']['tool_calls'] = calls
    return body


def call(identity='call_1', name='list_venues', arguments='{}'):
    return {'id': identity, 'type': 'function', 'function': {'name': name, 'arguments': arguments}}


async def test_model_exposes_only_declared_functions_and_parses_without_executing():
    requests = []
    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        return httpx.Response(200, json=response([call()]))
    model = model_with(handler)
    definitions = [{'type':'function','function':{'name':'list_venues','parameters':{'type':'object','properties':{},'additionalProperties':False}}}]
    try:
        result = await model.decide_tools([{'role':'user','content':'查询场馆'}], definitions)
        assert result.calls[0].name == 'list_venues' and result.calls[0].arguments == {}
        assert requests[0]['tools'] == definitions and requests[0]['tool_choice'] == 'auto'
        assert requests[0].get('stream', False) is False
    finally:
        await model.close()


@pytest.mark.parametrize('body', [response([call(arguments='{broken')]), response([call(arguments='[]')]),
    response([call(), call()]), response([call()], 'length'), response([call()], 'stop'),
    response([], 'tool_calls'), response([call(arguments='{"x":NaN}')]),
    response([call(arguments='{"date":"a","date":"b"}')])])
async def test_model_rejects_invalid_tool_protocol_without_retry(body):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=body)
    model = model_with(handler)
    try:
        with pytest.raises(AppError) as error:
            await model.decide_tools([{'role':'user','content':'query'}], [])
        assert error.value.code == 'MODEL_TOOL_RESPONSE_INVALID' and len(calls) == 1
    finally:
        await model.close()


async def test_model_no_calls_allows_followup_answer_and_sanitizes_auth():
    model = model_with(lambda req: httpx.Response(200, json=completion('请补充日期', 'stop')))
    try:
        assert (await model.decide_tools([{'role':'user','content':'query'}], [])).calls == []
    finally:
        await model.close()
    model = model_with(lambda req: httpx.Response(401, json={'error':{'message':'secret'}}))
    try:
        with pytest.raises(AppError) as error:
            await model.decide_tools([{'role':'user','content':'query'}], [])
        assert error.value.code == 'MODEL_AUTH_ERROR'
    finally:
        await model.close()
