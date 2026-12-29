import hashlib

import pytest

from app.adapters.pdf import parse_content_list
from app.core.errors import AppError
from app.services.ingestion import chunk_pdf, chunk_text


def check_chunks(chunks, maximum):
    assert [chunk['chunk_index'] for chunk in chunks] == list(range(len(chunks)))
    for index, chunk in enumerate(chunks):
        assert len(chunk['content']) <= maximum
        assert chunk['content_hash'] == hashlib.sha256(chunk['content'].encode()).hexdigest()
        assert chunk['previous_chunk_id'] == (chunks[index-1]['id'] if index else None)
        assert chunk['next_chunk_id'] == (chunks[index+1]['id'] if index+1 < len(chunks) else None)


@pytest.mark.parametrize('markdown', [True, False], ids=['markdown', 'txt'])
def test_short_paragraphs_pack_and_keep_lines(markdown):
    paragraphs = [f'第{i:02d}项：保留完整上下文并按需读取历史。' for i in range(20)]
    chunks = chunk_text('\n\n'.join(paragraphs), markdown, 120, 180, 0)
    assert len(chunks) < len(paragraphs)//2
    assert ''.join(c['content'] for c in chunks).replace('\n', '') == ''.join(paragraphs)
    assert chunks[0]['line_start'] == 1 and chunks[-1]['line_end'] == 39
    assert all(c['page_start'] is None for c in chunks)
    check_chunks(chunks, 180)


def test_pdf_short_blocks_merge_across_adjacent_pages():
    document = parse_content_list([
        dict(type='text', text='记忆设计', text_level=1, page_idx=0),
        dict(type='text', text='按需提取稳定事实。', page_idx=0),
        dict(type='text', text='将事实存入长期记忆。', page_idx=0),
        dict(type='list', list_items=['按相似度检索。', '定期清理失效记录。'], page_idx=1),
    ], 2)
    chunks = chunk_pdf(document, 100, 160, 20)
    assert len(chunks) == 1
    assert chunks[0]['heading_path'] == ['记忆设计']
    assert (chunks[0]['page_start'], chunks[0]['page_end']) == (1, 2)
    assert all(c['line_start'] is None and c['line_end'] is None for c in chunks)
    assert '- 按相似度检索。' in chunks[0]['content']
    check_chunks(chunks, 160)


def test_pdf_split_chunks_map_to_actual_pages():
    document = parse_content_list([dict(type='text', text='A'*90, page_idx=0), dict(type='text', text='B'*90, page_idx=1)], 2)
    chunks = chunk_pdf(document, 60, 100, 0)
    assert any((c['page_start'], c['page_end']) == (1, 1) for c in chunks)
    assert any((c['page_start'], c['page_end']) == (2, 2) for c in chunks)
    for c in chunks:
        if 'A' in c['content'] and 'B' in c['content']: assert (c['page_start'], c['page_end']) == (1, 2)
    assert ''.join(c['content'] for c in chunks).replace('\n', '') == 'A'*90+'B'*90
    check_chunks(chunks, 100)


def test_pdf_heading_boundaries_and_page_gap():
    document = parse_content_list([dict(type='text', text='甲', text_level=1, page_idx=0),
        dict(type='text', text='第一段', page_idx=0), dict(type='text', text='甲', text_level=1, page_idx=0),
        dict(type='text', text='第二段', page_idx=0), dict(type='text', text='乙', text_level=1, page_idx=0),
        dict(type='text', text='第三段', page_idx=0), dict(type='text', text='第四段', page_idx=2)], 3)
    assert [c['content'] for c in chunk_pdf(document, 100, 160, 20)] == ['第一段', '第二段', '第三段', '第四段']


@pytest.mark.parametrize('fence', ['```python', '~~~~python'])
def test_markdown_code_protects_hash_blank_lines_pipes_and_indent(fence):
    closer = fence[:-len('python')]
    body = 'def save():\n    # not a heading\n\n    value = "a|b"\n    return value'
    code = fence+'\n'+body+'\n'+closer
    chunks = chunk_text('# Memory\n说明。\n\n'+code+'\n\n## Next\n下一节。', True, 100, 200, 20)
    assert any(c['content'] == code and c['heading_path'] == ['Memory'] for c in chunks)
    assert not any('说明' in c['content'] and 'def save' in c['content'] for c in chunks)
    assert chunks[-1]['heading_path'] == ['Memory', 'Next']
    check_chunks(chunks, 200)


def test_long_code_splits_complete_lines_balanced_fences_no_overlap():
    lines = [f'    variable_{i} = "value"' for i in range(20)]
    chunks = chunk_text('```python\n'+'\n'.join(lines)+'\n```', True, 90, 140, 20)
    assert len(chunks) > 1
    assert all(c['content'].startswith('```python\n') and c['content'].endswith('\n```') for c in chunks)
    assert [line for c in chunks for line in c['content'].splitlines()[1:-1]] == lines
    check_chunks(chunks, 140)


def test_pdf_code_type_indent_and_separation():
    body = '    first = 1\n\n    # keep this\n    second = first + 1'
    document = parse_content_list([dict(type='text', text='说明', page_idx=0),
        dict(type='code', code_body=body, page_idx=0), dict(type='text', text='结束说明', page_idx=0)], 1)
    assert document.blocks[1].block_type == 'code' and document.blocks[1].text == body
    chunks = chunk_pdf(document, 100, 180, 20)
    assert len(chunks) == 3 and body in chunks[1]['content']
    assert chunks[1]['content'].startswith('```')


def test_txt_keeps_markdown_literal():
    chunks = chunk_text('# plain text\n\n```\nvalue\n```', False, 100, 150, 0)
    assert len(chunks) == 1 and not chunks[0]['heading_path']
    assert '# plain text' in chunks[0]['content']


def test_markdown_skipped_heading_levels_keep_siblings():
    chunks = chunk_text('## A\n#### First\n正文一。\n## B\n正文二。', True, 100, 150, 20)
    assert chunks[1]['heading_path'] == ['B']


@pytest.mark.parametrize('target,maximum,overlap', [(0,100,0), (100,80,0), (100,120,100), (100,120,-1), (True,120,0)])
def test_invalid_configuration_is_structured(target, maximum, overlap):
    with pytest.raises(AppError) as caught: chunk_text('body', True, target, maximum, overlap)
    assert caught.value.code == 'DOCUMENT_CHUNK_CONFIG_INVALID'


def test_unclosed_fence_rejected():
    with pytest.raises(AppError) as caught: chunk_text('```python\nprint(1)', True, 100, 150, 20)
    assert caught.value.code == 'DOCUMENT_STRUCTURE_INVALID'


@pytest.mark.parametrize('text', ['```\n'+'x'*200+'\n```', '| A |\n| --- |\n| '+'x'*200+' |'])
def test_oversize_code_or_table_row_rejected(text):
    with pytest.raises(AppError) as caught: chunk_text(text, True, 80, 120, 10)
    assert caught.value.code == 'DOCUMENT_LIMIT_EXCEEDED'


def test_split_code_blank_lines_keep_their_own_source_range():
    body = chr(96)*3+'python\n'+'\n'*18+'x\n'+chr(96)*3
    chunks = chunk_text(body, True, 12, 17, 0)
    assert [line for c in chunks for line in c['content'].split('\n')[1:-1]] == ['']*18+['x']
    # First slice includes the original opening fence and four blank lines.
    assert (chunks[0]['line_start'], chunks[0]['line_end']) == (1, 5)
    assert chunks[1]['line_start'] == 6


@pytest.mark.parametrize('markdown', [True, False])
def test_long_text_overlap_keeps_complete_body_and_section_boundary(markdown):
    body = ''.join(chr(0x4e00+i) for i in range(800))
    source = '# A\n'+body+'\n# B\n下一节正文。' if markdown else body
    chunks = chunk_text(source, markdown, 90, 140, 20)
    prose = chunks[:-1] if markdown else chunks
    recovered = prose[0]['content']
    for before, after in zip(prose, prose[1:]):
        assert before['content'][-20:] == after['content'][:20]
        recovered += after['content'][20:]
    assert recovered == body
    if markdown:
        assert chunks[-1]['heading_path'] == ['B'] and chunks[-1]['content'] == '下一节正文。'
    check_chunks(chunks, 140)


def test_pdf_equation_stays_separate_and_cannot_be_truncated():
    from app.schemas.documents import ParsedDocument, ParsedBlock
    document = ParsedDocument(page_count=1, blocks=[
        ParsedBlock(block_type=kind, text=text, page_start=1, page_end=1)
        for kind, text in [('text', '说明'), ('equation', 'x = 2'), ('text', '解释')]])
    assert [c['content'] for c in chunk_pdf(document, 80, 120, 10)] == ['说明', 'x = 2', '解释']
    document.blocks[1].text = 'x'*121
    with pytest.raises(AppError) as caught: chunk_pdf(document, 80, 120, 10)
    assert caught.value.code == 'DOCUMENT_LIMIT_EXCEEDED'


def test_table_followed_by_heading_with_pipe_keeps_section_boundary():
    chunks = chunk_text('| A | B |\n| --- | --- |\n| 1 | 2 |\n# 下一节 | 补充\n完整说明。', True, 100, 150, 20)
    assert chunks[0]['content'].splitlines()[-1] == '| 1 | 2 |'
    assert chunks[1]['heading_path'] == ['下一节 | 补充'] and chunks[1]['content'] == '完整说明。'
