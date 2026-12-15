"""Deterministic HTTP substitute used only in isolated delivery acceptance.

No outbound requests, model quality claims, prompt logging, or business execution.
"""
import json
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from time import sleep

counts = Counter()
lock = Lock()


def record(name):
    with lock:
        counts[name] += 1


def vector(text):
    if any(word in text for word in ('体育馆', '预约', '场馆')):
        return [1.0, 0.0, 0.0, 0.0]
    if any(word in text for word in ('图书馆', '借阅')):
        return [0.0, 1.0, 0.0, 0.0]
    return [0.0, 0.0, 1.0, 0.0]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send_json(self, status, body):
        content = json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        if self.path == '/health':
            self.send_json(200, {'status': 'ok'})
        elif self.path == '/stats':
            with lock:
                snapshot = dict(counts)
            self.send_json(200, snapshot)
        else:
            self.send_json(404, {'error': 'not_found'})

    def do_POST(self):
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 1_000_000:
                self.send_json(400, {'error': 'invalid_size'})
                return
            body = json.loads(self.rfile.read(size))
            if self.path == '/v1/embeddings':
                record('embedding')
                self.send_json(200, {'object': 'list', 'model': 'delivery-embedding',
                    'data': [{'object': 'embedding', 'index': i, 'embedding': vector(value)}
                             for i, value in enumerate(body['input'])],
                    'usage': {'prompt_tokens': 1, 'total_tokens': 1}})
            elif self.path == '/rerank':
                record('rerank')
                self.send_json(200, {'results': [{'index': i, 'relevance_score': 1.0 / (i + 1)}
                    for i in range(len(body['documents']))]})
            elif self.path == '/v1/chat/completions':
                self.chat(body)
            else:
                self.send_json(404, {'error': 'not_found'})
        except (ValueError, KeyError, TypeError):
            self.send_json(400, {'error': 'invalid_request'})

    def chat(self, body):
        messages = body['messages']
        current = next((m['content'] for m in reversed(messages) if m['role'] == 'user'), '')
        if '[delivery:auth-error]' in current:
            record('auth_error')
            self.send_json(401, {'error': {'message': 'delivery authentication failure'}})
            return
        base = {'id': 'delivery', 'created': 1, 'model': 'delivery-substitute'}
        if body.get('stream'):
            record('stream')
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            knowledge = any('本轮检索资料' in str(m.get('content', '')) for m in messages)
            pieces = ['演示回答：', '需要提前一天预约。[S1]' if knowledge else '请核对页面中的模拟业务结果。']
            for piece in pieces:
                payload = {**base, 'object': 'chat.completion.chunk',
                    'choices': [{'index': 0, 'delta': {'content': piece}, 'finish_reason': None}]}
                self.wfile.write(('data: ' + json.dumps(payload, ensure_ascii=False)).encode() + bytes([10, 10]))
                self.wfile.flush()
                sleep(0.35)
            payload = {**base, 'object': 'chat.completion.chunk',
                'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]}
            self.wfile.write(('data: ' + json.dumps(payload)).encode() + bytes([10, 10]) + b'data: [DONE]' + bytes([10, 10]))
            self.wfile.flush()
            return
        message = {'role': 'assistant', 'content': '可以回答。'}
        reason = 'stop'
        if body.get('tools'):
            record('decision')
            last_user = max(i for i, row in enumerate(messages) if row['role'] == 'user')
            already_called = any(row['role'] == 'tool' for row in messages[last_user + 1:])
            if not already_called:
                name, args = 'list_venues', {}
                if '[delivery:bill-start]' in current:
                    name, args = 'preview_bill', {'bill_type': 'facility_fee'}
                elif '[delivery:bill-finish]' in current:
                    name, args = 'preview_bill', {'amount': 20.25, 'due_date': '2099-12-31'}
                message = {'role': 'assistant', 'content': None, 'tool_calls': [
                    {'id': 'delivery_call', 'type': 'function', 'function':
                        {'name': name, 'arguments': json.dumps(args)}}]}
                reason = 'tool_calls'
        elif messages and 'rewritten_query' in str(messages[0].get('content', '')):
            record('rewrite')
            query = json.loads(current)['question']
            message['content'] = json.dumps({'rewritten_query': query, 'needs_clarification': False}, ensure_ascii=False)
        else:
            record('summary')
        self.send_json(200, {**base, 'object': 'chat.completion',
            'choices': [{'index': 0, 'message': message, 'finish_reason': reason}]})


if __name__ == '__main__':
    ThreadingHTTPServer(('0.0.0.0', 9000), Handler).serve_forever()
