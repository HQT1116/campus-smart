"""Bounded local MinerU 3.4.5 adapter; no OCR models in the web process."""
import asyncio
import json
import logging
import os
import signal
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from time import monotonic

from pydantic import ValidationError

from app.core.errors import AppError
from app.schemas.documents import ParsedBlock, ParsedDocument

log = logging.getLogger(__name__)
MINERU_VERSION = '3.4.5'
MAX_TEXT_CHARS = 2_000_000
MAX_JSON_BYTES = 32 * 1024 * 1024


async def _terminate(process):
    if process.returncode is not None:
        return
    if os.name == 'nt':
        # MinerU may own an API worker. Kill the tree, not only the CLI parent.
        killer = await asyncio.create_subprocess_exec(
            'taskkill.exe', '/PID', str(process.pid), '/T', '/F',
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        await killer.wait()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
    await process.wait()


async def run_process(arguments, timeout, *, capture=False, env=None):
    options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}
    try:
        process = await asyncio.create_subprocess_exec(*arguments,
            stdout=asyncio.subprocess.PIPE if capture else asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL, env=env, **options)
    except OSError as exc:
        raise AppError('PDF_PARSER_UNAVAILABLE', 'PDF 解析环境不可用，请检查独立环境。', 503) from exc
    try:
        async with asyncio.timeout(timeout):
            stdout, _ = await process.communicate()
        if process.returncode:
            log.warning('pdf_parser_process_failed exit_code=%s', process.returncode)
            raise AppError('PDF_PARSER_UNAVAILABLE', 'PDF 解析进程失败，请检查解析环境与模型资源。', 503)
        return stdout or b''
    except TimeoutError:
        await asyncio.shield(_terminate(process))
        raise AppError('DOCUMENT_PARSE_TIMEOUT', 'PDF 解析超时。', 503) from None
    except asyncio.CancelledError:
        await asyncio.shield(_terminate(process))
        raise


def _invalid():
    return AppError('PDF_PARSE_INVALID', 'PDF 解析结果结构或页码无效。', 400)


def _quality():
    return AppError('PDF_PARSE_QUALITY_FAILED', 'PDF 正文、扫描页、表格或公式不可读，请检查解析结果。', 400)


def _clean(value, *, code=False):
    if not isinstance(value, str):
        raise _invalid()
    if value and (value.count(chr(0xfffd)) + value.count(chr(0))) / len(value) > 0.02:
        raise _quality()
    lines = [''.join(c for c in line if c == '\t' or ord(c) >= 32)
        for line in value.replace('\r\n', '\n').replace('\r', '\n').split('\n')]
    if code:
        return '\n'.join(lines) if any(line.strip() for line in lines) else ''
    return '\n'.join(line.rstrip() for line in lines).strip()


class _Table(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.row, self.cell = [], None, None
        self.spans, self.hidden = {}, 0

    def handle_starttag(self, tag, attrs):
        if tag == 'table' and (self.row is not None or self.cell is not None):
            raise _quality()
        if tag in ('script', 'style'):
            self.hidden += 1
        elif tag == 'tr':
            self.row = []
        elif tag in ('td', 'th') and self.row is not None:
            if self.cell is not None:
                raise _quality()
            options = dict(attrs)
            self.cell = []
            self.colspan = int(options.get('colspan', 1))
            self.rowspan = int(options.get('rowspan', 1))
            if not 1 <= self.colspan <= 100 or not 1 <= self.rowspan <= 500:
                raise _quality()
        elif tag == 'br' and self.cell is not None:
            self.cell.append(' ')

    def handle_data(self, data):
        if self.cell is not None and not self.hidden:
            self.cell.append(data)

    def _fill_spans(self):
        while len(self.row) in self.spans:
            col = len(self.row)
            value, remaining = self.spans[col]
            self.row.append(value)
            if remaining == 1:
                del self.spans[col]
            else:
                self.spans[col] = (value, remaining - 1)

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = max(0, self.hidden - 1)
        elif tag in ('td', 'th') and self.cell is not None:
            self._fill_spans()
            value = ' '.join(_clean(''.join(self.cell)).split()).replace('|', '／')
            for _ in range(self.colspan):
                col = len(self.row)
                self.row.append(value)
                if self.rowspan > 1:
                    self.spans[col] = (value, self.rowspan - 1)
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            self._fill_spans()
            self.rows.append(self.row)
            self.row = None


def _table_text(value):
    if not isinstance(value, str):
        raise _invalid()
    table = _Table()
    try:
        table.feed(value)
        table.close()
    except (ValueError, TypeError):
        raise _quality() from None
    if (not table.rows or table.cell is not None or table.row is not None or table.spans
        or not any(any(cell for cell in row) for row in table.rows)):
        raise _quality()
    width = max(map(len, table.rows))
    if width > 100 or len(table.rows) > 10000:
        raise _quality()
    rows = [row + [''] * (width - len(row)) for row in table.rows]
    lines = ['| ' + ' | '.join(row) + ' |' for row in rows]
    lines.insert(1, '| ' + ' | '.join(['---'] * width) + ' |')
    return '\n'.join(lines)


def parse_content_list(items, page_count):
    if not isinstance(items, list) or not items or len(items) > 20000 or not 1 <= page_count <= 200:
        raise _invalid()
    blocks, headings, previous_page, chars = [], [], -1, 0
    image_pages, body_pages = set(), set()

    def append(text, block_type, page):
        nonlocal chars
        if not text:
            # MinerU may emit an empty placeholder text block for a page or
            # layout region. It is harmless when other readable blocks exist;
            # the document-level checks below still reject pages containing
            # only images or no usable body at all.
            return
        if block_type != 'heading':
            body_pages.add(page)
        chars += len(text)
        if chars > MAX_TEXT_CHARS:
            raise AppError('DOCUMENT_LIMIT_EXCEEDED', 'PDF 解析正文超过导入长度限制。', 400)
        blocks.append(ParsedBlock(block_type=block_type, text=text, heading_path=[title for _, title in headings],
            page_start=page + 1, page_end=page + 1))

    for item in items:
        if not isinstance(item, dict):
            raise _invalid()
        page = item.get('page_idx')
        if type(page) is not int or not 0 <= page < page_count or page < previous_page:
            raise _invalid()
        previous_page = page
        kind = item.get('type')
        if kind in ('header', 'footer', 'page_number', 'discarded'):
            continue
        if kind == 'image':
            image_pages.add(page)
            continue
        if kind == 'table':
            text, block_type = _table_text(item.get('table_body')), 'table'
            for name in ('table_caption', 'table_footnote'):
                values = item.get(name, [])
                if not isinstance(values, list):
                    raise _invalid()
                if name == 'table_caption':
                    for value in values:
                        append(_clean(value), 'text', page)
        elif kind == 'list':
            values = item.get('list_items')
            if not isinstance(values, list) or not values:
                raise _quality()
            text, block_type = '\n'.join('- ' + _clean(v) for v in values), 'list'
        elif kind == 'code':
            text, block_type = _clean(item.get('code_body'), code=True), 'code'
        elif kind in ('text', 'equation', 'aside_text', 'page_footnote'):
            text = _clean(item.get('text'))
            level = item.get('text_level', 0)
            if type(level) is not int or not 0 <= level <= 6:
                raise _invalid()
            block_type = 'heading' if level else ('equation' if kind == 'equation' else 'text')
            if level:
                headings = [(rank, title) for rank, title in headings if rank < level] + [(level, text)]
        else:
            raise _invalid()
        append(text, block_type, page)
        if kind == 'table':
            for value in item.get('table_footnote', []):
                append(_clean(value), 'text', page)
    if not body_pages or image_pages - body_pages:
        raise _quality()
    try:
        return ParsedDocument(page_count=page_count, blocks=blocks)
    except ValidationError:
        raise _invalid() from None


class MinerUAdapter:
    def __init__(self, settings):
        self.python = str(getattr(settings, 'mineru_python', ''))
        self.timeout = getattr(settings, 'mineru_timeout_seconds', 300)
        self.model_source = getattr(settings, 'mineru_model_source', 'modelscope')
        self.data_dir = Path(getattr(settings, 'rag_data_dir', '.data/rag')).resolve()
        self.fingerprint = {'parser': 'mineru-' + MINERU_VERSION, 'backend': 'pipeline',
            'method': 'auto', 'language': 'ch',
            'model_revision': getattr(settings, 'mineru_model_revision', 'local-v1')}

    async def parse(self, source, output):
        if not self.python:
            raise AppError('PDF_PARSER_NOT_CONFIGURED', '请配置独立 MinerU 环境的 MINERU_PYTHON。', 503)
        started = monotonic()
        try:
            async with asyncio.timeout(self.timeout):
                preflight = await run_process([sys.executable, '-s', str(Path(__file__).with_name('pdf_preflight.py')),
                    str(source)], min(10, self.timeout), capture=True)
                result = json.loads(preflight)
                if result.get('error'):
                    messages = {'PDF_ENCRYPTED': '不支持加密 PDF。', 'PDF_INVALID': 'PDF 文件损坏或格式无效。',
                        'DOCUMENT_LIMIT_EXCEEDED': 'PDF 页数必须在 1 到 200 页之间。'}
                    raise AppError(result['error'], messages[result['error']], 400)
                env = {**os.environ, 'PYTHONNOUSERSITE': '1', 'MINERU_MODEL_SOURCE': self.model_source,
                    'MINERU_TOOLS_CONFIG_JSON': str(self.data_dir / 'mineru-config.json'),
                    'MODELSCOPE_CACHE': str(self.data_dir / 'model-cache'),
                    'HF_HOME': str(self.data_dir / 'huggingface-cache')}
                version = await run_process([self.python, '-s', '-c',
                    'from importlib.metadata import version; print(version("mineru"))'], 10, capture=True, env=env)
                if version.decode().strip() != MINERU_VERSION:
                    raise AppError('PDF_PARSER_UNAVAILABLE', 'MinerU 版本不匹配，需要 3.4.5。', 503)
                output = Path(output).resolve()
                output.mkdir(parents=True, exist_ok=True)
                await run_process([self.python, '-s', '-m', 'mineru.cli.client', '-p', str(Path(source).resolve()),
                    '-o', str(output), '-b', 'pipeline', '-m', 'auto', '-l', 'ch'], self.timeout, env=env)
                candidates = list(output.rglob('*_content_list.json'))
                if len(candidates) != 1:
                    raise _invalid()
                target = candidates[0].resolve()
                if not target.is_relative_to(output) or target.stat().st_size > MAX_JSON_BYTES:
                    raise _invalid()
                return parse_content_list(json.loads(target.read_text(encoding='utf-8')), result['page_count'])
        except TimeoutError:
            raise AppError('DOCUMENT_PARSE_TIMEOUT', 'PDF 解析超时。', 503) from None
        except (OSError, ValueError, KeyError, TypeError):
            raise _invalid() from None
        finally:
            log.info('pdf_parse_finished elapsed_ms=%d', (monotonic() - started) * 1000)
