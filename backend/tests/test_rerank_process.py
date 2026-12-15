import asyncio
import json
import sys

import pytest

from app.core.config import Settings
from app.core.errors import AppError


async def test_unsupported_subprocess_loop_becomes_structured_rerank_failure(tmp_path, monkeypatch):
    import app.adapters.rerank as module

    async def unsupported(*args, **kwargs):
        raise NotImplementedError

    monkeypatch.setattr(module.asyncio, 'create_subprocess_exec', unsupported)
    adapter = module.LocalReranker(Settings(_env_file=None, rerank_python=sys.executable,
        rerank_model_path=str(tmp_path)))
    try:
        with pytest.raises(AppError) as caught:
            await adapter.start()
        assert caught.value.code == 'RERANK_UNAVAILABLE'
        assert adapter.process is None
        with pytest.raises(AppError) as unavailable:
            await adapter.rank('问题', [{'content': '正文'}])
        assert unavailable.value.code == 'RERANK_UNAVAILABLE'
    finally:
        await adapter.close()


async def test_local_worker_timeout_kills_process_and_cannot_leave_stale_scores(tmp_path, monkeypatch):
    import app.adapters.rerank as module
    worker = tmp_path/'worker.py'
    worker.write_text(chr(10).join(['import sys,time,json', 'print(json.dumps({"ready":True}),flush=True)',
        'for line in sys.stdin:', ' time.sleep(30)', '']), encoding='utf-8')
    original = asyncio.create_subprocess_exec
    processes = []
    async def spawn(*args, **kwargs):
        if args[0] == 'taskkill.exe':
            return await original(*args, **kwargs)
        process = await original(sys.executable, '-s', str(worker), **kwargs)
        processes.append(process)
        return process
    monkeypatch.setattr(module.asyncio, 'create_subprocess_exec', spawn)
    settings = Settings(_env_file=None, rerank_python=sys.executable, rerank_model_path=str(tmp_path), rerank_timeout_seconds=0.05)
    adapter = module.LocalReranker(settings)
    try:
        await adapter.start()
        with pytest.raises(AppError) as caught:
            await adapter.rank('问题', [{'content':'正文'}])
        assert caught.value.code == 'RERANK_UNAVAILABLE'
        assert processes[0].returncode is not None
    finally:
        await adapter.close()
