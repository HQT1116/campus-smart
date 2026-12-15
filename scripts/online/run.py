"""Explicit real-model HTTP acceptance; isolated disposable data services."""
import json
import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
BASE = 'http://127.0.0.1:18019/api/v1'
USER = 'online-acceptance'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--business-only', action='store_true', help='Verify real LLM and business flows without new Embedding imports or RAG calls')
    args = parser.parse_args()
    import inspect
    import asyncmy
    run_id = 'campus-online-' + uuid4().hex[:10]
    output = ROOT / '.data/online-smoke' / run_id
    output.mkdir(parents=True)
    report = {'run_id': run_id, 'status': 'running', 'checks': [], 'business_only': args.business_only,
        'scope': 'real LLM/Embedding/local rerank, MySQL/Redis/Chroma, HTTP end-to-end; no browser or formal quality evaluation'}
    resources, volumes, saved = [], [], {}
    server = None
    log = (output / 'runtime.log').open('w', encoding='utf-8')
    env = dict(os.environ)
    env.update(MYSQL_URL='mysql+asyncmy://online:online_test_password@127.0.0.1:13318/campus_online_test?charset=utf8mb4&allow_public_key_retrieval=true',
        REDIS_URL='redis://127.0.0.1:16390/0', APP_ENV='development',
        RAG_KNOWLEDGE_BASE_ID=run_id, RAG_IMPORT_ROOT=str(ROOT / 'demo/knowledge'),
        RAG_DATA_DIR=str(output / 'rag'), CHROMA_PERSIST_DIR=str(output / 'rag/chroma'),
        ONLINE_ACCEPTANCE_OUTPUT=str(output), PYTHONNOUSERSITE='1', PYTHONUTF8='1',
        PYTHONPATH=str(ROOT / 'backend'), ANONYMIZED_TELEMETRY='False')
    if 'allow_public_key_retrieval' not in inspect.signature(asyncmy.connect).parameters:
        env['MYSQL_URL'] = env['MYSQL_URL'].replace('&allow_public_key_retrieval=true', '')
    if args.business_only:
        env['RAG_ENABLED'] = 'false'
        report['scope'] = 'real LLM and business HTTP end-to-end with isolated MySQL/Redis; RAG excluded'

    def save():
        (output / 'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')

    def command(parts):
        completed = subprocess.run(parts, cwd=ROOT, env=env, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace', timeout=180)
        log.write(chr(10) + '$ ' + ' '.join(parts) + chr(10) + completed.stdout)
        log.flush()
        if completed.returncode:
            raise RuntimeError('command_failed: ' + ' '.join(parts[:4]))
        return completed.stdout

    def api(path, body=None, *, user=USER, status=200):
        req = Request(BASE + path, data=None if body is None else json.dumps(body, ensure_ascii=False).encode(),
            headers={'Content-Type': 'application/json', 'X-Demo-User-Id': user})
        try:
            response = urlopen(req, timeout=35)
        except HTTPError as error:
            response = error
        with response:
            data = json.load(response)
            assert response.status == status, (path, response.status, data.get('error'))
            assert data.get('request_id'), path
            if status >= 400:
                assert data['error']['code'] and data['error']['request_id']
                return data['error']
            assert data['error'] is None, data['error']
            return data['data']

    def conversation(title):
        return api('/conversations', {'title': title}, status=201)['conversation_id']

    def stream(cid, text, mode='tools'):
        started = time.monotonic()
        req = Request(BASE + '/chat/stream', data=json.dumps({'conversation_id': cid,
            'client_request_id': str(uuid4()), 'message': text, 'answer_mode': mode}, ensure_ascii=False).encode(),
            headers={'Content-Type': 'application/json', 'X-Demo-User-Id': USER})
        events, arrivals = [], []
        with urlopen(req, timeout=125) as response:
            assert response.headers['Content-Type'].startswith('text/event-stream')
            for line in response:
                if line.startswith(b'data: '):
                    event = json.loads(line[6:])
                    events.append(event)
                    if event['type'] == 'message_delta':
                        arrivals.append(round(time.monotonic() - started, 3))
        record = {'mode': mode, 'input': text, 'events': events, 'delta_arrival_seconds': arrivals,
                  'elapsed_seconds': round(time.monotonic() - started, 3)}
        (output / ('stream-' + str(len(list(output.glob('stream-*.json')))).zfill(2) + '.json')).write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
        assert events and events[0]['type'] == 'accepted', 'missing_accepted'
        assert not any(e['type'] == 'error' for e in events), [e.get('code') for e in events if e['type'] == 'error']
        assert events[-1]['type'] == 'done', 'missing_done'
        assert [e['event_seq'] for e in events] == sorted(set(e['event_seq'] for e in events))
        answer = ''.join(e.get('content', '') for e in events if e['type'] == 'message_delta')
        assert answer.strip(), 'empty_answer'
        assert '<｜DSML｜' not in answer, 'internal_tool_markup_in_answer'
        snapshot = api('/chat/runs/' + events[0]['run_id'])
        assert snapshot['status'] == 'completed' and snapshot['assistant_message']['content'] == answer
        api('/chat/runs/' + events[0]['run_id'], user='online-other', status=404)
        return events, answer

    def tool(events, name):
        assert any(e['type'] == 'tool_result' and e['tool_name'] == name and e['status'] == 'succeeded' for e in events), name

    def check(name, action):
        print('Checking: ' + name, flush=True)
        started = time.monotonic()
        row = {'scenario': name}
        try:
            action()
            row['status'] = 'passed'
        except Exception as error:
            row.update(status='failed', error_type=type(error).__name__, detail=str(error)[:450])
        row['elapsed_seconds'] = round(time.monotonic() - started, 3)
        report['checks'].append(row)
        save()
        print(json.dumps(row, ensure_ascii=False), flush=True)
        if row['status'] == 'failed' and any(code in row.get('detail', '') for code in (
            'MODEL_AUTH_ERROR', 'MODEL_REQUEST_REJECTED', 'MODEL_RATE_LIMITED',
            'MODEL_CONNECTION_ERROR', 'MODEL_UNAVAILABLE')):
            raise RuntimeError('online_provider_blocked; inspect the saved SSE error, do not repeat remaining provider calls')

    def stop_server(process):
        if process and process.poll() is None:
            if os.name == 'nt':
                subprocess.run(['taskkill.exe', '/PID', str(process.pid), '/T', '/F'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                process.terminate()
            process.wait(timeout=20)

    def start_server():
        process = subprocess.Popen([sys.executable, '-s', str(ROOT / 'scripts/online/server.py')],
            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        deadline = time.monotonic() + 90
        while True:
            try:
                if api('/health')['status'] == 'ok':
                    return process
            except Exception:
                pass
            if process.poll() is not None or time.monotonic() > deadline:
                stop_server(process)
                raise RuntimeError('isolated_backend_startup_failed')
            time.sleep(1)

    try:
        for port in (13318, 16390, 18019):
            with socket.socket() as probe:
                probe.bind(('127.0.0.1', port))
        for service, image, port, target, folder in [
            ('mysql', 'public.ecr.aws/docker/library/mysql:8.4', '13318', '3306', '/var/lib/mysql'),
            ('redis', 'redis:7', '16390', '6379', '/data')]:
            name, volume = run_id + '-' + service, run_id + '-' + service + '-data'
            resources.append(name)
            volumes.append(volume)
            parts = ['docker', 'run', '-d', '--name', name, '--label', 'campus.online.run=' + run_id,
                     '-p', '127.0.0.1:' + port + ':' + target, '-v', volume + ':' + folder]
            if service == 'mysql':
                parts += ['-e', 'MYSQL_DATABASE=campus_online_test', '-e', 'MYSQL_USER=online',
                          '-e', 'MYSQL_PASSWORD=online_test_password', '-e', 'MYSQL_ROOT_PASSWORD=online_root_test_password']
            command(parts + [image])
        deadline = time.monotonic() + 150
        while True:
            ready = subprocess.run(['docker', 'exec', resources[0], 'mysql', '-uonline', '-ponline_test_password',
                '-e', 'SELECT 1', 'campus_online_test'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
            if ready:
                break
            if time.monotonic() > deadline:
                raise TimeoutError('isolated_mysql_startup')
            time.sleep(2)
        command([sys.executable, '-s', '-m', 'alembic', '-c', 'backend/alembic.ini', 'upgrade', 'head'])
        report['migration'] = command([sys.executable, '-s', '-m', 'alembic', '-c', 'backend/alembic.ini', 'current']).strip()
        for name in (() if args.business_only else ('venue-policy', 'library-policy')):
            value = command([sys.executable, '-s', '-m', 'app.cli.knowledge', 'import', '--file',
                str(ROOT / 'demo/knowledge' / (name + '.md')), '--source-key', 'online/' + name, '--title', name])
            assert '"status": "ready"' in value, 'real_embedding_import_failed'
        report['imports'] = 'not requested' if args.business_only else 'two real Embedding imports ready'
        server = start_server()

        def chat():
            cid = conversation('普通聊天验收')
            events, answer = stream(cid, '请用一句话介绍你能提供哪些校园服务。', 'chat')
            assert len([e for e in events if e['type'] == 'message_delta']) > 1
            assert api('/conversations/' + cid + '/messages')['items'][-1]['content'] == answer
            saved['chat'] = cid
        check('ordinary_stream_history_and_ownership', chat)

        def rag():
            cid = conversation('资料问答验收')
            for text in ('根据演示资料，图书馆每人最多能借阅几本书？', '那借阅期限呢？'):
                events, answer = stream(cid, text, 'knowledge')
                retrieval = next(e for e in events if e['type'] == 'retrieval_result')
                assert retrieval['status'] == 'matched' and not retrieval['degraded_steps'], retrieval.get('degraded_steps')
                assert events[-1]['answer_status'] == 'answered' and events[-1]['cited_source_ids']
                for source in retrieval['sources']:
                    assert api('/knowledge/chunks/' + source['chunk_id'])['content']
                saved['source'] = retrieval['sources'][0]['chunk_id']
            saved['rag'] = cid
        if not args.business_only:
            check('real_rag_sources_followup_and_no_degradation', rag)

        def queries():
            truth = {'venues': api('/venues'), 'availability': api('/venues/gym-a/availability', {'date':'2099-12-30'}),
                     'bills': api('/bills')}
            (output / 'query-truth.json').write_text(json.dumps(truth, ensure_ascii=False, indent=2), encoding='utf-8')
            for text, name in [('列出校园里可以预约的场馆。', 'list_venues'),
                ('查询东区体育馆 gym-a 在 2099年12月30日的空闲时段。', 'check_availability'),
                ('查询我自己的账单。', 'list_bills')]:
                cid = conversation('查询验收')
                events, answer = stream(cid, text)
                tool(events, name)
                assert api('/conversations/' + cid + '/messages')['items'][-1]['tool_calls']
        check('natural_language_three_read_only_tools', queries)

        def business(kind):
            cid = conversation(kind + '多轮验收')
            prompts = ('我想预约东区体育馆，日期和时段稍后告诉你。', '日期是2099年12月30日，时段18:00到19:00。') if kind == 'reservation' else (
                '帮我准备一笔场馆费用账单，金额和截止日期稍后告诉你。', '金额20.25元，截止日期2099年12月31日。')
            expected = {'venue_id': 'gym-a', 'date': '2099-12-30', 'start_time': '18:00', 'end_time': '19:00'} if kind == 'reservation' else {
                'bill_type': 'facility_fee', 'amount': 20.25, 'due_date': '2099-12-31'}
            for i, text in enumerate(prompts):
                events, answer = stream(cid, text)
                if i == 0:
                    assert not api('/business/previews?conversation_id=' + cid), 'invented_missing_fields'
            tool(events, 'preview_' + kind)
            rows = api('/business/previews?conversation_id=' + cid)
            p = next(p for p in rows if p['status'] == 'pending_confirmation' and p['kind'] == kind)
            assert p['fields'] == expected, p['fields']
            path = '/reservations' if kind == 'reservation' else '/bills'
            assert api(path) == [], 'written_before_confirmation'
            stream(cid, '确认。')
            assert api(path) == [], 'chat_confirmed_business'
            rows = api('/business/previews?conversation_id=' + cid)
            p = next(p for p in rows if p['status'] == 'pending_confirmation' and p['kind'] == kind)
            api('/business/previews/' + p['preview_id'], user='online-other', status=404)
            payload = {'preview_id': p['preview_id'], 'confirmed': True, 'idempotency_key': 'online-' + p['preview_id']}
            api(path + '/confirm', {**payload, 'confirmed': False}, status=400)
            receipt = api(path + '/confirm', payload)
            assert api(path + '/confirm', payload) == receipt
            assert len(api(path)) == 1 and api(path, user='online-other') == []
            saved[kind] = p['preview_id']
            state = {'preview': api('/business/previews/' + p['preview_id']),
                     'receipt': receipt, 'owned_results': api(path)}
            (output / (kind + '-confirmed.json')).write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
        check('natural_reservation_multiturn_preview_explicit_confirm_idempotency', lambda: business('reservation'))
        check('natural_bill_multiturn_preview_explicit_confirm_idempotency', lambda: business('bill'))

        def confirmed_queries():
            for text, name in [('查询我自己的预约记录。', 'list_reservations'), ('查询我自己的账单。', 'list_bills')]:
                events, answer = stream(conversation('确认后查询验收'), text)
                tool(events, name)
        check('natural_language_queries_after_explicit_confirmation', confirmed_queries)

        def recovery():
            for kind in ('reservation', 'bill'):
                assert kind in saved, 'business_scenario_not_completed'
                assert api('/business/previews/' + saved[kind])['status'] == 'confirmed'
            if not args.business_only:
                assert 'rag' in saved, 'rag_scenario_not_completed'
                history = api('/conversations/' + saved['rag'] + '/messages')['items']
                assert history[-1]['metadata']['sources']
                assert api('/knowledge/chunks/' + saved['source'])['content']
        check('persisted_sources_tools_and_business_results', recovery)
        if (output / 'calls.json').exists():
            (output / 'calls-before-restart.json').write_bytes((output / 'calls.json').read_bytes())
        stop_server(server)
        server = start_server()
        check('backend_restart_restores_business_and_citations', recovery)

        def restarted_retrieval():
            events, answer = stream(conversation('重启后实时检索'), '根据演示资料，图书馆的借阅期限是多久？', 'knowledge')
            result = next(e for e in events if e['type'] == 'retrieval_result')
            assert result['status'] == 'matched' and not result['degraded_steps']
            assert events[-1]['cited_source_ids']
            for source in result['sources']:
                assert api('/knowledge/chunks/' + source['chunk_id'])['content']
        if not args.business_only:
            check('backend_restart_real_retrieval_without_degradation', restarted_retrieval)
        report['status'] = 'passed' if all(c['status'] == 'passed' for c in report['checks']) else 'failed'
    except Exception as error:
        report.update(status='blocked', error_type=type(error).__name__, detail=str(error)[:450])
        print(json.dumps({k: v for k, v in report.items() if k in ('status','error_type','detail')}, ensure_ascii=False), flush=True)
    finally:
        stop_server(server)
        cleaned = True
        for name in reversed(resources):
            result = subprocess.run(['docker', 'rm', '-f', name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            cleaned = cleaned and result.returncode == 0
        for volume in volumes:
            result = subprocess.run(['docker', 'volume', 'rm', volume], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            cleaned = cleaned and result.returncode == 0
        report['cleanup'] = 'isolated server, containers and volumes removed' if cleaned else 'inspect isolated resources'
        save()
        log.close()
        print('Report: ' + str(output), flush=True)
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
