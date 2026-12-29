"""Container configuration must preserve the explicit RAG evidence threshold gate."""
import pytest
from pathlib import Path
from pydantic import ValidationError

from app.core.config import Settings


def test_disabled_rag_accepts_empty_optional_threshold_from_container_environment(monkeypatch):
    monkeypatch.setenv('RAG_MAX_COSINE_DISTANCE', '')
    settings = Settings(_env_file=None, rag_enabled=False)
    assert settings.rag_max_cosine_distance is None


def test_enabled_rag_still_requires_an_explicit_threshold(monkeypatch):
    monkeypatch.setenv('RAG_MAX_COSINE_DISTANCE', '')
    with pytest.raises(ValidationError, match='Enabled RAG requires'):
        Settings(_env_file=None, rag_enabled=True, embedding_base_url='https://embedding.invalid/v1',
                 embedding_api_key='fake', embedding_model='test')


def test_relative_rag_paths_are_rooted_at_project_directory(monkeypatch):
    monkeypatch.setenv('RAG_DATA_DIR', '.data/rag')
    monkeypatch.setenv('RAG_IMPORT_ROOT', '.data/rag/import')
    monkeypatch.setenv('CHROMA_PERSIST_DIR', '.data/rag/chroma')
    settings = Settings(_env_file=None)

    assert settings.rag_data_dir == (Path(__file__).resolve().parents[2] / '.data/rag')
    assert settings.rag_import_root == (Path(__file__).resolve().parents[2] / '.data/rag/import')
    assert settings.chroma_persist_dir == (Path(__file__).resolve().parents[2] / '.data/rag/chroma')
