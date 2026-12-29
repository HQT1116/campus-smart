"""PDF import must preserve page evidence and never publish an unreadable replacement."""
import json
from io import BytesIO

import pytest
from pypdf import PdfWriter

from app.core.errors import AppError
from test_ingestion import ingestion  # shared real SQLite repository and vector boundary


def pdf_bytes(pages=2, password=None):
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    if password:
        writer.encrypt(password)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


class PdfParser:
    fingerprint = {'parser': 'mineru-3.4.5', 'method': 'auto', 'language': 'ch', 'model_revision': 'test'}

    def __init__(self):
        self.calls = 0
        self.error = None

    async def parse(self, source, output):
        from app.adapters.pdf import parse_content_list
        self.calls += 1
        if self.error:
            raise AppError(self.error, 'PDF 解析失败。', 503)
        return parse_content_list([
            {'type': 'text', 'text': '预约规则', 'text_level': 1, 'page_idx': 0},
            {'type': 'text', 'text': '学生需要提前一天预约。', 'page_idx': 0},
            {'type': 'table', 'table_body': '<table><tr><th>场馆</th><th>时长</th></tr><tr><td>体育馆</td><td>两小时</td></tr></table>', 'page_idx': 1},
            {'type': 'equation', 'text': 'x=2', 'page_idx': 1},
        ], page_count=2)


async def test_pdf_import_persists_pages_original_and_skips_duplicate_parse(ingestion):
    service, repo, embedding, vector, root = ingestion
    parser = PdfParser()
    service.pdf_parser = parser
    path = root / 'policy.pdf'
    path.write_bytes(pdf_bytes())
    result = await service.ingest(path, 'pdf/policy', '场馆规则')
    assert result['status'] == 'ready'
    chunks = await repo.version_chunks(result['version_id'])
    assert [(c['page_start'], c['page_end']) for c in chunks] == [(1, 1), (2, 2), (2, 2)]
    assert all(c['line_start'] is None and c['line_end'] is None for c in chunks)
    assert all(c['heading_path'] == ['预约规则'] for c in chunks)
    assert chunks[0]['content'] == '学生需要提前一天预约。'
    assert '| 体育馆 | 两小时 |' in chunks[1]['content']
    assert chunks[0]['next_chunk_id'] == chunks[1]['id']
    archive = service.settings.rag_data_dir / 'versions' / result['version_id']
    assert (archive / 'source.pdf').read_bytes() == path.read_bytes()
    assert json.loads((archive / 'parsed.json').read_text(encoding='utf-8'))['page_count'] == 2
    assert (await service.ingest(path, 'pdf/policy', '场馆规则'))['status'] == 'unchanged'
    assert parser.calls == 1 and len(embedding.calls) == 1


async def test_pdf_parse_failure_keeps_previous_published_version(ingestion):
    service, repo, embedding, vector, root = ingestion
    parser = PdfParser()
    service.pdf_parser = parser
    path = root / 'policy.pdf'
    path.write_bytes(pdf_bytes())
    first = await service.ingest(path, 'pdf/policy', '场馆规则')
    old_ids = list(vector.rows)
    path.write_bytes(pdf_bytes(pages=3))
    parser.error = 'PDF_PARSE_QUALITY_FAILED'
    with pytest.raises(AppError) as error:
        await service.ingest(path, 'pdf/policy', '场馆规则')
    assert error.value.code == 'PDF_PARSE_QUALITY_FAILED'
    assert (await repo.snapshot())['version_ids'] == [first['version_id']]
    assert list(vector.rows) == old_ids
    assert (await repo.status('pdf/policy'))[0]['status'] == 'failed'


async def test_pdf_path_outside_root_never_reaches_parser(ingestion):
    service, repo, embedding, vector, root = ingestion
    parser = PdfParser()
    service.pdf_parser = parser
    path = root.parent / 'private.pdf'
    path.write_bytes(pdf_bytes())
    with pytest.raises(AppError) as error:
        await service.ingest(path, 'private', 'Private')
    assert error.value.code == 'DOCUMENT_PATH_INVALID'
    assert parser.calls == 0 and not embedding.calls


async def test_disguised_pdf_is_rejected_before_parser(ingestion):
    service, repo, embedding, vector, root = ingestion
    service.pdf_parser = PdfParser()
    path = root / 'fake.pdf'
    path.write_bytes(b'plain text disguised as a PDF')
    with pytest.raises(AppError) as error:
        await service.ingest(path, 'fake', 'Fake')
    assert error.value.code == 'PDF_INVALID'
    assert service.pdf_parser.calls == 0 and not embedding.calls


async def test_pdf_merged_pages_and_code_survive_sql_and_vector_boundary(ingestion):
    from app.adapters.pdf import parse_content_list
    service, repo, embedding, vector, root = ingestion
    parser = PdfParser()
    body = '    first = 1\n\n    second = first + 1'
    async def parse(source, output):
        return parse_content_list([
            dict(type='text', text='设计', text_level=1, page_idx=0),
            dict(type='text', text='同章节第一页说明。', page_idx=0),
            dict(type='list', list_items=['同章节第二页步骤。'], page_idx=1),
            dict(type='code', code_body=body, page_idx=1),
        ], 2)
    parser.parse = parse
    service.pdf_parser = parser
    path = root / 'merged.pdf'
    path.write_bytes(pdf_bytes())
    ready = await service.ingest(path, 'merged', '设计资料')
    chunks = await repo.version_chunks(ready['version_id'])
    assert [(c['page_start'], c['page_end']) for c in chunks] == [(1, 2), (2, 2)]
    assert chunks[0]['content'] == '同章节第一页说明。\n\n- 同章节第二页步骤。'
    assert body in chunks[1]['content']
    assert chunks[0]['next_chunk_id'] == chunks[1]['id'] and chunks[1]['previous_chunk_id'] == chunks[0]['id']
    assert vector.rows[chunks[0]['id']]['page_end'] == 2
    archive = service.settings.rag_data_dir / 'versions' / ready['version_id']
    parsed = json.loads((archive / 'parsed.json').read_text(encoding='utf-8'))
    assert parsed['blocks'][-1]['block_type'] == 'code' and parsed['blocks'][-1]['text'] == body
