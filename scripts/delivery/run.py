"""Isolated, repeatable delivery acceptance. Uses Python's standard library only.

Run from any directory: python -s scripts/delivery/run.py --help
Only generated campus-delivery-* resources are removed; development .env is not read.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
BASE = 'http://127.0.0.1:18087'
USER = 'delivery-user'


def api(path, body=None, *, user=USER, status=200):
    payload = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    request = Request(BASE + '/api/v1' + path, data=payload,
        headers={'Content-Type': 'application/json', 'X-Demo-User-Id': user})
    try:
        response = urlopen(request, timeout=30)
    except HTTPError as error:
        response = error
    with response:
        raw = response.read()
        assert response.status == status, (path, response.status, raw.decode()[:500])
        result = json.loads(raw)
        assert result['request_id'] and 'error' in result
        if status >= 400:
            assert {'code', 'message', 'request_id'} <= result['error'].keys()
            return result['error']
        assert result['error'] is None
        return result['data']


def stream(cid, message, mode='chat', *, failure=None):
    request = Request(BASE + '/api/v1/chat/stream', data=json.dumps({
        'conversation_id': cid, 'client_request_id': str(uuid4()),
        'message': message, 'answer_mode': mode}).encode(),
        headers={'Content-Type': 'application/json', 'X-Demo-User-Id': USER})
    events, arrival = [], []
    with urlopen(request, timeout=30) as response:
        assert response.headers['Content-Type'].startswith('text/event-stream')
        for raw in response:
            if raw.startswith(b'data: '):
                event = json.loads(raw[6:])
                events.append(event)
                if event['type'] == 'message_delta':
                    arrival.append(time.monotonic())
    assert events[0]['type'] == 'accepted'
    if failure:
        errors = [event for event in events if event['type'] == 'error']
        assert len(errors) == 1 and errors[0]['code'] == failure, events
    else:
        assert events[-1]['type'] == 'done', events
        assert not any(event['type'] == 'error' for event in events), events
        assert len(arrival) >= 2 and arrival[-1] - arrival[0] > 0.15, 'SSE deltas were buffered'
    return events


def confirm(kind, preview):
    payload = {'preview_id': preview['preview_id'], 'confirmed': True,
               'idempotency_key': 'delivery-' + preview['preview_id']}
    first = api('/' + kind + '/confirm', payload)
    assert api('/' + kind + '/confirm', payload) == first
    return first


def scenarios():
    with urlopen(BASE, timeout=10) as response:
        assert b'<div id="app">' in response.read()
    assert api('/health')['status'] == 'ok'
    cid = api('/conversations', {'title': 'Delivery acceptance'}, status=201)['conversation_id']
    stream(cid, '你好')
    knowledge = stream(cid, '体育馆需要提前多久预约', 'knowledge')
    retrieval = next(event for event in knowledge if event['type'] == 'retrieval_result')
    assert retrieval['status'] == 'matched' and not retrieval['degraded_steps'], retrieval
    assert retrieval['sources'], retrieval
    source = retrieval['sources'][0]
    chunk_id = source['chunk_id']
    assert '预约' in api('/knowledge/chunks/' + chunk_id)['content']
    tools_cid = api('/conversations', {'title': 'Tool acceptance'}, status=201)['conversation_id']
    tools = stream(tools_cid, '查询场馆', 'tools')
    assert any(e['type'] == 'tool_result' and e['tool_name'] == 'list_venues'
               and e['status'] == 'succeeded' for e in tools)
    bill_cid = api('/conversations', {'title': 'Bill acceptance'}, status=201)['conversation_id']
    for marker in ('bill-start', 'bill-finish'):
        events = stream(bill_cid, '[delivery:' + marker + ']', 'tools')
        assert any(e['type'] == 'tool_result' and e['tool_name'] == 'preview_bill'
                   and e['status'] == 'succeeded' for e in events)
    assert api('/bills') == [], 'Preview created a bill before confirmation'
    previews = api('/business/previews?conversation_id=' + bill_cid)
    bill = next(p for p in previews if p['kind'] == 'bill')
    assert bill['fields'] == {'bill_type': 'facility_fee', 'amount': 20.25, 'due_date': '2099-12-31'}
    api('/bills/confirm', {'preview_id': bill['preview_id'], 'confirmed': False,
        'idempotency_key': 'bad'}, status=400)
    api('/business/previews/' + bill['preview_id'], user='delivery-other', status=404)
    bill_result = confirm('bills', bill)
    assert len(api('/bills')) == 1 and api('/bills', user='delivery-other') == []
    reservation = api('/reservations/preview', {'venue_id': 'gym-a', 'date': '2099-12-30',
        'start_time': '18:00', 'end_time': '19:00'})
    assert api('/reservations') == [], 'Preview created a reservation before confirmation'
    reservation_result = confirm('reservations', reservation)
    assert len(api('/reservations')) == 1 and api('/reservations', user='delivery-other') == []
    availability = api('/venues/gym-a/availability', {'date': '2099-12-30'})
    assert next(slot for slot in availability['slots'] if slot['start_time'] == '18:00')['available'] is False
    stream(cid, '[delivery:auth-error]', failure='MODEL_AUTH_ERROR')
    return {'conversation_id': cid, 'tools_conversation_id': bill_cid,
            'chunk_id': chunk_id, 'bill_preview': bill['preview_id'],
            'bill_result': bill_result, 'reservation_result': reservation_result}


def restored(saved):
    history = api('/conversations/' + saved['conversation_id'] + '/messages')['items']
    assert len(history) >= 6
    assert any(m.get('metadata', {}).get('sources') for m in history if m.get('metadata'))
    tool_history = api('/conversations/' + saved['tools_conversation_id'] + '/messages')['items']
    assert any(m.get('tool_calls') for m in tool_history)
    assert '预约' in api('/knowledge/chunks/' + saved['chunk_id'])['content']
    bill = api('/business/previews/' + saved['bill_preview'])
    assert bill['status'] == 'confirmed' and bill['result'] == saved['bill_result']
    assert len(api('/bills')) == len(api('/reservations')) == 1
    # Reading persisted citations alone would not prove the Chroma volume survived.
    events = stream(saved['conversation_id'], '体育馆提前多久预约', 'knowledge')
    retrieval = next(e for e in events if e['type'] == 'retrieval_result')
    assert retrieval['status'] == 'matched' and not retrieval['degraded_steps']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--skip-build', action='store_true', help='Use already built campus-smart images')
    parser.add_argument('--keep', action='store_true', help='Keep isolated containers and volumes after the run')
    parser.add_argument('--registry-prefix', default='', help='Optional public base-image prefix, e.g. public.ecr.aws/docker/library/')
    args = parser.parse_args()
    project = 'campus-delivery-' + uuid4().hex[:10]
    output = ROOT / '.data' / 'delivery' / project
    output.mkdir(parents=True)
    env = dict(os.environ)
    # Fixed acceptance config must not inherit application or Compose credentials from a shell.
    for key in list(env):
        if key.startswith(('LLM_', 'EMBEDDING_', 'RAG_', 'RERANK_', 'DOCKER_RERANK_', 'DOCKER_MINERU_',
                           'MYSQL_', 'REDIS_', 'APP_ENV', 'AGENT_', 'COMPOSE_', 'BACKEND_HOST_', 'FRONTEND_HOST_',
                           'MEMORY_', 'CHAT_', 'RUN_LEASE_', 'TOOL_', 'CHECKPOINT_', 'MINERU_')):
            env.pop(key)
    if args.registry_prefix:
        prefix = args.registry_prefix.rstrip('/') + '/'
        for name, tag in [('PYTHON_IMAGE', 'python:3.11-slim'), ('NODE_IMAGE', 'node:20-alpine'),
                          ('NGINX_IMAGE', 'nginx:1.27-alpine'), ('MYSQL_IMAGE', 'mysql:8.4'),
                          ('REDIS_IMAGE', 'redis:7.4-alpine')]:
            env[name] = prefix + tag
    command = ['docker', 'compose', '--project-directory', str(ROOT), '--env-file',
        str(ROOT / 'scripts/delivery/acceptance.env'), '-p', project,
        '-f', str(ROOT / 'docker-compose.yml'), '-f', str(ROOT / 'scripts/delivery/compose.acceptance.yml')]
    report = {'project': project, 'provider': 'HTTP substitute, no paid API', 'checks': []}

    def run(*parts, timeout=600):
        print('Running:', ' '.join(parts), flush=True)
        result = subprocess.run(command + list(parts), cwd=ROOT, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace', timeout=timeout)
        with (output / 'compose.log').open('a', encoding='utf-8') as log:
            log.write('\n$ ' + ' '.join(parts) + '\n' + result.stdout)
        if result.returncode:
            raise RuntimeError(result.stdout[-4000:])
        return result.stdout

    try:
        run('config', '-q')
        if not args.skip_build:
            run('build', 'backend', 'frontend', timeout=1800)
        run('up', '-d', '--wait', '--wait-timeout', '180', 'mysql', 'redis', 'provider')
        for _ in range(2):
            run('run', '--rm', '--no-deps', 'backend', 'python', '-m', 'alembic', '-c', 'alembic.ini', 'upgrade', 'head')
        version = run('run', '--rm', '--no-deps', 'backend', 'python', '-m', 'alembic', '-c', 'alembic.ini', 'current')
        assert '0004_business' in version
        report['checks'].append('fresh MySQL Alembic migration + repeated upgrade')
        for name in ('venue-policy', 'library-policy'):
            imported = run('run', '--rm', '--no-deps', 'backend', 'python', '-m', 'app.cli.knowledge',
                'import', '--file', '/imports/' + name + '.md', '--source-key', 'delivery/' + name, '--title', name)
            assert '"status": "ready"' in imported, imported
        report['checks'].append('non-root read-only input import + real Chroma publication')
        run('up', '-d', '--wait', '--wait-timeout', '180', 'backend', 'frontend')
        saved = scenarios()
        report['checks'] += ['nginx frontend + unbuffered SSE', 'RAG sources + rewrite + BM25/RRF + HTTP rerank',
            'Agent query + multi-turn bill preview', 'explicit confirmation + idempotency + ownership + validation',
            'safe model authentication failure']
        stats = run('exec', '-T', 'provider', 'python', '-c',
                    "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:9000/stats').read().decode())")
        stats = json.loads(stats)
        assert all(stats.get(key, 0) > 0 for key in ('embedding', 'rerank', 'rewrite', 'decision', 'auth_error'))
        report['provider_calls'] = stats
        run('run', '--rm', '--no-deps', 'backend', 'python', '-m', 'pip', 'freeze')
        run('up', '-d', '--force-recreate', '--wait', '--wait-timeout', '180', 'backend', 'frontend')
        restored(saved)
        report['checks'].append('application recreation restores history, tools, results, sources and live retrieval')
        run('stop', 'frontend', 'backend', 'mysql', 'redis')
        run('up', '-d', '--wait', '--wait-timeout', '180', 'mysql', 'redis', 'backend', 'frontend')
        restored(saved)
        report['checks'].append('database/cache restart preserves persistent state')
        # Run the existing external tests inside the backend image with read-only test sources.
        run('run', '--rm', '--no-deps', '-v', str(ROOT / 'backend/tests') + ':/acceptance-tests:ro',
            '-e', 'PYTHONPATH=/app', '-e', 'TEST_MYSQL_URL=mysql+asyncmy://delivery:delivery_test_password@mysql:3306/campus_delivery_test?charset=utf8mb4&allow_public_key_retrieval=true',
            '-e', 'TEST_REDIS_URL=redis://redis:6379/15', 'backend', 'python', '-m', 'pytest',
            '/acceptance-tests/test_external_integration.py', '-q', '-p', 'no:cacheprovider',
            '--override-ini=asyncio_mode=auto', timeout=180)
        report['checks'].append('dedicated real MySQL row locks + Redis atomic version and TTL')
        run('run', '--rm', '--no-deps', 'backend', 'python', '-m', 'pip', 'check')
        report['checks'].append('container Python dependency consistency')
        report['status'] = 'passed'
        print('Delivery acceptance passed.', flush=True)
    except Exception as error:
        report['status'] = 'failed'
        report['error_type'] = type(error).__name__
        print(str(error), flush=True)
        raise
    finally:
        try:
            try:
                run('logs', '--no-color', '--tail', '100', timeout=30)
            finally:
                if not args.keep:
                    run('down', '--volumes', '--remove-orphans', timeout=120)
                    report['cleanup'] = 'isolated project containers, network and volumes removed'
                else:
                    report['cleanup'] = 'kept by --keep; project=' + project
        finally:
            (output / 'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            print('Report:', output / 'result.json', flush=True)


if __name__ == '__main__':
    main()
