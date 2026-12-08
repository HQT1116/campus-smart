import logging

import pytest
from app.adapters.vector import ChromaVectorStore
from app.core.config import Settings
from app.core.errors import AppError


class Collection:
    def __init__(self):
        self.records = {}
        self.query_args = None
    def upsert(self, ids, embeddings, metadatas):
        self.records.update({id: (v, m) for id, v, m in zip(ids, embeddings, metadatas)})
    def get(self, ids, include):
        found = [id for id in ids if id in self.records]
        return {'ids': found, 'embeddings': [self.records[id][0] for id in found]}
    def query(self, **kwargs):
        self.query_args = kwargs
        return {'ids': [['c1']], 'distances': [[0.1]], 'metadatas': [[self.records['c1'][1]]]}
    def delete(self, where):
        self.deleted = where


class Client:
    def __init__(self):
        self.collection = Collection()
    def get_or_create_collection(self, **kwargs):
        self.options = kwargs
        self.collection.metadata=kwargs['metadata']
        self.collection.configuration=kwargs['configuration']
        return self.collection
    def get_collection(self, **kwargs):
        return self.collection


async def test_vector_filters_visible_versions_and_never_embeds_documents(tmp_path):
    settings = Settings(_env_file=None, chroma_persist_dir=tmp_path, embedding_dimensions=2)
    client = Client()
    store = ChromaVectorStore(settings, client=client)
    try:
        await store.upsert([{'id': 'c1', 'version_id': 'v1', 'document_id': 'd1', 'content_hash': 'hash'}], [[1, 2]])
        assert await store.verify(['c1'])
        items = await store.query([1, 2], ['v1', 'v2'], 5)
        assert items == [{'id': 'c1', 'distance': 0.1, 'content_hash': 'hash', 'version_id': 'v1'}]
        where = client.collection.query_args['where']
        assert {'version_id': {'$in': ['v1', 'v2']}} in where['$and']
        assert client.options['embedding_function'] is None
        assert client.options['configuration']['hnsw']['space'] == 'cosine'
        assert await store.query([1, 2], [], 5) == []
        await store.delete_version('v1')
        assert client.collection.deleted['$and'][1] == {'version_id': 'v1'}
    finally:
        await store.close()


async def test_vector_verification_detects_missing_or_bad_vectors(tmp_path):
    client = Client()
    store = ChromaVectorStore(Settings(_env_file=None, chroma_persist_dir=tmp_path, embedding_dimensions=2), client=client)
    try:
        await store.upsert([{'id':'c1','document_id':'d1','version_id':'v1','content_hash':'hash'}],[[1,2]])
        with pytest.raises(AppError) as error:
            await store.verify(['missing'])
        assert error.value.code == 'KNOWLEDGE_INDEX_INCONSISTENT'
        with pytest.raises(AppError):
            await store.upsert([{'id': 'c1'}], [[0, 0]])
    finally:
        await store.close()


async def test_real_chroma_cosine_visibility_and_delete(tmp_path):
    pytest.importorskip('chromadb')
    store = ChromaVectorStore(Settings(_env_file=None, chroma_persist_dir=tmp_path, embedding_dimensions=2))
    chunks = [{'id': 'c1', 'document_id': 'd1', 'version_id': 'v1', 'content_hash': 'hash1'},
              {'id': 'c2', 'document_id': 'd1', 'version_id': 'v2', 'content_hash': 'hash2'}]
    try:
        await store.upsert(chunks, [[1.0, 0.0], [0.0, 1.0]])
        assert await store.verify(['c1', 'c2'])
        hits = await store.query([1.0, 0.0], ['v2'], 5)
        assert [hit['id'] for hit in hits] == ['c2']
        assert hits[0]['distance'] == pytest.approx(1.0)
        await store.delete_version('v2')
        assert await store.query([1.0, 0.0], ['v2'], 5) == []
        assert [hit['id'] for hit in await store.query([1.0, 0.0], ['v1'], 5)] == ['c1']
    finally:
        await store.close()


async def test_query_missing_persistent_collection_is_dependency_failure(tmp_path):
    store=ChromaVectorStore(Settings(_env_file=None,chroma_persist_dir=tmp_path,embedding_dimensions=2))
    try:
        with pytest.raises(AppError) as caught:
            await store.query([1.0,0.0],['published-version'],5)
        assert caught.value.code=='VECTOR_STORE_UNAVAILABLE'
    finally:
        await store.close()


async def test_cleanup_missing_collection_is_idempotent(tmp_path):
    store=ChromaVectorStore(Settings(_env_file=None,chroma_persist_dir=tmp_path,embedding_dimensions=2))
    try:
        await store.delete_version('never-published')
        await store.delete_version('never-published')
    finally:
        await store.close()


async def test_existing_wrong_collection_profile_is_rejected(tmp_path):
    import chromadb
    import hashlib
    settings=Settings(_env_file=None,chroma_persist_dir=tmp_path,embedding_dimensions=2)
    client=chromadb.PersistentClient(path=str(tmp_path))
    name='kb-'+hashlib.sha256(settings.rag_knowledge_base_id.encode()).hexdigest()[:12]+'-'+settings.embedding_profile[:32]
    client.create_collection(name=name,embedding_function=None,configuration={'hnsw':{'space':'l2'}},
        metadata={'knowledge_base_id':settings.rag_knowledge_base_id,'embedding_profile':'wrong'})
    store=ChromaVectorStore(settings)
    try:
        with pytest.raises(AppError) as caught:
            await store.query([1.0,0.0],['published'],5)
        assert caught.value.code=='EMBEDDING_PROFILE_MISMATCH'
    finally:
        await store.close()


async def test_vector_dependency_failure_logs_cause_and_keeps_contract(tmp_path, caplog):
    class BrokenClient:
        def get_collection(self, **kwargs):
            raise RuntimeError('chroma persistence lock at index.sqlite3')

    store = ChromaVectorStore(Settings(_env_file=None, chroma_persist_dir=tmp_path, embedding_dimensions=2), client=BrokenClient())
    try:
        with caplog.at_level(logging.WARNING, logger='app.adapters.vector'):
            with pytest.raises(AppError) as caught:
                await store.query([1.0, 0.0], ['published-version'], 5)
        assert caught.value.code == 'VECTOR_STORE_UNAVAILABLE'
        assert 'vector_store_call_failed' in caplog.text
        assert 'RuntimeError' in caplog.text
        assert 'chroma persistence lock' in caplog.text
    finally:
        await store.close()
