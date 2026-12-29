import httpx
import pytest

from app.core.config import Settings
from app.mcp_servers.knowledge import create_server
from mcp_helpers import TicketRedis, server_lifespan


class Importer:
    async def upload(self, upload, metadata, key):
        content = await upload.read()
        await upload.close()
        assert content == b"campus rules"
        return {
            "document_id": "doc-1", "version_id": "ver-1", "version": 1,
            "source_key": metadata.source_key, "title": metadata.title,
            "source_url": metadata.source_url, "status": "ready",
            "chunk_count": 1, "error_code": None, "enabled": True, "active": True,
        }

    async def list_documents(self):
        return {"knowledge_base_revision": 1, "items": []}

    async def import_status(self, key):
        return {"import_id": "imp-1", "idempotency_key": key, "document_id": "doc-1",
                "version_id": "ver-1", "version": 1, "source_key": "rules",
                "title": "Rules", "source_url": None, "status": "ready",
                "chunk_count": 1, "error_code": None, "enabled": True, "active": True}


async def test_internal_catalog_requires_service_identity_and_exposes_metadata_only():
    class Repository:
        async def published_catalog(self): return [dict(document_id='d',version_id='v',title='活动资料')]
    class Rag:
        repository=Repository()
    store = __import__('app.adapters.mcp_context',fromlist=['McpInvocationStore']).McpInvocationStore(TicketRedis())
    app=create_server(Settings(_env_file=None,mcp_knowledge_service_token='knowledge-test'),store,None,Rag())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://127.0.0.1:8103') as client:
        assert (await client.get('/api/v1/internal/knowledge/catalog')).status_code==401
        response=await client.get('/api/v1/internal/knowledge/catalog',headers={'Authorization':'Bearer knowledge-test'})
        assert response.status_code==200 and response.json()['data']==[dict(document_id='d',version_id='v',title='活动资料')]

@pytest.mark.asyncio
async def test_internal_import_requires_service_auth_and_supports_multipart():
    cfg = Settings(_env_file=None, mcp_knowledge_service_token="knowledge-test")
    store = __import__('app.adapters.mcp_context', fromlist=['McpInvocationStore']).McpInvocationStore(TicketRedis())
    app = create_server(cfg, store, None, object())
    app.state.knowledge_import = Importer()
    async with server_lifespan(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8103") as client:
            denied = await client.post("/api/v1/internal/knowledge/documents/import")
            assert denied.status_code == 401
            response = await client.post(
                "/api/v1/internal/knowledge/documents/import",
                headers={"Authorization": "Bearer knowledge-test", "Idempotency-Key": "00000000-0000-0000-0000-000000000001"},
                files={"file": ("rules.txt", b"campus rules", "text/plain")},
                data={"source_key": "rules", "title": "Rules"},
            )
            assert response.status_code == 201
            assert response.json()["data"]["status"] == "ready"
            listing = await client.get(
                "/api/v1/internal/knowledge/documents",
                headers={"Authorization": "Bearer knowledge-test"},
            )
            assert listing.status_code == 200
            assert listing.json()["data"]["knowledge_base_revision"] == 1
