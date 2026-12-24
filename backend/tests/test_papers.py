from datetime import datetime, timezone
import httpx
import pytest
from pydantic import ValidationError
from app.core.errors import AppError


ATOM = b'''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">
<opensearch:totalResults>1</opensearch:totalResults>
<opensearch:startIndex>0</opensearch:startIndex>
<entry><id>http://arxiv.org/abs/2301.12345v3</id><title>Verified research</title>
<author><name>Alice Example</name></author><summary>We compare retrieval methods.</summary>
<published>2023-01-15T10:00:00Z</published><updated>2024-01-20T11:00:00Z</updated>
<category term="cs.IR"/></entry></feed>'''


@pytest.mark.parametrize('values', [{'query':' '}, {'query':'x','limit':11}, {'query':'x','offset':40,'limit':11},
    {'query':'x','submitted_from':'2024-02-01','submitted_to':'2024-01-01'}, {'query':'x','user_id':'bob'}])
def test_paper_search_rejects_invalid_filters_and_identity(values):
    from app.schemas.papers import PaperSearchArgs
    with pytest.raises(ValidationError): PaperSearchArgs.model_validate(values)


async def test_arxiv_parses_real_version_and_keeps_submitted_and_updated_dates():
    from app.adapters.arxiv import ArxivProvider
    from app.schemas.papers import PaperSearchArgs, PaperGetArgs
    requests = []
    async def handler(request):
        requests.append(request)
        return httpx.Response(200, content=ATOM)
    provider = ArxivProvider(transport=httpx.MockTransport(handler))
    result = await provider.search(PaperSearchArgs(query='retrieval', authors=['Alice Example'], categories=['cs.IR'],
        submitted_from='2023-01-01', submitted_to='2023-12-31'))
    paper = result['items'][0]
    assert paper.version == 3 and paper.paper_id == '2301.12345'
    assert paper.published_at.startswith('2023-01-15') and paper.updated_at.startswith('2024-01-20')
    assert paper.abs_url == 'https://arxiv.org/abs/2301.12345v3'
    query = requests[0].url.params['search_query']
    assert 'submittedDate:[202301010000 TO 202312312359]' in query
    assert 'au:"Alice Example"' in query and 'cat:cs.IR' in query
    with pytest.raises(AppError) as error:
        await provider.get(PaperGetArgs(paper_id='2301.12345', version=2))
    assert error.value.code == 'PAPER_RESPONSE_INVALID'
    await provider.close()


async def test_upstream_failures_and_xml_entities_are_safe():
    from app.adapters.arxiv import ArxivProvider
    from app.schemas.papers import PaperSearchArgs
    async def invalid(request): return httpx.Response(200, content=b'<!DOCTYPE feed [<!ENTITY x "private">]><feed>&x;</feed>')
    provider = ArxivProvider(transport=httpx.MockTransport(invalid))
    with pytest.raises(AppError) as error: await provider.search(PaperSearchArgs(query='x'))
    assert error.value.code == 'PAPER_RESPONSE_INVALID'
    await provider.close()


@pytest.mark.parametrize('identity', ['2300.12345', '2313.12345', 'hep-th/9913999'])
def test_invalid_arxiv_month_is_rejected(identity):
    from app.schemas.papers import PaperGetArgs
    with pytest.raises(ValidationError): PaperGetArgs(paper_id=identity)


@pytest.mark.parametrize('feed', [
    ATOM.replace(b'<opensearch:startIndex>0', b'<opensearch:startIndex>5'),
    ATOM.replace(b'<opensearch:startIndex>0</opensearch:startIndex>', b''),
    ATOM.replace(b'<opensearch:totalResults>1', b'<opensearch:totalResults>0'),
])
async def test_search_rejects_mismatched_or_missing_page_provenance(feed):
    from app.adapters.arxiv import ArxivProvider
    from app.schemas.papers import PaperSearchArgs
    async def handler(request): return httpx.Response(200, content=feed)
    provider = ArxivProvider(transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(AppError) as error: await provider.search(PaperSearchArgs(query='x'))
        assert error.value.code == 'PAPER_RESPONSE_INVALID'
    finally: await provider.close()


async def test_get_rejects_feed_with_multiple_matches():
    from app.adapters.arxiv import ArxivProvider
    from app.schemas.papers import PaperGetArgs
    entry=ATOM.split(b'<entry>')[1].split(b'</entry>')[0]
    feed=ATOM.replace(b'</feed>',b'<entry>'+entry+b'</entry></feed>').replace(b'<opensearch:totalResults>1',b'<opensearch:totalResults>2')
    async def handler(request): return httpx.Response(200, content=feed)
    provider=ArxivProvider(transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(AppError) as error: await provider.get(PaperGetArgs(paper_id='2301.12345'))
        assert error.value.code=='PAPER_RESPONSE_INVALID'
    finally: await provider.close()
