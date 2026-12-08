from types import SimpleNamespace
from datetime import timedelta

import pytest

from app.adapters.database import Database
from app.core.errors import AppError
from app.models.chat import Base, utcnow
from app.models.knowledge import KnowledgeVersion
from app.repositories.knowledge import KnowledgeRepository
from app.services.ingestion import IngestionService, chunk_text


class Embedding:
    def __init__(self):
        self.calls = []
        self.fail = False

    async def embed(self, texts):
        self.calls.append(texts)
        if self.fail:
            raise AppError('EMBEDDING_UNAVAILABLE', '向量化暂不可用。', 503)
        return [[1.0, 0.5] for _ in texts]


class Vector:
    def __init__(self):
        self.rows = {}
        self.fail_verify = False

    async def upsert(self, chunks, vectors):
        self.rows.update({c['id']: c for c in chunks})

    async def verify(self, ids):
        return not self.fail_verify and all(i in self.rows for i in ids)

    async def delete_version(self, version_id):
        self.rows = {k: v for k, v in self.rows.items() if v['version_id'] != version_id}


@pytest.fixture
async def ingestion(tmp_path):
    root = tmp_path / 'imports'
    root.mkdir()
    settings = SimpleNamespace(
        rag_import_root=root, rag_data_dir=tmp_path / 'data', rag_knowledge_base_id='campus-public',
        rag_chunk_target_chars=100, rag_chunk_max_chars=150, rag_chunk_overlap_chars=20,
        embedding_batch_size=16, embedding_profile='test-profile',
        rag_import_timeout_seconds=5, rag_import_lease_seconds=20,
    )
    database = Database(f'sqlite+aiosqlite:///{tmp_path / "knowledge.db"}')
    async with database.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    repo = KnowledgeRepository(database, settings)
    embedding, vector = Embedding(), Vector()
    service = IngestionService(repo, embedding, vector, settings)
    yield service, repo, embedding, vector, root
    await database.close()


async def test_import_records_original_lines_and_duplicate_skips_embedding(ingestion):
    service, repo, embedding, vector, root = ingestion
    path = root / 'policy.md'
    path.write_text('# 体育馆\n\n## 预约规则\n每次最多预约两小时。\n请提前一天申请。\n', encoding='utf-8')
    result = await service.ingest(path, 'sports/policy', '场馆规则', 'https://campus.example/policy')
    assert result['status'] == 'ready' and result['chunk_count'] >= 1
    snapshot = await repo.snapshot()
    assert snapshot['revision'] == 1 and snapshot['version_ids'] == [result['version_id']]
    chunks = await repo.chunks(list(vector.rows))
    assert any('每次最多预约两小时。' in c['content'] and c['line_start'] <= 4 <= c['line_end']
               and c['heading_path'] == ['体育馆', '预约规则'] for c in chunks)
    calls = len(embedding.calls)
    duplicate = await service.ingest(path, 'sports/policy', '场馆规则', 'https://campus.example/policy')
    assert duplicate['status'] == 'unchanged' and duplicate['version_id'] == result['version_id']
    assert len(embedding.calls) == calls


async def test_failed_cleanup_remains_recoverable_and_leaves_published_versions(ingestion):
    service,repo,embedding,vector,root=ingestion
    path=root/'cleanup.txt'
    path.write_text('original',encoding='utf-8')
    ready=await service.ingest(path,'cleanup','Policy')
    pending=await repo.begin_import('crashed','Crashed',None,'hash','pipeline',{})
    async with repo.db.session() as s,s.begin():
        row=await s.get(KnowledgeVersion,pending['version_id'])
        row.import_lease_expires_at=utcnow()-timedelta(seconds=30)
    # An ordinary import marks the expired version failed. It must still be cleanable later.
    await service.ingest(path,'cleanup','Policy')
    assert pending['version_id'] in await repo.recover_expired()
    assert pending['version_id'] in await repo.recover_expired()
    assert ready['version_id'] not in await repo.recover_expired()


@pytest.mark.parametrize('code,calls',[('EMBEDDING_REQUEST_REJECTED',1),('EMBEDDING_RESPONSE_INVALID',1),
    ('EMBEDDING_AUTH_ERROR',1),('EMBEDDING_RATE_LIMITED',2),('EMBEDDING_UNAVAILABLE',2)])
async def test_import_retries_only_transient_embedding_failures(ingestion,code,calls):
    service,repo,embedding,vector,root=ingestion
    path=root/'retry.txt'
    path.write_text('policy',encoding='utf-8')
    seen=[]
    async def reject(texts):
        seen.append(texts)
        raise AppError(code,'provider rejected',503)
    embedding.embed=reject
    with pytest.raises(AppError):
        await service.ingest(path,'retry','Policy')
    assert len(seen)==calls


async def test_failed_new_version_keeps_published_evidence_and_cleans_vectors(ingestion):
    service, repo, embedding, vector, root = ingestion
    path = root / 'policy.txt'
    path.write_text('旧版规则。', encoding='utf-8')
    first = await service.ingest(path, 'policy', '规则')
    old_ids = list(vector.rows)
    path.write_text('新版规则。', encoding='utf-8')
    vector.fail_verify = True
    with pytest.raises(AppError) as error:
        await service.ingest(path, 'policy', '规则')
    assert error.value.code == 'KNOWLEDGE_INDEX_INCONSISTENT'
    assert (await repo.snapshot())['version_ids'] == [first['version_id']]
    assert list(vector.rows) == old_ids
    assert (await repo.chunk(old_ids[0]))['content'] == '旧版规则。'


async def test_retired_version_readable_until_document_disabled(ingestion):
    service, repo, embedding, vector, root = ingestion
    path = root / 'policy.txt'
    path.write_text('旧规则。', encoding='utf-8')
    await service.ingest(path, 'policy', '规则')
    old_id = next(iter(vector.rows))
    path.write_text('新规则。', encoding='utf-8')
    await service.ingest(path, 'policy', '规则')
    assert (await repo.chunk(old_id))['version_status'] == 'retired'
    await repo.disable('policy')
    assert (await repo.snapshot())['version_ids'] == []
    with pytest.raises(AppError) as error:
        await repo.chunk(old_id)
    assert error.value.status == 404


@pytest.mark.parametrize(('name', 'raw', 'code'), [
    ('bad.txt', b'\xff\xfe', 'DOCUMENT_ENCODING_INVALID'),
    ('empty.md', b'  \n', 'DOCUMENT_EMPTY'),
    ('bad.py', b'hello', 'DOCUMENT_TYPE_UNSUPPORTED'),
])
async def test_invalid_document_does_not_publish(ingestion, name, raw, code):
    service, repo, embedding, vector, root = ingestion
    path = root / name
    path.write_bytes(raw)
    with pytest.raises(AppError) as error:
        await service.ingest(path, 'policy', '规则')
    assert error.value.code == code
    assert (await repo.snapshot())['version_ids'] == []


async def test_path_outside_import_root_is_rejected(ingestion):
    service, repo, embedding, vector, root = ingestion
    path = root.parent / 'private.txt'
    path.write_text('private', encoding='utf-8')
    with pytest.raises(AppError) as error:
        await service.ingest(path, 'policy', '规则')
    assert error.value.code == 'DOCUMENT_PATH_INVALID'


async def test_live_lease_returns_existing_and_expired_import_cannot_publish(ingestion):
    service, repo, embedding, vector, root = ingestion
    first = await repo.begin_import('policy', '规则', None, 'hash', 'pipeline', {})
    second = await repo.begin_import('policy', '规则', None, 'different', 'pipeline', {})
    assert second['status'] == 'processing' and second['version_id'] == first['version_id']
    async with repo.db.session() as s, s.begin():
        row = await s.get(KnowledgeVersion, first['version_id'])
        row.import_lease_expires_at = utcnow() - timedelta(seconds=1)
    await repo.recover_expired()
    with pytest.raises(AppError) as error:
        await repo.publish(first['version_id'])
    assert error.value.code == 'IMPORT_LEASE_EXPIRED'
    assert (await repo.snapshot())['version_ids'] == []


def test_long_markdown_table_preserves_rows_and_repeats_header():
    header = '| 场馆 | 开放时间 |'
    separator = '| --- | --- |'
    rows = [f'| 场馆{index} | 每周一至周五早上九点至晚上八点 |' for index in range(10)]
    chunks = chunk_text('\n'.join(['# 开放时间', header, separator, *rows]), True, 90, 130, 20)
    assert len(chunks) > 1
    for chunk in chunks:
        lines = chunk['content'].splitlines()
        assert lines[:2] == [header, separator]
        assert all(line in rows for line in lines[2:])
        assert len(chunk['content']) <= 130
    assert [line for chunk in chunks for line in chunk['content'].splitlines()[2:]] == rows


def test_table_adjacent_to_prose_still_preserves_complete_rows():
    rows = ['| 项目 | 规则 |', '| --- | --- |'] + [f'| 项目{i} | 请提前一天预约并携带校园卡 |' for i in range(8)]
    chunks = chunk_text('\n'.join(['以下为预约规则：', *rows, '请遵守场馆秩序。']), True, 90, 130, 20)
    table_chunks = [chunk for chunk in chunks if '| 项目 |' in chunk['content']]
    assert len(table_chunks) > 1
    assert [line for chunk in table_chunks for line in chunk['content'].splitlines()[2:]] == rows[2:]
    assert any(chunk['content'] == '以下为预约规则：' for chunk in chunks)
    assert any(chunk['content'] == '请遵守场馆秩序。' for chunk in chunks)


@pytest.mark.parametrize('source_url', ['javascript:alert(1)', 'https://user:secret@example.com/policy'])
async def test_unsafe_source_url_rejected(ingestion, source_url):
    service, repo, embedding, vector, root = ingestion
    path = root / 'policy.txt'
    path.write_text('规则。', encoding='utf-8')
    with pytest.raises(AppError) as error:
        await service.ingest(path, 'policy', '规则', source_url)
    assert error.value.code == 'DOCUMENT_METADATA_INVALID'


async def test_embedding_outage_never_exposes_staging_chunks(ingestion):
    service, repo, embedding, vector, root = ingestion
    path = root / 'policy.txt'
    path.write_text('规则。', encoding='utf-8')
    embedding.fail = True
    with pytest.raises(AppError) as error:
        await service.ingest(path, 'policy', '规则')
    assert error.value.code == 'EMBEDDING_UNAVAILABLE'
    status = (await repo.status('policy'))[0]
    assert status['status'] == 'failed'
    unpublished = await repo.version_chunks(status['version_id'])
    with pytest.raises(AppError) as hidden:
        await repo.chunk(unpublished[0]['id'])
    assert hidden.value.status == 404


async def test_transient_import_embedding_failure_retries_once(ingestion):
    service,repo,embedding,vector,root=ingestion
    path=root/'policy.txt'
    path.write_text('预约规则。',encoding='utf-8')
    calls=[]
    original=embedding.embed
    async def transient(texts):
        calls.append(texts)
        if len(calls)==1:
            raise AppError('EMBEDDING_RATE_LIMITED','稍后重试',503)
        return await original(texts)
    embedding.embed=transient
    assert (await service.ingest(path,'policy','规则'))['status']=='ready'
    assert len(calls)==2


async def test_active_document_limit_is_enforced_before_publication(ingestion):
    from app.models.knowledge import KnowledgeDocument
    from uuid import uuid4
    service,repo,embedding,vector,root=ingestion
    path=root/'policy.txt'
    path.write_text('规则。',encoding='utf-8')
    await service.ingest(path,'first','规则')
    async with repo.db.session() as s,s.begin():
        s.add_all([KnowledgeDocument(id=str(uuid4()),knowledge_base_id=repo.base_id,source_key=f'existing-{i}',
            title='规则',active_version_id='active',enabled=True) for i in range(99)])
    with pytest.raises(AppError) as error:
        await service.ingest(path,'one-too-many','规则')
    assert error.value.code=='KNOWLEDGE_DOCUMENT_LIMIT'


async def test_publish_response_failure_keeps_committed_vectors(ingestion):
    service, repo, embedding, vector, root = ingestion
    path = root / 'policy.txt'
    path.write_text('规则。', encoding='utf-8')
    publish = repo.publish

    async def lose_response(version_id):
        await publish(version_id)
        raise ConnectionError('response lost')

    repo.publish = lose_response
    result = await service.ingest(path, 'policy', '规则')
    assert result['status'] == 'ready'
    assert (await repo.snapshot())['version_ids'] == [result['version_id']]
    assert len(vector.rows) == 1


async def test_import_timeout_marks_failed_and_keeps_previous_version(ingestion):
    import asyncio
    service, repo, embedding, vector, root = ingestion
    path = root / 'policy.txt'
    path.write_text('旧规则。', encoding='utf-8')
    first = await service.ingest(path, 'policy', '规则')
    path.write_text('新规则。', encoding='utf-8')
    service.settings.rag_import_timeout_seconds = 0.01

    async def wait_forever(texts):
        await asyncio.sleep(1)

    embedding.embed = wait_forever
    with pytest.raises(AppError) as error:
        await service.ingest(path, 'policy', '规则')
    assert error.value.code == 'DOCUMENT_PARSE_TIMEOUT'
    assert (await repo.snapshot())['version_ids'] == [first['version_id']]
    assert (await repo.status('policy'))[0]['status'] == 'failed'
