"""Real local index and SQL, HTTP provider substitute. Never contacts paid services."""
import json
from uuid import uuid4
import httpx
from app.adapters.database import Database
from app.adapters.embedding import OpenAIEmbedding
from app.adapters.vector import ChromaVectorStore
from app.core.config import Settings
from app.models.chat import Base
from app.repositories.knowledge import KnowledgeRepository
from app.services.ingestion import IngestionService
from app.services.rag import RagService
from app.adapters.lexical import BM25Retriever
from app.main import create_app
from app.adapters.llm import ModelChunk
import pytest
from test_pdf_ingestion import PdfParser, pdf_bytes


@pytest.mark.parametrize('document_type', ['markdown', 'pdf'])
@pytest.mark.parametrize('enhanced', [False, True])
async def test_import_retrieve_stream_restore_update_and_disable(tmp_path, document_type, enhanced):
    root=tmp_path/'import'
    root.mkdir()
    settings=Settings(_env_file=None,mysql_url=f"sqlite+aiosqlite:///{tmp_path/'data.db'}",
        rag_import_root=root,rag_data_dir=tmp_path/'rag',chroma_persist_dir=tmp_path/'chroma',
        embedding_base_url='https://embedding.invalid/v1',embedding_api_key='fake',
        embedding_model='test-model',embedding_dimensions=2,rag_max_cosine_distance=0.2,
        rag_bm25_enabled=enhanced,rag_neighbors_enabled=enhanced)
    database=Database(settings.mysql_url)
    async with database.engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    def provider(request):
        inputs=json.loads(request.content)['input']
        return httpx.Response(200,json={'object':'list','model':'test-model',
            'data':[{'object':'embedding','index':i,'embedding':[1.0,0.0]} for i in range(len(inputs))],
            'usage':{'prompt_tokens':10,'total_tokens':10}})
    embedding=OpenAIEmbedding(settings,http_client=httpx.AsyncClient(transport=httpx.MockTransport(provider)))
    vector=ChromaVectorStore(settings)
    repo=KnowledgeRepository(database,settings)
    pdf_parser = PdfParser() if document_type == 'pdf' else None
    importer=IngestionService(repo,embedding,vector,settings,pdf_parser=pdf_parser)
    path=root/('rules.pdf' if pdf_parser else 'rules.md')
    if pdf_parser:
        path.write_bytes(pdf_bytes())
    else:
        path.write_text('# 体育馆\n## 预约\n需要提前一天预约。',encoding='utf-8')
    first=await importer.ingest(path,'sports/rules','体育馆规则')
    lexical=BM25Retriever(repo) if enhanced else None
    rag=RagService(repo,embedding,vector,settings,lexical=lexical)
    retrieval=await rag.retrieve('提前多久预约')
    assert retrieval['status']=='matched' and retrieval['items'][0]['version_id']==first['version_id']
    if enhanced:
        assert any('bm25_score' in row and 'rrf_score' in row for row in retrieval['items'])
    chunk_id=retrieval['items'][0]['id']
    class Model:
        async def stream(self,messages):
            assert any('需要提前一天预约' in m['content'] for m in messages)
            yield ModelChunk(content='提前一天预约。[S1]')
            yield ModelChunk(finish_reason='stop')
        async def summarize(self,messages):
            return '咨询体育馆规则'
    app=create_app(settings,llm=Model(),rag=rag)
    app.state.knowledge_repo=repo
    try:
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
                cid=(await client.post('/api/v1/conversations',json={})).json()['data']['conversation_id']
                response=await client.post('/api/v1/chat/stream',json={'conversation_id':cid,
                    'client_request_id':str(uuid4()),'message':'提前多久预约','answer_mode':'knowledge'})
                events=[json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
                assert events[-1]['type']=='done'
                assert (await client.get('/api/v1/knowledge/chunks/'+chunk_id)).status_code==200
                if pdf_parser:
                    path.write_bytes(pdf_bytes(pages=3))
                else:
                    path.write_text('# 体育馆\n## 预约\n需要提前两天预约。',encoding='utf-8')
                second=await importer.ingest(path,'sports/rules','体育馆规则')
                assert (await rag.retrieve('预约'))['items'][0]['version_id']==second['version_id']
                history=(await client.get(f'/api/v1/conversations/{cid}/messages')).json()['data']['items']
                assert history[-1]['metadata']['sources'][0]['version_id']==first['version_id']
                if pdf_parser:
                    assert history[-1]['metadata']['sources'][0]['page_start'] == 1
                    assert history[-1]['metadata']['sources'][0]['line_start'] is None
                old=(await client.get('/api/v1/knowledge/chunks/'+chunk_id)).json()['data']
                assert old['version_status']=='retired'
                await repo.disable('sports/rules')
                assert (await rag.retrieve('预约'))['status']=='no_evidence'
                assert (await client.get('/api/v1/knowledge/chunks/'+chunk_id)).status_code==404
    finally:
        await embedding.close()
        await vector.close()
        if lexical:
            await lexical.close()
        await database.close()
