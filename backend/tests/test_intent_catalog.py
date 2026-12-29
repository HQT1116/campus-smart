import json
import pytest

from app.services.intent_catalog import PublishedCatalog


async def test_catalog_is_bounded_cached_and_contains_only_safe_metadata():
    class Repo:
        calls=0
        async def published_catalog(self):
            self.calls+=1
            return [dict(document_id=str(i),version_id='v',title='文档'*120,content='禁止包含正文') for i in range(100)]
    repo=Repo(); catalog=PublishedCatalog(repo)
    first=await catalog.get(); second=await catalog.get()
    assert first == second and repo.calls == 1
    assert 0 < len(first) <= 20 and len(json.dumps(first,ensure_ascii=False)) <= 2400
    assert all(set(row)=={'document_id','version_id','title'} for row in first)


async def test_catalog_failure_does_not_cache_fake_empty_success():
    class Repo:
        async def published_catalog(self): raise RuntimeError('database unavailable')
    with pytest.raises(RuntimeError): await PublishedCatalog(Repo()).get()
