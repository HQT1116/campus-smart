import asyncio
import sys
from types import SimpleNamespace

import pytest

from app.core.errors import AppError
from test_pdf_ingestion import pdf_bytes


def test_mineru_normalization_preserves_heading_table_formula_and_physical_page():
    from app.adapters.pdf import parse_content_list
    result = parse_content_list([
        {'type': 'text', 'text': '办事指南', 'text_level': 1, 'page_idx': 0},
        {'type': 'text', 'text': '借阅', 'text_level': 2, 'page_idx': 1},
        {'type': 'text', 'text': '最多借五本。', 'page_idx': 1},
        {'type': 'list', 'list_items': ['携带校园卡', '当日办理'], 'page_idx': 1},
        {'type': 'equation', 'text': 'a+b=c', 'page_idx': 1},
        {'type': 'table', 'table_body': '<table><tr><th>类型</th><th>天数</th></tr><tr><td rowspan="2">图书</td><td>30</td></tr><tr><td>60</td></tr></table>', 'page_idx': 2},
    ], page_count=3)
    assert result.blocks[2].heading_path == ['办事指南', '借阅']
    assert result.blocks[2].page_start == 2
    assert result.blocks[3].text.splitlines() == ['- 携带校园卡', '- 当日办理']
    assert result.blocks[4].text == 'a+b=c'
    assert '| 图书 | 60 |' in result.blocks[5].text
    assert result.blocks[5].block_type == 'table'


def test_pdf_heading_paths_keep_siblings_when_mineru_skips_heading_levels():
    from app.adapters.pdf import parse_content_list
    document = parse_content_list([
        {'type': 'text', 'text': '体育馆', 'text_level': 2, 'page_idx': 0},
        {'type': 'text', 'text': '预约要求', 'text_level': 4, 'page_idx': 0},
        {'type': 'text', 'text': '提前一天预约。', 'page_idx': 0},
        {'type': 'text', 'text': '图书馆', 'text_level': 2, 'page_idx': 1},
        {'type': 'text', 'text': '最多借五本。', 'page_idx': 1},
    ], page_count=2)
    assert document.blocks[2].heading_path == ['体育馆', '预约要求']
    assert document.blocks[4].heading_path == ['图书馆']


def test_mineru_ignores_empty_text_blocks_when_page_has_real_content():
    from app.adapters.pdf import parse_content_list

    document = parse_content_list([
        {'type': 'text', 'text': '', 'page_idx': 0},
        {'type': 'text', 'text': '真实正文', 'page_idx': 0},
    ], page_count=1)

    assert [block.text for block in document.blocks] == ['真实正文']


@pytest.mark.parametrize('items,code', [
    ([{'type': 'text', 'text': 'no page'}], 'PDF_PARSE_INVALID'),
    ([{'type': 'text', 'text': 'x', 'page_idx': 2}], 'PDF_PARSE_INVALID'),
    ([{'type': 'text', 'text': 'x', 'page_idx': 1}, {'type': 'text', 'text': 'y', 'page_idx': 0}], 'PDF_PARSE_INVALID'),
    ([{'type': 'text', 'text': 'x', 'page_idx': True}], 'PDF_PARSE_INVALID'),
    ([{'type': 'table', 'table_body': '', 'page_idx': 0}], 'PDF_PARSE_QUALITY_FAILED'),
    ([{'type': 'text', 'text': '����', 'page_idx': 0}], 'PDF_PARSE_QUALITY_FAILED'),
    ([{'type': 'image', 'img_path': 'scan.jpg', 'page_idx': 0}], 'PDF_PARSE_QUALITY_FAILED'),
    ([{'type': 'new-unsupported-body', 'page_idx': 0}], 'PDF_PARSE_INVALID'),
])
def test_malformed_or_unreadable_mineru_output_is_rejected(items, code):
    from app.adapters.pdf import parse_content_list
    with pytest.raises(AppError) as error:
        parse_content_list(items, page_count=2)
    assert error.value.code == code


@pytest.mark.parametrize('raw,code', [(pdf_bytes(password='test'), 'PDF_ENCRYPTED'),
    (pdf_bytes(pages=201), 'DOCUMENT_LIMIT_EXCEEDED'), (b'%PDF-1.7\ninvalid', 'PDF_INVALID')],
    ids=['encrypted', 'page-limit', 'corrupted'])
async def test_preflight_rejects_encryption_page_limit_and_corruption(tmp_path, raw, code):
    from app.adapters.pdf import MinerUAdapter
    source = tmp_path / 'input.pdf'
    source.write_bytes(raw)
    parser = MinerUAdapter(SimpleNamespace(mineru_python=sys.executable, mineru_timeout_seconds=5))
    with pytest.raises(AppError) as error:
        await parser.parse(source, tmp_path / 'output')
    assert error.value.code == code


async def test_missing_mineru_configuration_is_structured(tmp_path):
    from app.adapters.pdf import MinerUAdapter
    parser = MinerUAdapter(SimpleNamespace(mineru_python='', mineru_timeout_seconds=1))
    with pytest.raises(AppError) as error:
        await parser.parse(tmp_path / 'input.pdf', tmp_path / 'out')
    assert error.value.code == 'PDF_PARSER_NOT_CONFIGURED'


async def test_parser_process_failure_does_not_expose_output(tmp_path, caplog):
    from app.adapters.pdf import run_process
    with pytest.raises(AppError) as error:
        await run_process([sys.executable, '-c', "import sys; print('secret-body'); sys.exit(3)"], 5)
    assert error.value.code == 'PDF_PARSER_UNAVAILABLE'
    assert 'secret-body' not in str(error.value) + caplog.text


async def test_timeout_terminates_parser_process(tmp_path):
    from app.adapters.pdf import run_process
    marker = tmp_path / 'survived'
    script = 'import time,pathlib; time.sleep(1); pathlib.Path(' + repr(str(marker)) + ').write_text("alive")'
    with pytest.raises(AppError) as error:
        await run_process([sys.executable, '-c', script], 0.1)
    assert error.value.code == 'DOCUMENT_PARSE_TIMEOUT'
    await asyncio.sleep(1.1)
    assert not marker.exists()


async def test_cancellation_terminates_parser_and_child(tmp_path):
    from app.adapters.pdf import run_process
    marker = tmp_path / 'child-survived'
    child = 'import time,pathlib; time.sleep(1.5); pathlib.Path(' + repr(str(marker)) + ').write_text("alive")'
    parent = 'import subprocess,sys,time; subprocess.Popen([sys.executable,"-c",' + repr(child) + ']); time.sleep(30)'
    task = asyncio.create_task(run_process([sys.executable, '-c', parent], 10))
    await asyncio.sleep(0.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(1.6)
    assert not marker.exists()


def test_pdf_timeout_must_fit_import_budget():
    from pydantic import ValidationError
    from app.core.config import Settings
    with pytest.raises(ValidationError):
        Settings(_env_file=None, mineru_timeout_seconds=901)


async def test_adapter_reads_only_mineru_content_list_and_validates_version(tmp_path, monkeypatch):
    import json
    import app.adapters.pdf as adapter
    source = tmp_path / 'source.pdf'
    source.write_bytes(pdf_bytes())
    output = tmp_path / 'output'
    calls = []

    async def process(arguments, timeout, **options):
        calls.append(arguments)
        if 'pdf_preflight.py' in str(arguments):
            return b'{"page_count":2}'
        if '-c' in arguments:
            return b'3.4.5'
        assert options['env']['MINERU_TOOLS_CONFIG_JSON'] == str((tmp_path / 'rag' / 'mineru-config.json').resolve())
        assert options['env']['MODELSCOPE_CACHE'] == str((tmp_path / 'rag' / 'model-cache').resolve())
        destination = output / 'source' / 'auto'
        destination.mkdir(parents=True)
        (destination / 'source_content_list.json').write_text(json.dumps([
            {'type': 'text', 'text': '真实页面证据', 'page_idx': 1}]), encoding='utf-8')
        return b''

    monkeypatch.setattr(adapter, 'run_process', process)
    parser = adapter.MinerUAdapter(SimpleNamespace(mineru_python=sys.executable, mineru_timeout_seconds=5,
        rag_data_dir=tmp_path / 'rag'))
    document = await parser.parse(source, output)
    assert document.blocks[0].text == '真实页面证据'
    assert document.blocks[0].page_start == 2
    assert calls[-1][-6:] == ['-b', 'pipeline', '-m', 'auto', '-l', 'ch']


async def test_adapter_rejects_incompatible_mineru_version(tmp_path, monkeypatch):
    import app.adapters.pdf as adapter

    async def process(arguments, timeout, **options):
        return b'{"page_count":2}' if 'pdf_preflight.py' in str(arguments) else b'4.0.0'

    monkeypatch.setattr(adapter, 'run_process', process)
    parser = adapter.MinerUAdapter(SimpleNamespace(mineru_python=sys.executable, mineru_timeout_seconds=5))
    with pytest.raises(AppError) as error:
        await parser.parse(tmp_path / 'source.pdf', tmp_path / 'out')
    assert error.value.code == 'PDF_PARSER_UNAVAILABLE'


def test_pdf_preserves_table_caption_footnote_code_and_page_footnote():
    from app.adapters.pdf import parse_content_list
    document = parse_content_list([
        {'type': 'table', 'page_idx': 0, 'table_caption': ['表一：收费规则'],
            'table_footnote': ['仅限工作日。'], 'table_body': '<table><tr><td>金额</td></tr><tr><td>20元</td></tr></table>'},
        {'type': 'code', 'page_idx': 0, 'code_body': 'A-001'},
        {'type': 'page_footnote', 'page_idx': 0, 'text': '节假日另行通知。'},
    ], page_count=1)
    assert any(b.text == '表一：收费规则' for b in document.blocks)
    assert any(b.text == '仅限工作日。' for b in document.blocks)
    assert any(b.text == 'A-001' for b in document.blocks)
    assert any(b.text == '节假日另行通知。' for b in document.blocks)


@pytest.mark.parametrize('html', [
    '<table><tr><td>A<table><tr><td>B</td></tr></table></td></tr></table>',
    '<table><tr><td>missing close',
    '<table><tr><td><img src="formula.jpg"></td></tr></table>',
])
def test_incomplete_nested_and_image_only_tables_are_not_silently_published(html):
    from app.adapters.pdf import parse_content_list
    with pytest.raises(AppError) as error:
        parse_content_list([{'type': 'table', 'page_idx': 0, 'table_body': html}], page_count=1)
    assert error.value.code == 'PDF_PARSE_QUALITY_FAILED'


@pytest.mark.parametrize('output_mode', ['missing', 'invalid-json', 'outside-link'])
async def test_adapter_rejects_missing_malformed_or_outside_output(tmp_path, monkeypatch, output_mode):
    import json
    import app.adapters.pdf as adapter
    output = tmp_path / 'output'
    output.mkdir()

    async def process(arguments, timeout, **options):
        if 'pdf_preflight.py' in str(arguments):
            return b'{"page_count":2}'
        if '-c' in arguments:
            return b'3.4.5'
        if output_mode == 'invalid-json':
            (output / 'source_content_list.json').write_text('{bad', encoding='utf-8')
        elif output_mode == 'outside-link':
            outside = tmp_path / 'private.json'
            outside.write_text(json.dumps([{'type': 'text', 'text': 'private', 'page_idx': 0}]), encoding='utf-8')
            try:
                (output / 'source_content_list.json').symlink_to(outside)
            except OSError:
                pytest.skip('Creating symbolic links is not available on this Windows host')
        return b''

    monkeypatch.setattr(adapter, 'run_process', process)
    parser = adapter.MinerUAdapter(SimpleNamespace(mineru_python=sys.executable, mineru_timeout_seconds=5))
    with pytest.raises(AppError) as error:
        await parser.parse(tmp_path / 'source.pdf', output)
    assert error.value.code == 'PDF_PARSE_INVALID'
