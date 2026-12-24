"""Fixed arXiv endpoint, literal queries, bounded Atom metadata only."""
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
import httpx
from app.core.errors import AppError
from app.schemas.papers import PaperRecord

ATOM = '{http://www.w3.org/2005/Atom}'
OPEN = '{http://a9.com/-/spec/opensearch/1.1/}'
ARXIV = '{http://arxiv.org/schemas/atom}'


def timestamp(): return datetime.now(timezone.utc).isoformat()


def literal(text):
    # Never pass upstream boolean/field syntax from model text.
    words = re.findall(r'[^\W_]+(?:[-][^\W_]+)*', text, re.UNICODE)
    if not words: raise AppError('PAPER_QUERY_INVALID', '请提供有效检索词。', 400)
    return ' '.join(words)


def search_parameters(args):
    clauses = ['all:"'+literal(args.query)+'"']
    clauses.extend('au:"'+literal(author)+'"' for author in args.authors)
    if args.categories: clauses.append('('+' OR '.join('cat:'+category for category in args.categories)+')')
    if args.submitted_from or args.submitted_to:
        start = (args.submitted_from or '1991-01-01').replace('-','')+'0000'
        end = (args.submitted_to or '9999-12-31').replace('-','')+'2359'
        clauses.append('submittedDate:['+start+' TO '+end+']')
    sort = {'relevance':'relevance','submitted_desc':'submittedDate','updated_desc':'lastUpdatedDate'}[args.sort]
    return dict(search_query=' AND '.join(clauses), start=args.offset, max_results=args.limit,
        sortBy=sort, sortOrder='descending')


class ArxivProvider:
    def __init__(self, *, transport=None):
        self.client = httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False, timeout=15,
            headers={'User-Agent':'CampusSmartService/1.0 (abstract metadata research)'})

    async def _fetch(self, params):
        try:
            async with self.client.stream('GET', 'https://export.arxiv.org/api/query', params=params) as response:
                response.raise_for_status()
                data = bytearray()
                async for block in response.aiter_bytes():
                    data.extend(block)
                    if len(data)>1048576: raise ValueError('Oversized feed')
            raw = bytes(data)
            if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper(): raise ValueError('XML declaration prohibited')
            root = ET.fromstring(raw)
            if root.tag != ATOM+'feed': raise ValueError('Invalid Atom feed')
            total = int(root.findtext(OPEN+'totalResults'))
            start = int(root.findtext(OPEN+'startIndex'))
            entries = root.findall(ATOM+'entry')
            requested_start=params.get('start',0)
            if start!=requested_start or len(entries)>params['max_results'] or total<0:
                raise ValueError('Invalid feed page')
            if entries and (start+len(entries)>total): raise ValueError('Invalid feed size')
            if 'id_list' in params and total!=len(entries): raise ValueError('Invalid ID lookup count')
            fetched = timestamp()
            papers = []
            for entry in entries:
                url = urlsplit(entry.findtext(ATOM+'id', ''))
                if url.hostname not in ('arxiv.org','www.arxiv.org') or not url.path.startswith('/abs/'): raise ValueError('Invalid ID URL')
                identity = re.fullmatch(r'(.+)v([1-9][0-9]*)', url.path[5:])
                if identity is None: raise ValueError('Missing actual paper version')
                text = lambda key: ' '.join((entry.findtext(ATOM+key) or '').split())
                authors = [' '.join((author.findtext(ATOM+'name') or '').split()) for author in entry.findall(ATOM+'author')]
                abstract = text('summary')
                doi = entry.findtext(ARXIV+'doi')
                if doi: doi = re.sub(r'^https?://(?:dx\.)?doi.org/', '', doi.strip())
                categories = [element.attrib['term'] for element in entry.findall(ATOM+'category') if re.fullmatch(r'[a-z][a-z0-9-]*(?:\.[A-Z]{2})?',element.attrib.get('term',''))]
                papers.append(PaperRecord(paper_id=identity[1],version=int(identity[2]),title=text('title'),
                    authors=authors[:20],authors_complete=len(authors)<=20,abstract=abstract[:4000],
                    abstract_original_chars=len(abstract),abstract_complete=len(abstract)<=4000,categories=list(dict.fromkeys(categories))[:20],
                    published_at=text('published'),updated_at=text('updated'),fetched_at=fetched,
                    abs_url=f'https://arxiv.org/abs/{identity[1]}v{identity[2]}',doi=doi))
            return dict(items=papers,total_matches=total,fetched_at=fetched)
        except httpx.HTTPStatusError as exc:
            raise AppError('PAPER_RATE_LIMITED' if exc.response.status_code==429 else 'PAPER_UPSTREAM_UNAVAILABLE', '论文上游暂时不可用。',503) from None
        except httpx.HTTPError:
            raise AppError('PAPER_UPSTREAM_UNAVAILABLE','论文上游暂时不可用。',503) from None
        except (ValueError,TypeError,KeyError,ET.ParseError):
            raise AppError('PAPER_RESPONSE_INVALID','论文元数据未通过校验。',503) from None

    async def search(self, args):
        return await self._fetch(search_parameters(args))

    async def get(self, args):
        identity = args.paper_id+(f'v{args.version}' if args.version is not None else '')
        result = await self._fetch(dict(id_list=identity,max_results=1))
        if not result['items']: raise AppError('PAPER_NOT_FOUND','论文不存在。',404)
        paper = result['items'][0]
        if paper.paper_id != args.paper_id or args.version is not None and paper.version != args.version:
            raise AppError('PAPER_RESPONSE_INVALID','论文版本与请求不一致。',503)
        return paper

    async def close(self): await self.client.aclose()
