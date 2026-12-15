import asyncio
import hashlib

import pytest

from app.core.errors import AppError
from test_rag import chunk, settings, Repository, Embedding, Vector


def test_bm25_finds_chinese_and_exact_codes_without_returning_unrelated_rows():
    from app.adapters.lexical import BM25Index
    rows = [chunk('a', '体育馆预约需要校园卡，编号 A-2026-12。'),
            chunk('b', '图书馆周末开放。'), chunk('c', '体育馆运动规则。')]
    index = BM25Index(rows)
    hits = index.query('A-2026-12 校园卡', 20)
    assert hits[0]['id'] == 'a'
    assert hits[0]['coverage'] == 1.0
    assert 'b' not in [hit['id'] for hit in hits]
    assert index.query('不存在的 ZX-99999', 20) == []


def test_rrf_uses_ranks_and_counts_each_chunk_once_per_branch():
    from app.services.retrieval import reciprocal_rank_fusion
    result = reciprocal_rank_fusion([['a', 'b', 'a'], ['b', 'c']])
    assert [row['id'] for row in result] == ['b', 'a', 'c']
    assert result[0]['rrf_score'] == pytest.approx(1/62 + 1/61)


async def test_lexical_cache_rebuilds_for_revision_and_never_serves_old_versions():
    from app.adapters.lexical import BM25Retriever
    class Repo:
        async def active_chunks(self, versions, limit):
            return [chunk(versions[0], '校园卡预约规则', **{'knowledge_base_id': 'public'})]
    retriever = BM25Retriever(Repo())
    try:
        first = await retriever.query('校园卡', {'revision': 1, 'version_ids': ['v1'], 'profile': 'p'}, 20)
        second = await retriever.query('校园卡', {'revision': 2, 'version_ids': ['v2'], 'profile': 'p'}, 20)
        assert first[0]['id'] == 'v1' and second[0]['id'] == 'v2'
    finally:
        await retriever.close()


class Lexical:
    def __init__(self, rows, fail=False):
        self.rows, self.fail = rows, fail
    async def query(self, query, snapshot, top_n):
        if self.fail:
            raise AppError('BM25_UNAVAILABLE', 'keyword unavailable', 503)
        return [dict(id=c['id'], version_id=c['version_id'], content_hash=c['content_hash'],
                     bm25_score=3.0, coverage=1.0) for c in self.rows]


def hybrid(rows=None, **kwargs):
    from app.services.rag import RagService
    if kwargs.get('rag_rerank_enabled'):
        kwargs.update(rerank_provider='local', rerank_python='test-python', rerank_model_path='test-model')
    cfg = settings(rag_bm25_enabled=True, **kwargs)
    repo = Repository(cfg, rows)
    vector = Vector([dict(id=c['id'], version_id=c['version_id'], content_hash=c['content_hash'],
                         distance=0.8) for c in repo.rows])
    return RagService(repo, Embedding(), vector, cfg, lexical=Lexical(repo.rows)), repo, vector


async def test_hybrid_recovers_keyword_candidate_outside_dense_gate():
    rag, _, _ = hybrid()
    result = await rag.retrieve('图书馆开放时间')
    assert result['status'] == 'matched'
    assert result['items'][0]['bm25_score'] == 3.0
    assert result['items'][0]['rrf_score'] > 0


async def test_single_branch_failure_only_degrades_when_other_has_qualified_evidence():
    rag, _, vector = hybrid()
    async def broken(*args):
        raise AppError('EMBEDDING_TIMEOUT', 'dense failed', 503)
    vector.query = broken
    result = await rag.retrieve('开放')
    assert result['degraded_steps'] == ['dense_unavailable']
    rag.lexical.rows = []
    with pytest.raises(AppError) as caught:
        await rag.retrieve('开放')
    assert caught.value.code == 'EMBEDDING_TIMEOUT'


async def test_keyword_threshold_and_corrupt_keyword_results_are_not_evidence():
    rag, repo, _ = hybrid(rag_bm25_min_score=4.0)
    assert (await rag.retrieve('开放'))['status'] == 'no_evidence'
    repo.rows[0]['content'] = 'tampered'
    with pytest.raises(AppError) as caught:
        await rag.retrieve('开放')
    assert caught.value.code == 'KNOWLEDGE_INDEX_INCONSISTENT'


async def test_reranking_changes_order_and_failure_retains_fusion_order():
    rag, _, _ = hybrid(rows=[chunk('a', 'A规则'), chunk('b', 'B规则')], rag_rerank_enabled=True)
    class Reranker:
        async def rank(self, query, rows):
            return [0.1, 0.9]
    rag.reranker = Reranker()
    assert (await rag.retrieve('规则'))['items'][0]['id'] == 'b'
    async def failed(*args):
        raise AppError('RERANK_UNAVAILABLE', 'unavailable', 503)
    rag.reranker.rank = failed
    result = await rag.retrieve('规则')
    assert result['items'][0]['id'] == 'a'
    assert result['degraded_steps'] == ['rerank_unavailable']


async def test_neighbor_expansion_does_not_cross_version_or_section():
    seed = chunk('seed', '需要提前一天预约。', chunk_index=1, previous_chunk_id='prev', next_chunk_id='next')
    prev = chunk('prev', '需要校园卡。', chunk_index=0)
    nxt = chunk('next', '其他章节', chunk_index=2)
    nxt['heading_path'] = ['其他章节']
    rag, repo, _ = hybrid(rows=[seed], rag_neighbors_enabled=True)
    repo.rows.extend([prev, nxt])
    rag.lexical.rows = [seed]
    result = await rag.retrieve('预约')
    assert [c['id'] for c in result['items']] == ['seed', 'prev']
    assert result['items'][1]['neighbor_of'] == 'seed'
    prev['version_id'] = 'retired-version'
    assert [c['id'] for c in (await rag.retrieve('预约'))['items']] == ['seed']


async def test_rewrite_only_changes_retrieval_query_and_clarification_skips_recall():
    from app.schemas.knowledge import QueryRewrite
    rag, _, _ = hybrid(rag_rewrite_enabled=True)
    class Rewrite:
        async def rewrite(self, query, history):
            return QueryRewrite(rewritten_query='图书馆周末开放吗？', needs_clarification=False)
    rag.rewriter = Rewrite()
    result = await rag.retrieve('那周末呢？', history=[{'role':'user','content':'图书馆开放时间？'}])
    assert result['original_query'] == '那周末呢？'
    assert result['retrieval_query'] == '图书馆周末开放吗？'
    async def clarify(*args):
        return QueryRewrite(rewritten_query='请说明具体场所', needs_clarification=True)
    rag.rewriter.rewrite = clarify
    result = await rag.retrieve('那里呢？', history=[{'role':'user','content':'你好'}])
    assert result['needs_clarification'] and result['items'] == []


async def test_rewrite_failure_falls_back_to_original_query():
    rag, _, _ = hybrid(rag_rewrite_enabled=True)
    class Broken:
        async def rewrite(self, *args):
            raise AppError('MODEL_TIMEOUT', 'timeout', 503)
    rag.rewriter = Broken()
    result = await rag.retrieve('原问题', history=[{'role':'user','content':'前一个问题'}])
    assert result['retrieval_query'] == '原问题'
    assert result['degraded_steps'] == ['rewrite_unavailable']


async def test_revision_changes_during_rerank_retries_without_rewriting_twice():
    rag, repo, _ = hybrid(rag_rerank_enabled=True)
    class Reranker:
        calls = 0
        async def rank(self, query, rows):
            self.calls += 1
            if self.calls == 1:
                repo.revision += 1
            return [0.5] * len(rows)
    rag.reranker = Reranker()
    result = await rag.retrieve('开放')
    assert result['revision'] == 2 and rag.reranker.calls == 2


async def test_bm25_timeout_falls_back_to_dense_but_does_not_hide_permission_errors():
    rag, _, vector = hybrid(rag_bm25_timeout_seconds=0.01)
    vector.rows[0]['distance'] = 0.1
    async def slow(*args):
        await asyncio.sleep(1)
    rag.lexical.query = slow
    assert (await rag.retrieve('开放'))['degraded_steps'] == ['bm25_unavailable']
    async def denied(*args):
        raise AppError('KNOWLEDGE_NOT_FOUND', 'denied', 404)
    rag.lexical.query = denied
    with pytest.raises(AppError) as caught:
        await rag.retrieve('开放')
    assert caught.value.status == 404


@pytest.mark.parametrize('field,value', [('distance', 'invalid'), ('bm25_score', True), ('coverage', float('nan'))])
async def test_malformed_branch_scores_fail_with_structured_error(field, value):
    rag, _, vector = hybrid()
    if field == 'distance':
        vector.rows[0][field] = value
    else:
        async def invalid(*args):
            row = rag.lexical.rows[0]
            return [dict(id=row['id'], version_id='v1', content_hash=row['content_hash'],
                         bm25_score=value if field == 'bm25_score' else 3.0,
                         coverage=value if field == 'coverage' else 1.0)]
        rag.lexical.query = invalid
    with pytest.raises(AppError) as caught:
        await rag.retrieve('开放')
    assert caught.value.code == 'KNOWLEDGE_INDEX_INCONSISTENT'


async def test_empty_dense_result_rechecks_revision_before_declaring_corruption():
    rag, repo, vector = hybrid()
    calls = []
    async def switching(*args):
        calls.append(1)
        if len(calls) == 1:
            repo.revision += 1
            return []
        return vector.rows
    vector.query = switching
    result = await rag.retrieve('开放')
    assert result['revision'] == 2 and len(calls) == 2


async def test_malformed_branch_structure_is_reported_as_index_error():
    rag, _, vector = hybrid()
    vector.rows = [{'distance': 0.1}]
    with pytest.raises(AppError) as caught:
        await rag.retrieve('开放')
    assert caught.value.code == 'KNOWLEDGE_INDEX_INCONSISTENT'


async def test_retrieval_audit_reports_steps_counts_and_degradation_without_body(caplog):
    import logging
    rag, _, _ = hybrid(rag_rerank_enabled=True)
    caplog.set_level(logging.INFO, logger='app.services.rag')
    result = await rag.retrieve('private-question-123')
    assert {'dense', 'bm25', 'rerank', 'total'} <= result['timings_ms'].keys()
    assert 'rerank_unavailable' in caplog.text
    assert 'candidate_count=1' in caplog.text
    assert 'private-question-123' not in caplog.text and '图书馆周一开放' not in caplog.text
