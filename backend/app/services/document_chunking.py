"""Shared structural chunking with source intervals, independent of retrieval."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
import hashlib
import re
from uuid import uuid4

from app.core.errors import AppError

MAX_CHUNKS = 5000
CHUNKER_VERSION = 'structured-v2'
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
HEADING = re.compile(r'^ {0,3}(#{1,6})[ \t]+(.+?)\s*$')
TABLE_RULE = re.compile(r'^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$')


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    line_start: int | None = None
    line_end: int | None = None
    page_start: int | None = None
    page_end: int | None = None


@dataclass(frozen=True)
class Block:
    kind: str
    text: str
    heading: tuple[str, ...]
    spans: tuple[Span, ...]


def _line_block(kind, lines, heading):
    parts, spans, offset = [], [], 0
    for line, number in lines:
        parts.append(line)
        if line or kind == 'code':
            spans.append(Span(offset, offset+max(1, len(line)), number, number))
        offset += len(line)+1
    return Block(kind, '\n'.join(parts), tuple(heading), tuple(spans))


def _text_blocks(text, markdown):
    lines = [''.join(c for c in line if c == '\t' or ord(c) >= 32)
             for line in text.replace('\r\n', '\n').replace('\r', '\n').split('\n')]
    headings, pending = [], []
    index = 0
    while index < len(lines):
        line = lines[index].rstrip()
        fence = FENCE.match(line) if markdown else None
        heading = HEADING.match(line) if markdown else None
        table = (markdown and index+1 < len(lines) and '|' in line
                 and TABLE_RULE.fullmatch(lines[index+1]))
        if not line.strip() or fence or heading or table:
            if pending:
                yield _line_block('text', pending, [title for _, title in headings])
                pending = []
        if fence:
            marker = fence[1]
            if marker[0] == chr(96) and chr(96) in fence[2]:
                raise AppError('DOCUMENT_STRUCTURE_INVALID', '代码围栏的语言标记无效。', 400)
            closing = re.compile(r'^ {0,3}'+re.escape(marker[0])+'{'+str(len(marker))+r',}\s*$')
            code = [(lines[index], index+1)]
            index += 1
            while index < len(lines) and not closing.fullmatch(lines[index]):
                code.append((lines[index], index+1))
                index += 1
            if index == len(lines):
                raise AppError('DOCUMENT_STRUCTURE_INVALID', 'Markdown代码围栏未闭合，请补全后导入。', 400)
            code.append((lines[index], index+1))
            yield _line_block('code', code, [title for _, title in headings])
        elif heading:
            title = re.sub(r'[ \t]+#+[ \t]*$', '', heading[2]).strip()
            rank = len(heading[1])
            headings = [(level, value) for level, value in headings if level < rank]+[(rank, title)]
            yield Block('heading', '', tuple(title for _, title in headings), ())
        elif table:
            rows = [(line, index+1), (lines[index+1].rstrip(), index+2)]
            index += 2
            while (index < len(lines) and '|' in lines[index] and lines[index].strip()
                   and not HEADING.match(lines[index]) and not FENCE.match(lines[index])):
                rows.append((lines[index].rstrip(), index+1))
                index += 1
            yield _line_block('table', rows, [title for _, title in headings])
            continue
        elif line.strip():
            pending.append((line, index+1))
        index += 1
    if pending:
        yield _line_block('text', pending, [title for _, title in headings])


def _pdf_blocks(document):
    for block in document.blocks:
        body = block.text
        if block.block_type == 'code':
            # Choose a fence that cannot be closed by a line inside the code.
            width = max([2]+[len(run) for run in re.findall(r'`+', body)])+1
            fence = chr(96)*width
            body = fence+'\n'+body+'\n'+fence
        yield Block(block.block_type, body, tuple(block.heading_path),
            (Span(0, len(body), page_start=block.page_start, page_end=block.page_end),))


def _joined(blocks):
    parts, spans, offset = [], [], 0
    for block in blocks:
        if parts: offset += 2
        parts.append(block.text)
        spans.extend(replace(span, start=span.start+offset, end=span.end+offset) for span in block.spans)
        offset += len(block.text)
    return Block('text', '\n\n'.join(parts), blocks[0].heading, tuple(spans))


class StructuralChunker:
    def __init__(self, target, maximum, overlap):
        if (any(type(n) is not int for n in (target, maximum, overlap))
                or not 0 <= overlap < target <= maximum):
            raise AppError('DOCUMENT_CHUNK_CONFIG_INVALID', '切片参数必须满足0 <= overlap < target <= maximum。', 400)
        self.target, self.maximum, self.overlap = target, maximum, overlap
        self.chunks = []

    def _append(self, content, block, start=0, end=None):
        if not content.strip(): return
        if len(content) > self.maximum:
            raise AppError('DOCUMENT_LIMIT_EXCEEDED', '完整结构行或公式超过切片上限，请调整资料或切片参数。', 400)
        end = len(block.text) if end is None else end
        # Intervals preserve line/page provenance without a per-character map.
        first = bisect_right(self._span_ends, start)
        last = bisect_left(self._span_starts, end)-1
        a, b = block.spans[first], block.spans[max(first, last)]
        self.chunks.append(dict(id=str(uuid4()), chunk_index=len(self.chunks), content=content,
            content_hash=hashlib.sha256(content.encode()).hexdigest(), heading_path=list(block.heading),
            line_start=a.line_start, line_end=b.line_end, page_start=a.page_start, page_end=b.page_end))
        if len(self.chunks) > MAX_CHUNKS:
            raise AppError('DOCUMENT_LIMIT_EXCEEDED', '资料片段数量超过限制。', 400)

    def _prose(self, block):
        text, start = block.text, 0
        while start < len(text):
            end = min(start+self.maximum, len(text))
            if end < len(text):
                preferred = min(start+self.target, end)
                lower = start+max(self.overlap+1, self.target//2)
                boundaries = [match.end()+start for match in re.finditer(r'\n\n|\n|[。；;]|\. ', text[start:end])]
                before = [value for value in boundaries if lower <= value <= preferred]
                after = [value for value in boundaries if preferred < value <= end]
                end = max(before) if before else min(after) if after else end
            left, right = start, end
            while left < right and text[left].isspace(): left += 1
            while right > left and text[right-1].isspace(): right -= 1
            if left < right: self._append(text[left:right], block, left, right)
            if end == len(text): break
            start = max(start+1, end-self.overlap)

    def _rows(self, block):
        lines = block.text.split('\n')
        offsets, offset = [], 0
        for line in lines:
            offsets.append(offset)
            offset += len(line)+1
        if block.kind == 'table':
            prefix, suffix, first, stop = '\n'.join(lines[:2]), '', 2, len(lines)
        else:
            prefix, suffix, first, stop = lines[0], '\n'+lines[-1], 1, len(lines)-1
        if len(block.text) <= self.maximum:
            self._append(block.text, block)
            return
        group = []
        group_start = first
        def render(rows): return prefix+'\n'+'\n'.join(rows)+suffix
        for index in range(first, stop):
            line = lines[index]
            if len(render([line])) > self.maximum:
                raise AppError('DOCUMENT_LIMIT_EXCEEDED', '代码或表格单行超过切片上限，请调整资料或切片参数。', 400)
            if group and len(render(group+[line])) > self.maximum:
                # Table headers repeat original source; code fences on middle
                # slices are synthetic and do not widen the original line range.
                begin = 0 if block.kind == 'table' or group_start == first else offsets[group_start]
                self._append(render(group), block, begin, offsets[index])
                group, group_start = [], index
            group.append(line)
        if group:
            begin = 0 if block.kind == 'table' or group_start == first else offsets[group_start]
            self._append(render(group), block, begin, len(block.text))
        elif len(prefix+suffix) > self.maximum:
            raise AppError('DOCUMENT_LIMIT_EXCEEDED', '结构标记超过切片上限。', 400)

    def _emit(self, block):
        if not block.spans or not block.text.strip(): return
        self._span_starts = [span.start for span in block.spans]
        self._span_ends = [span.end for span in block.spans]
        if block.kind in ('code', 'table'): self._rows(block)
        elif block.kind == 'equation': self._append(block.text, block)
        else: self._prose(block)

    def split(self, blocks):
        pending = []
        for block in blocks:
            special = block.kind not in ('text', 'list')
            same = not pending or pending[-1].heading == block.heading
            continuous = (not pending or not block.spans or pending[-1].spans[-1].page_end is None
                or block.spans[0].page_start <= pending[-1].spans[-1].page_end+1)
            if pending and (special or not same or not continuous):
                self._emit(_joined(pending))
                pending = []
            if special:
                if block.kind != 'heading': self._emit(block)
            else: pending.append(block)
        if pending: self._emit(_joined(pending))
        if not self.chunks:
            raise AppError('DOCUMENT_EMPTY', '文件没有有效正文。', 400)
        for index, chunk in enumerate(self.chunks):
            chunk['previous_chunk_id'] = self.chunks[index-1]['id'] if index else None
            chunk['next_chunk_id'] = self.chunks[index+1]['id'] if index+1 < len(self.chunks) else None
        return self.chunks


def chunk_text(text, markdown, target, maximum, overlap):
    return StructuralChunker(target, maximum, overlap).split(_text_blocks(text, markdown))


def chunk_pdf(document, target, maximum, overlap):
    return StructuralChunker(target, maximum, overlap).split(_pdf_blocks(document))
