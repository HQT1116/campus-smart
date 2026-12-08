import hashlib

import pytest
from app.services.rag import RagService
from app.core.config import Settings
from app.core.errors import AppError


def settings(**overrides):
    return Settings(_env_file=None, rag_max_cosine_distance=0.4, **overrides)


def chunk(id='c1', content='图书馆周一开放。', **overrides):
    return dict(id=id, chunk_id=id, document_id='d1', version_id='v1', version=1, title='图书馆',
        content=content, content_hash=hashlib.sha256(content.encode()).hexdigest(), heading_path=['开放时间'],
        line_start=1, line_end=2, source_url=None, **overrides)


class Repository:
    def __init__(self, config, rows=None):
        self.config = config
        self.rows = rows if rows is not None else [chunk()]
        self.revision = 1
        self.calls = 0
        self.change = False
    async def snapshot(self):
        self.calls += 1
        if self.change:
            self.revision += 1
        return {'revision': self.revision, 'version_ids': ['v1'], 'profile': self.config.embedding_profile}
    async def chunks(self, ids):
        return [c for c in self.rows if c['id'] in ids]
    async def chunk(self, id):
        return self.rows[0]


class Embedding:
    async def embed(self, texts):
        return [[1, 2]]


class Vector:
    def __init__(self, rows):
        self.rows = rows
    async def query(self, vector, versions, top_n):
        assert versions == ['v1']
        return self.rows


def service(config=None, rows=None, distance=0.1):
    config = config or settings()
    repository = Repository(config, rows)
    vector = Vector([dict(id=c['id'], version_id=c['version_id'], content_hash=c['content_hash'], distance=distance) for c in repository.rows])
    return RagService(repository, Embedding(), vector, config), repository, vector


async def test_retrieval_returns_only_actual_budgeted_sources_and_context():
    rag, _, _ = service(rows=[chunk(), chunk('c2', content='其他内容')])
    result = await rag.retrieve('开放时间？')
    assert result['status'] == 'matched'
    assert result['knowledge_base_revision'] == 1
    assert len(result['sources']) == 2
    assert result['sources'][0]['source_id'] == 'S1'
    assert '[S1]' in result['context']
    assert '图书馆周一开放。' in result['context']
    tiny = await rag.retrieve('开放时间？', context_budget=1)
    assert tiny['status'] == 'no_evidence'
    assert tiny['sources'] == []


async def test_distance_gate_and_duplicate_content():
    rag, _, _ = service(distance=0.8)
    assert (await rag.retrieve('问题'))['status'] == 'no_evidence'
    rag, _, _ = service(rows=[chunk(), chunk('c2')])
    assert len((await rag.retrieve('问题'))['sources']) == 1


async def test_corrupt_index_or_original_is_an_error():
    rag, repository, vector = service()
    vector.rows[0]['content_hash'] = 'incorrect'
    with pytest.raises(AppError) as error:
        await rag.retrieve('问题')
    assert error.value.code == 'KNOWLEDGE_INDEX_INCONSISTENT'
    vector.rows[0]['content_hash'] = repository.rows[0]['content_hash']
    repository.rows[0]['content'] = 'tampered'
    with pytest.raises(AppError):
        await rag.retrieve('问题')


async def test_changed_revision_is_retried_once_then_fails():
    rag, repository, _ = service()
    repository.change = True
    with pytest.raises(AppError) as error:
        await rag.retrieve('问题')
    assert error.value.code == 'KNOWLEDGE_CHANGED'
    assert repository.calls == 4


def test_citations_require_known_source_and_at_least_one_reference():
    rag, _, _ = service()
    sources = [{'source_id': 'S1'}]
    assert rag.validate_citations('周一开放。[S1]', sources) == ['S1']
    for text in ('周一开放。', '周一开放。[S2]', '周一开放。[S1] [S99]'):
        with pytest.raises(AppError) as error:
            rag.validate_citations(text, sources)
        assert error.value.code == 'RAG_CITATION_INVALID'


async def test_profile_mismatch_refuses_retrieval():
    rag, repository, _ = service()
    repository.config = Settings(_env_file=None, embedding_model='other')
    with pytest.raises(AppError) as error:
        await rag.retrieve('问题')
    assert error.value.code == 'EMBEDDING_PROFILE_MISMATCH'


async def test_published_versions_without_any_vectors_is_corruption():
    rag,repository,vector=service()
    vector.rows=[]
    with pytest.raises(AppError) as error:
        await rag.retrieve('问题')
    assert error.value.code=='KNOWLEDGE_INDEX_INCONSISTENT'


async def test_retrieval_preserves_candidates_for_final_prompt_selection():
    rows=[chunk(f'c{i}',content=f'candidate {i}') for i in range(7)]
    rag,_,_=service(config=settings(rag_top_k=1),rows=rows)
    result=await rag.retrieve('question')
    assert len(result['items'])==7
