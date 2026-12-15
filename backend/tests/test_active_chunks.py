import pytest
from test_ingestion import ingestion


async def test_bm25_corpus_contains_only_active_enabled_versions(ingestion):
    service, repo, _, _, root = ingestion
    path = root / 'rules.md'
    path.write_text('需要提前一天预约。', encoding='utf-8')
    first = await service.ingest(path, 'rules', '规则')
    path.write_text('需要提前两天预约。', encoding='utf-8')
    second = await service.ingest(path, 'rules', '规则')
    rows = await repo.active_chunks([first['version_id'], second['version_id']], 100)
    assert {r['version_id'] for r in rows} == {second['version_id']}
    await repo.disable('rules')
    assert await repo.active_chunks([second['version_id']], 100) == []
