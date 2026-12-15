"""Container configuration must preserve the explicit RAG evidence threshold gate."""
import pytest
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
