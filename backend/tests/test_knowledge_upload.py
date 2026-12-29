from types import SimpleNamespace

import httpx
import pytest

from app.adapters.database import Database
from app.core.config import Settings
from app.core.errors import AppError
from app.main import create_app
from app.models.chat import Base
from app.schemas.knowledge_upload import UploadMetadata
from app.services.knowledge_upload import KnowledgeUploadService


class FakeIngestion:
    def __init__(self):
        self.calls = []

    async def ingest(self, path, source_key, title, source_url=None):
        self.calls.append((path, source_key, title, source_url))
        assert path.exists()
        return {
            "document_id": "doc-1", "version_id": "ver-1", "version": 1,
            "status": "ready", "chunk_count": 2, "error_code": None,
        }


@pytest.fixture
async def upload_service(tmp_path):
    root = tmp_path / "imports"
    root.mkdir()
    settings = SimpleNamespace(rag_import_root=root, rag_upload_max_bytes=32)
    ingestion = FakeIngestion()
    service = KnowledgeUploadService(ingestion, None, settings)
    yield service, ingestion, root


async def test_upload_uses_generated_path_and_removes_temporary_file(upload_service):
    service, ingestion, root = upload_service
    class File:
        filename = "rules.txt"
        def __init__(self): self.closed = False; self.blocks = [b"rules"]
        async def read(self, size): return self.blocks.pop(0) if self.blocks else b""
        async def close(self): self.closed = True

    file = File()
    result = await service.upload(file, UploadMetadata(source_key="rules", title="Rules"))
    assert result["status"] == "ready"
    assert file.closed and not list(root.iterdir())
    assert ingestion.calls[0][1:] == ("rules", "Rules", None)


async def test_upload_rejects_unsupported_and_over_limit(upload_service):
    service, _, _ = upload_service

    class File:
        def __init__(self, filename, block): self.filename, self.blocks = filename, [block]
        async def read(self, size): return self.blocks.pop(0) if self.blocks else b""
        async def close(self): pass

    with pytest.raises(AppError) as unsupported:
        await service.upload(File("rules.docx", b"x"), UploadMetadata(source_key="rules", title="Rules"))
    assert unsupported.value.code == "DOCUMENT_TYPE_UNSUPPORTED"
    with pytest.raises(AppError) as too_large:
        await service.upload(File("rules.txt", b"x" * 33), UploadMetadata(source_key="rules", title="Rules"))
    assert too_large.value.code == "DOCUMENT_LIMIT_EXCEEDED"


async def test_upload_rejects_empty_file(upload_service):
    service, _, _ = upload_service

    class File:
        filename = "rules.txt"
        async def read(self, size): return b""
        async def close(self): pass

    with pytest.raises(AppError) as error:
        await service.upload(File(), UploadMetadata(source_key="rules", title="Rules"))
    assert error.value.code == "DOCUMENT_EMPTY"


def test_upload_metadata_rejects_unsafe_source_url():
    with pytest.raises(ValueError):
        UploadMetadata(source_key="rules", title="Rules", source_url="javascript:alert(1)")


@pytest.mark.asyncio
async def test_upload_endpoint_returns_stable_status_and_list_endpoint(tmp_path):
    settings = Settings(_env_file=None, mysql_url=f"sqlite+aiosqlite:///{tmp_path / 'app.db'}", rag_enabled=True,
        embedding_base_url='https://embedding.invalid/v1', embedding_api_key='test-key',
        embedding_model='test-model', rag_max_cosine_distance=.7)
    app = create_app(settings, rag=object())
    async with app.state.database.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    class Service:
        async def upload(self, file, metadata):
            await file.close()
            return {"document_id": "doc-1", "version_id": "ver-1", "version": 1,
                    "source_key": metadata.source_key, "title": metadata.title,
                    "source_url": metadata.source_url, "status": "ready",
                    "chunk_count": 1, "error_code": None, "enabled": True, "active": True}

    app.state.knowledge_upload = Service()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/api/v1/knowledge/documents/upload",
                files={"file": ("rules.txt", b"Rules", "text/plain")},
                data={"source_key": "rules", "title": "Rules"})
            assert response.status_code == 201
            assert response.json()["data"]["status"] == "ready"
            listing = await client.get("/api/v1/knowledge/documents")
            assert listing.status_code == 200 and listing.json()["data"]["items"] == []
    await app.state.database.close()
