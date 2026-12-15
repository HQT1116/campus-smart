"""Replaceable HTTP and isolated local cross-encoder adapters."""
import asyncio
import json
import logging
import math
import os
from pathlib import Path
import subprocess

import httpx

from app.core.errors import AppError
from app.adapters.pdf import _terminate

log = logging.getLogger(__name__)


def validate_scores(values, count):
    if (not isinstance(values, list) or len(values) != count or
        any(type(v) not in (int, float) or not math.isfinite(v) for v in values)):
        raise AppError('RERANK_RESPONSE_INVALID', '重排服务返回格式无效。', 503)
    return values


class HTTPReranker:
    def __init__(self, settings, http_client=None):
        self.settings = settings
        self.client = http_client or httpx.AsyncClient(timeout=settings.rerank_timeout_seconds)

    async def start(self):
        pass

    async def rank(self, query, rows):
        headers = {}
        if self.settings.rerank_api_key.get_secret_value():
            headers['Authorization'] = 'Bearer ' + self.settings.rerank_api_key.get_secret_value()
        try:
            async with asyncio.timeout(self.settings.rerank_timeout_seconds):
                async with self.client.stream('POST', self.settings.rerank_base_url.rstrip('/') + '/rerank',
                    headers=headers, json={'model': self.settings.rerank_model, 'query': query,
                    'documents': [row['content'] for row in rows], 'top_n': len(rows)}) as response:
                    response.raise_for_status()
                    body = bytearray()
                    async for part in response.aiter_bytes():
                        body.extend(part)
                        if len(body) > 65536:
                            raise ValueError('Oversized response')
            results = json.loads(body)['results']
            indexed = {}
            if not isinstance(results, list):
                raise ValueError('Invalid results')
            for row in results:
                index = row['index']
                if type(index) is not int or not 0 <= index < len(rows) or index in indexed:
                    raise ValueError('Invalid index')
                indexed[index] = row['relevance_score']
            if len(indexed) != len(rows):
                raise ValueError('Incomplete result')
            return validate_scores([indexed[i] for i in range(len(rows))], len(rows))
        except (httpx.HTTPError, TimeoutError):
            raise AppError('RERANK_UNAVAILABLE', '重排服务暂时不可用。', 503) from None
        except (ValueError, TypeError, KeyError):
            raise AppError('RERANK_RESPONSE_INVALID', '重排服务返回格式无效。', 503) from None

    async def close(self):
        await self.client.aclose()


class LocalReranker:
    def __init__(self, settings):
        self.settings = settings
        self.process = None
        self.lock = asyncio.Lock()

    async def _read(self):
        data = await self.process.stdout.readline()
        if not data or len(data) > 65536:
            raise ValueError('Invalid worker response')
        return json.loads(data)

    async def _stop(self):
        if self.process is not None:
            await _terminate(self.process)
            self.process = None

    async def _start(self):
        if self.process is not None and self.process.returncode is None:
            return
        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}
        async with asyncio.timeout(self.settings.rerank_startup_timeout_seconds):
            self.process = await asyncio.create_subprocess_exec(self.settings.rerank_python, '-s',
                str(Path(__file__).with_name('rerank_worker.py')), self.settings.rerank_model_path,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                env={**os.environ, 'PYTHONNOUSERSITE': '1', 'HF_HUB_OFFLINE': '1', 'TOKENIZERS_PARALLELISM': 'false'},
                **options)
            if await self._read() != {'ready': True}:
                raise ValueError('Worker unavailable')

    async def start(self):
        async with self.lock:
            try:
                await self._start()
            except asyncio.CancelledError:
                await asyncio.shield(self._stop())
                raise
            except NotImplementedError:
                await self._stop()
                log.warning('rerank_subprocess_unsupported use_single_worker_without_reload=true')
                raise AppError('RERANK_UNAVAILABLE', '当前事件循环不支持本地重排进程；Windows 请使用单 worker 并去掉 --reload。', 503) from None
            except (OSError, ValueError, TimeoutError):
                await self._stop()
                raise AppError('RERANK_UNAVAILABLE', '本地重排环境不可用。', 503) from None

    async def rank(self, query, rows):
        async with self.lock:
            try:
                # Startup is done during application lifespan; do not load a cold model in a request.
                if self.process is None or self.process.returncode is not None:
                    raise ValueError('Worker not ready')
                payload = json.dumps({'query': query, 'documents': [row['content'] for row in rows]}, ensure_ascii=False)
                if len(payload.encode('utf-8')) > 128000:
                    raise ValueError('Input too large')
                async with asyncio.timeout(self.settings.rerank_timeout_seconds):
                    self.process.stdin.write(payload.encode('utf-8') + bytes([10]))
                    await self.process.stdin.drain()
                    result = await self._read()
                return validate_scores(result['scores'], len(rows))
            except asyncio.CancelledError:
                await asyncio.shield(self._stop())
                raise
            except (OSError, ValueError, KeyError, TimeoutError, AppError):
                await self._stop()
                raise AppError('RERANK_UNAVAILABLE', '本地重排暂时不可用。', 503) from None

    async def close(self):
        async with self.lock:
            await self._stop()
