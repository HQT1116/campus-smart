"""Real adapters with acceptance counters; no keys or prompt logging."""
from collections import Counter
import json
import os
from pathlib import Path
import sys
from time import monotonic

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from app.adapters.llm import OpenAIModel
from app.core.config import Settings
from app.core.errors import AppError

OUTPUT = Path(os.environ['ONLINE_ACCEPTANCE_OUTPUT']).resolve()
counts, records = Counter(), []


def save():
    (OUTPUT / 'calls.json').write_text(json.dumps(
        {'counts': dict(counts), 'records': records}, ensure_ascii=False, indent=2), encoding='utf-8')


def count(name):
    counts[name] += 1
    save()
    if sum(counts.values()) > 60:
        raise AppError('ACCEPTANCE_CALL_LIMIT', '验收调用次数已到上限。', 503)


class RealModel(OpenAIModel):
    async def stream(self, messages):
        count('model_stream')
        source = super().stream(messages)
        try:
            async for chunk in source:
                yield chunk
        finally:
            await source.aclose()

    async def rewrite(self, query, history):
        count('model_rewrite')
        started = monotonic()
        result = await super().rewrite(query, history)
        records.append({'kind': 'rewrite', 'result': result.model_dump(),
                        'elapsed_seconds': round(monotonic() - started, 3)})
        save()
        return result

    async def decide_tools(self, messages, definitions):
        count('model_decision')
        result = await super().decide_tools(messages, definitions)
        records.append({'kind': 'decision', 'calls': [
            {'tool_name': call.name, 'fields': sorted(call.arguments)} for call in result.calls]})
        save()
        return result

    async def summarize(self, messages):
        count('model_summary')
        return await super().summarize(messages)


if __name__ == '__main__':
    import app.adapters.embedding as embedding_module
    import app.adapters.rerank as rerank_module
    import app.adapters.lexical as lexical_module
    OriginalEmbedding = embedding_module.OpenAIEmbedding
    OriginalReranker = rerank_module.LocalReranker
    OriginalLexical = lexical_module.BM25Retriever

    class RealEmbedding(OriginalEmbedding):
        async def embed(self, texts):
            count('embedding_batch')
            return await super().embed(texts)

    class RealReranker(OriginalReranker):
        async def rank(self, query, rows):
            count('local_rerank')
            return await super().rank(query, rows)

    class RealLexical(OriginalLexical):
        async def query(self, query, snapshot, top_n):
            count('bm25_query')
            return await super().query(query, snapshot, top_n)

    embedding_module.OpenAIEmbedding = RealEmbedding
    rerank_module.LocalReranker = RealReranker
    lexical_module.BM25Retriever = RealLexical
    from app.main import create_app
    import uvicorn
    settings = Settings()
    app = create_app(settings, llm=RealModel(settings))
    save()
    uvicorn.run(app, host='127.0.0.1', port=18019, access_log=False)
