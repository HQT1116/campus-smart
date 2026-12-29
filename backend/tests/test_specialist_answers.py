from time import monotonic

import pytest

from app.adapters.llm import ModelChunk
from app.core.config import Settings
from app.core.errors import AppError
from app.schemas.agent import AgentContext


class Memory:
    def validate_input(self, *args):
        pass

    async def build(self, *args, **kwargs):
        return [{'role':'system','content':'safe'}, {'role':'user','content':'question'}]

    async def build_knowledge(self, *args):
        return await self.build(), []


class Model:
    def __init__(self, content='hello', finish='stop'):
        self.content, self.finish, self.calls = content, finish, 0

    async def stream(self, messages):
        self.calls += 1
        yield ModelChunk(content=self.content)
        if self.finish:
            yield ModelChunk(finish_reason=self.finish)


def context():
    return AgentContext(user_id='alice', conversation_id='c', run_id='r', user_message_id='u',
        assistant_message_id='a', message='question', deadline=monotonic()+5)


@pytest.mark.parametrize('content,finish,code', [('hello','stop',None), ('','stop','MODEL_STREAM_INCOMPLETE'),
    ('hello','length','OUTPUT_LIMIT_REACHED'), ('hello',None,'MODEL_STREAM_INCOMPLETE')])
async def test_general_requires_complete_nonempty_model_stream(content, finish, code):
    from app.services.agents.general import GeneralAgent
    agent = GeneralAgent(Memory(), Model(content,finish), Settings(_env_file=None))
    if code:
        with pytest.raises(AppError) as error:
            _ = [e async for e in agent.stream(context())]
        assert error.value.code == code
    else:
        events = [e async for e in agent.stream(context())]
        assert [e.kind for e in events] == ['text_delta','completed']
        assert events[-1].result.agent_id == 'general_agent'


@pytest.mark.parametrize('clarify,status', [(False,'insufficient_evidence'),(True,'needs_clarification')])
async def test_knowledge_without_evidence_does_not_generate_facts(clarify, status):
    from app.services.agents.knowledge import KnowledgeAgent
    class Rag:
        async def retrieve(self, text):
            return {'items':[], 'revision':1, 'needs_clarification':clarify}
    model = Model()
    agent = KnowledgeAgent(Memory(), Rag(), model, Settings(_env_file=None))
    events = [e async for e in agent.stream(context())]
    assert [e.kind for e in events] == ['retrieval_result','text_delta','completed']
    assert events[-1].result.answer_status == status and model.calls == 0


async def test_knowledge_agent_retries_local_retrieval_before_failing():
    from app.services.agents.knowledge import KnowledgeAgent
    class FlakyRag:
        gateway = None
        calls = 0
        async def retrieve(self, text):
            self.calls += 1
            if self.calls == 1:
                raise AppError('RAG_TIMEOUT', '资料检索超时。', 503)
            return {'items': [], 'revision': 1, 'needs_clarification': False}
    rag = FlakyRag()
    agent = KnowledgeAgent(Memory(), rag, Model(), Settings(_env_file=None, tool_retry_backoff_seconds=0))
    events = [e async for e in agent.stream(context())]
    assert rag.calls == 2 and events[-1].result.answer_status == 'insufficient_evidence'


async def test_knowledge_agent_explains_exhausted_retrieval_failure():
    from app.services.agents.knowledge import KnowledgeAgent
    class BrokenRag:
        gateway = None
        calls = 0
        async def retrieve(self, text):
            self.calls += 1
            raise AppError('RAG_TIMEOUT', '资料检索超时。', 503)
    rag = BrokenRag()
    agent = KnowledgeAgent(Memory(), rag, Model(), Settings(_env_file=None, tool_retry_backoff_seconds=0, tool_retry_max_attempts=2))
    events = [e async for e in agent.stream(context())]
    assert rag.calls == 2
    assert [e.kind for e in events] == ['retrieval_result', 'text_delta', 'completed']
    assert events[0].status == 'no_evidence'
    assert events[-1].result.answer_status == 'insufficient_evidence'
    assert '资料检索超时' in events[1].content


@pytest.mark.parametrize('text,code', [('已收录规则[S1]',None),('猜测规则','RAG_CITATION_INVALID'),('规则[S2]','RAG_CITATION_INVALID')])
async def test_knowledge_checks_actual_citations(text, code):
    from app.services.agents.knowledge import KnowledgeAgent
    source = dict(source_id='S1',document_id='d',version_id='v',version=1,chunk_id='ch',title='规则',
        heading_path=[],line_start=1,line_end=2,page_start=None,page_end=None,content_hash='h',excerpt='规则',source_url=None)
    class WithSources(Memory):
        async def build_knowledge(self,*args):
            return await self.build(), [source]
    class Rag:
        async def retrieve(self,text):
            return {'items':[{}], 'revision':1}
    agent = KnowledgeAgent(WithSources(), Rag(), Model(text), Settings(_env_file=None))
    if code:
        with pytest.raises(AppError) as error:
            _ = [e async for e in agent.stream(context())]
        assert error.value.code == code
    else:
        events = [e async for e in agent.stream(context())]
        assert events[-1].result.cited_source_ids == ['S1']


async def test_real_sdk_usage_details_are_normalized_at_answer_boundary():
    import httpx
    from pydantic import SecretStr
    from app.adapters.llm import OpenAIModel
    from app.services.agents.general import GeneralAgent
    from test_llm import sse, chunk
    settings=Settings(_env_file=None,llm_model='test',llm_base_url='https://model.invalid/v1',llm_api_key=SecretStr('fake'))
    payload=sse(chunk({'content':'hello'}),chunk({},'stop',usage={
        'prompt_tokens':5,'completion_tokens':3,'total_tokens':8,
        'prompt_tokens_details':{'cached_tokens':2},'completion_tokens_details':None}))
    def handler(request):
        return httpx.Response(200,headers={'content-type':'text/event-stream'},content=payload.encode())
    model=OpenAIModel(settings,http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    try:
        events=[e async for e in GeneralAgent(Memory(),model,settings).stream(context())]
        assert events[-1].result.usage=={'prompt_tokens':5,'completion_tokens':3,'total_tokens':8}
    finally:
        await model.close()


@pytest.mark.parametrize('identity', ['venue_agent','billing_agent'])
@pytest.mark.parametrize('message', ['确认',' 确认！ ','确认预约','确认创建账单','confirm'])
async def test_pure_text_confirmation_only_guides_to_explicit_button(identity,message):
    from app.services.agents.business import BusinessAgent
    class NeverExecute:
        async def stream(self,*args,**kwargs):
            raise AssertionError('Text confirmation must not query or replace a preview')
            yield
    agent=BusinessAgent(identity,Memory(),NeverExecute(),Settings(_env_file=None,agent_enabled=True))
    ctx=context().model_copy(update={'message':message})
    events=[e async for e in agent.stream(ctx)]
    assert [e.kind for e in events]==['text_delta','completed']
    assert '确认按钮' in events[0].content
    assert events[-1].result.answer_status=='answered' and not events[-1].result.preview_ids


async def test_business_adapter_failure_before_stream_creation_propagates_without_hanging():
    import asyncio
    from app.services.agents.business import BusinessAgent
    class Broken:
        def stream(self,*args,**kwargs):
            raise RuntimeError('private adapter detail')
    agent=BusinessAgent('venue_agent',Memory(),Broken(),Settings(_env_file=None,agent_enabled=True))
    read=asyncio.create_task(anext(agent.stream(context())))
    done,_=await asyncio.wait({read},timeout=0.1)
    if not done:
        read.cancel()
        await asyncio.gather(read,return_exceptions=True)
    assert done, 'Adapter failure must wake the consumer immediately'
    with pytest.raises(RuntimeError,match='private adapter detail'):
        read.result()
