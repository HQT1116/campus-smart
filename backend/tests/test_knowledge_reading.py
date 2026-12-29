import hashlib

import pytest

from app.core.config import Settings
from app.core.errors import AppError
from app.services.rag import RagService


def chunk(i, heading=None, content=None):
    text = content or f'正文{i}'
    return dict(id=f'c{i}', document_id='d', version_id='v', version=1, title='技术方案',
        content=text, content_hash=hashlib.sha256(text.encode()).hexdigest(), chunk_index=i,
        heading_path=heading or ['方案'], line_start=i + 1, line_end=i + 1, source_url=None)

class Repository:
    def __init__(self): self.rows = [chunk(0), chunk(1, ['方案', '细节']), chunk(2, ['附录'])]
    async def snapshot(self): return dict(revision=1, version_ids=['v'], profile='test')
    async def chunk(self, identity):
        return next(row for row in self.rows if row['id'] == identity)
    async def document_chunks(self, version_id, *, offset=0, limit=10, heading_path=None, around=None):
        rows = [r for r in self.rows if r['version_id'] == version_id]
        if heading_path is not None: rows = [r for r in rows if r['heading_path'][:len(heading_path)] == heading_path]
        if around is not None: rows = [r for r in rows if abs(r['chunk_index'] - around) <= 2]
        return rows[offset:offset + limit], len(rows)

def rag():
    return RagService(Repository(), None, None, Settings(_env_file=None))

async def test_section_read_includes_subsections_and_continues_without_skipping():
    service = rag()
    first = await service.read(dict(anchor_chunk_id='c0', mode='section', limit=1))
    assert [r['id'] for r in first['items']] == ['c0']
    assert first['has_more'] and first['next_offset'] == 1 and first['total'] == 2
    second = await service.read(dict(anchor_chunk_id='c0', mode='section', offset=1, limit=1))
    assert [r['id'] for r in second['items']] == ['c1'] and not second['has_more']

async def test_neighbors_cross_headings_and_document_read_keeps_order():
    result = await rag().read(dict(anchor_chunk_id='c1', mode='neighbors'))
    assert [r['id'] for r in result['items']] == ['c0', 'c1', 'c2']

async def test_read_budget_does_not_advance_over_omitted_content():
    result = await rag().read(dict(anchor_chunk_id='c0', mode='document', context_budget=1))
    assert result['items'] == [] and result['truncated']
    assert result['has_more'] and result['next_offset'] == 0

async def test_read_rejects_inactive_version_and_corrupt_body():
    service = rag()
    service.repository.rows[0]['version_id'] = 'old'
    with pytest.raises(AppError) as error:
        await service.read(dict(anchor_chunk_id='c0', mode='document'))
    assert error.value.code == 'KNOWLEDGE_NOT_FOUND'
    service = rag()
    service.repository.rows[0]['content'] = 'corrupt'
    with pytest.raises(AppError) as error:
        await service.read(dict(anchor_chunk_id='c0', mode='document'))
    assert error.value.code == 'KNOWLEDGE_INDEX_INCONSISTENT'

async def test_outline_is_navigation_without_body_evidence():
    result = await rag().read(dict(anchor_chunk_id='c0', mode='outline'))
    assert result['items'] == [] and result['outline'][0]['heading_path'] == ['方案']

async def test_read_invalid_parameters_are_structured():
    with pytest.raises(AppError) as error:
        await rag().read(dict(anchor_chunk_id='c0', mode='document', limit=50))
    assert error.value.code == 'TOOL_ARGUMENTS_INVALID'


async def test_shared_reader_follows_document_pages_and_keeps_evidence():
    from app.services.knowledge_reading import KnowledgeReadingService
    class Base:
        calls = []
        async def retrieve(self, query, *args, **kwargs):
            return dict(revision=1, items=[chunk(1)], sources=[], degraded_steps=[])
        async def read(self, args):
            self.calls.append(args)
            return dict(document_id='d', version_id='v', knowledge_base_revision=1,
                items=[chunk(0), chunk(1), chunk(2)], outline=[], total=3, next_offset=3,
                has_more=False, truncated=False)
    base = Base()
    reader = KnowledgeReadingService(base, None, Settings(_env_file=None))
    result = await reader.retrieve('总结整篇文档')
    assert [r['id'] for r in result['items']] == ['c0', 'c1', 'c2']
    assert base.calls[0]['mode'] == 'document'
    assert result['sources'][0]['chunk_id'] == 'c0'


async def test_shared_reader_optional_failure_preserves_successful_search():
    from app.services.knowledge_reading import KnowledgeReadingService
    class Base:
        async def retrieve(self, query, *args, **kwargs):
            return dict(revision=1, items=[chunk(0)], sources=[], degraded_steps=[])
        async def read(self, args):
            raise AppError('TOOL_TIMEOUT', '阅读超时', 503)
    result = await KnowledgeReadingService(Base(), None, Settings(_env_file=None)).retrieve('文档中的方案')
    assert result['items'][0]['id'] == 'c0'
    assert '未完成' in result['reading_scope']


async def test_reader_model_cannot_read_unseen_document_anchor():
    from app.services.knowledge_reading import KnowledgeReadingService
    class Base:
        async def retrieve(self, query, *args, **kwargs):
            return dict(revision=1, items=[chunk(0)], sources=[], degraded_steps=[])
        async def read(self, args):
            pytest.fail('Unobserved anchor must not be read')
    class Model:
        async def decide_knowledge_reading(self, payload):
            return dict(action='document', anchor_chunk_id='unseen')
    result = await KnowledgeReadingService(Base(), Model(), Settings(_env_file=None)).retrieve('文档里的方案')
    assert result['items'][0]['id'] == 'c0'
    assert '未完成' in result['reading_scope']


async def test_shared_reader_preserves_seed_when_expansion_exceeds_capacity():
    from app.services.knowledge_reading import KnowledgeReadingService
    class Base:
        async def retrieve(self, query, *args, **kwargs):
            return dict(revision=1, items=[chunk(99)], sources=[])
        async def read(self, args):
            return dict(document_id='d', version_id='v', knowledge_base_revision=1,
                items=[chunk(i) for i in range(10)], outline=[], total=100,next_offset=10,has_more=True,truncated=False)
    result=await KnowledgeReadingService(Base(),None,Settings(_env_file=None)).retrieve('完整内容')
    assert 'c99' in {r['id'] for r in result['items']}
    assert len(result['items']) <= 10 and '未完成' in result['reading_scope']


async def test_optional_unexpected_read_failure_does_not_discard_search_evidence():
    from app.services.knowledge_reading import KnowledgeReadingService
    class Base:
        async def retrieve(self, query, *args, **kwargs): return dict(revision=1,items=[chunk(0)],sources=[])
        async def read(self, args): raise ConnectionError('offline')
    result=await KnowledgeReadingService(Base(),None,Settings(_env_file=None)).retrieve('方案')
    assert result['items'][0]['id']=='c0' and '未完成' in result['reading_scope']


async def test_expanded_evidence_fits_runtime_wire_budget_and_reports_truncation():
    import json
    from app.services.knowledge_reading import KnowledgeReadingService
    class Base:
        async def retrieve(self, query, *args, **kwargs): return dict(revision=1,items=[chunk(9,content='正文'*400)],sources=[])
        async def read(self, args):
            return dict(document_id='d',version_id='v',knowledge_base_revision=1,
                items=[chunk(i,content='正文'*400) for i in range(10)],
                outline=[],total=10,next_offset=10,has_more=False,truncated=False)
    result=await KnowledgeReadingService(Base(),None,Settings(_env_file=None)).retrieve('整篇文档')
    assert len(json.dumps(dict(items=result['items'],sources=result['sources']),ensure_ascii=False).encode())<=9000
    assert 'c9' in {r['id'] for r in result['items']} and '未完成' in result['reading_scope']


@pytest.mark.parametrize('code,status',[('RESOURCE_FORBIDDEN',403),('KNOWLEDGE_CHANGED',409),('KNOWLEDGE_NOT_FOUND',404)])
async def test_optional_read_never_masks_revoked_authorization_or_version(code,status):
    from app.services.knowledge_reading import KnowledgeReadingService
    class Base:
        async def retrieve(self, query, *args, **kwargs): return dict(revision=1,items=[chunk(0)],sources=[])
        async def read(self, args): raise AppError(code,'已撤销',status)
    with pytest.raises(AppError) as error:
        await KnowledgeReadingService(Base(),None,Settings(_env_file=None)).retrieve('方案')
    assert error.value.code==code


async def test_reader_secondary_search_is_forced_to_observed_document():
    from app.services.knowledge_reading import KnowledgeReadingService
    class Base:
        calls=[]
        async def retrieve(self,query,**kwargs):
            self.calls.append((query,kwargs))
            return dict(revision=1,items=[chunk(0 if len(self.calls)==1 else 1)],sources=[])
        async def read(self,args): pytest.fail('Model requested only a search')
    class Model:
        calls=0
        async def decide_knowledge_reading(self,payload):
            self.calls+=1
            return dict(action='search',query='详细的实施步骤') if self.calls==1 else dict(action='finish')
    base=Base()
    result=await KnowledgeReadingService(base,Model(),Settings(_env_file=None)).retrieve('方案')
    assert base.calls[1]==('详细的实施步骤',{'document_id':'d'})
    assert {r['id'] for r in result['items']}=={'c0','c1'}
