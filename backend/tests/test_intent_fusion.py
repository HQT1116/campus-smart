import asyncio

import pytest

from app.core.config import Settings
from app.schemas.intent import IntentClassification, IntentScores
from app.services.intent import IntentRoutingService
from app.services.intent_matchers import KeywordIntentMatcher
from app.core.errors import AppError


class History:
    async def state(self, user, cid):
        return {'context_version': 1, 'summary_text': '', 'summary_through_seq': 0}

    async def completed(self, user, cid, after=0, limit=8):
        return []


def test_saved_v5_knowledge_focus_survives_followup():
    from app.services.intent_context import routing_context
    rows=[dict(role='user',content='具体解决方案是什么'),dict(role='assistant',content='回答',
        metadata=dict(schema_version=5,state=dict(knowledge=dict(sources=[dict(document_id='d',title='技术方案')]))))]
    resolved=routing_context('这个具体怎么实现？',rows)
    assert '技术方案' in resolved.focus and '已上传文档' in resolved.matching_text


@pytest.mark.parametrize('agent,term',[('venue_agent','预约'),('billing_agent','账单')])
def test_referential_business_followup_uses_saved_domain_without_importing_parameters(agent,term):
    from app.services.intent_context import routing_context
    rows=[dict(role='user',content='原始业务问题'),dict(role='assistant',content='回答',
        metadata=dict(schema_version=5,state=dict(execution=dict(agent_id=agent))))]
    result_=routing_context('那明天呢？',rows)
    assert term in result_.matching_text and '原始业务问题' not in result_.matching_text
    assert routing_context('另外问一下知识库里面的方案',rows).matching_text=='另外问一下知识库里面的方案'


def result(**scores):
    return IntentClassification(scores=IntentScores(general=scores.get('general', 0), knowledge=scores.get('knowledge', 0),
        venue=scores.get('venue', 0), billing=scores.get('billing', 0)), needs_clarification=False)


class Branch:
    def __init__(self, value=None, error=None, delay=0): self.value, self.error, self.delay = value, error, delay
    async def classify(self, text):
        if self.delay: await asyncio.sleep(self.delay)
        if self.error: raise self.error
        return self.value


class LLM:
    def __init__(self, value=None, error=None, delay=0): self.value, self.error, self.delay = value, error, delay
    async def classify_intent(self, messages):
        if self.delay: await asyncio.sleep(self.delay)
        if self.error: raise self.error
        return self.value


def service(llm, semantic, keyword):
    return IntentRoutingService(History(), llm, Settings(_env_file=None, intent_enabled=True),
        semantic_matcher=semantic, keyword_matcher=keyword)


@pytest.mark.asyncio
async def test_three_branches_run_in_parallel_and_fuse():
    service_ = service(LLM(result(venue=.9), delay=.04), Branch(result(venue=.8), delay=.04), Branch(result(venue=.7), delay=.04))
    started = asyncio.get_running_loop().time()
    route = await service_.route('u', 'c', '场地')
    elapsed = asyncio.get_running_loop().time() - started
    assert route.route_type == 'single_agent' and route.intents == ['venue']
    assert route.source == 'fusion' and elapsed < .10


@pytest.mark.asyncio
async def test_llm_failure_uses_semantic_and_keyword():
    route = await service(LLM(error=RuntimeError()), Branch(result(knowledge=.9)), Branch(result(knowledge=.8))).route('u', 'c', '规则')
    assert route.intents == ['knowledge'] and route.source == 'fusion'


@pytest.mark.asyncio
async def test_semantic_failure_uses_llm_and_keyword():
    route = await service(LLM(result(billing=.9)), Branch(error=RuntimeError()), Branch(result(billing=.8))).route('u', 'c', '账单')
    assert route.intents == ['billing'] and route.source == 'fusion'


@pytest.mark.asyncio
async def test_all_branches_failed_handoff_is_multi_agent():
    route = await service(LLM(error=RuntimeError()), Branch(error=RuntimeError()), Branch(error=RuntimeError())).route('u', 'c', '处理一下')
    assert route.route_type == 'multi_agent' and route.source == 'fallback'
    assert len(route.target_agents) >= 2


@pytest.mark.asyncio
async def test_document_questions_are_classified_as_knowledge_by_keywords():
    matcher = KeywordIntentMatcher()
    for text in ('我的知识库里面有说具体解决方案吗', '这份文档中提到了什么', '根据上传的资料回答', '文档里面关于预约的规定是什么',
                 '这篇文章讲了什么', '刚上传的 PDF 里面有什么'):
        result = await matcher.classify(text)
        assert result is not None
        scores = result.scores.model_dump()
        assert scores['knowledge'] >= .70
        assert scores['general'] == 0


@pytest.mark.asyncio
async def test_keyword_knowledge_guard_overrides_llm_generic_route():
    route = await service(
        LLM(result(general=.99)),
        Branch(result(general=.98)),
        Branch(result(knowledge=.94)),
    ).route('u', 'c', '这份文档中提到了什么')

    assert route.route_type == 'single_agent'
    assert route.intents == ['knowledge']
    assert route.target_agents == ['knowledge_agent']


@pytest.mark.parametrize('text', [
    '我的知识库里面有说具体解决方案吗',
    '查一下知识库，有没有具体解决方案',
    '根据上传的技术文档解释长期记忆优化方案',
    '体育馆预约需要提前多久',
])
async def test_explicit_knowledge_request_uses_retrieval_despite_general_model_scores(text):
    route = await service(LLM(result(general=.99)), Branch(result(general=.98)),
                          KeywordIntentMatcher()).route('u', 'c', text)
    assert route.intents == ['knowledge']
    assert route.target_agents == ['knowledge_agent']


@pytest.mark.parametrize('text', [
    '写一份文档说明牛顿定律',
    '帮我写一篇文章',
    '根据牛顿定律解释惯性',
    '解释一下什么是知识库',
    '如何设计知识库检索功能',
    '解释一下知识库检索的原理',
    '如何上传文档到知识库',
    '帮我写一份通知',
    '帮我写一份体育馆开放时间通知',
    '不用查知识库，解释一下长期记忆',
    '不要根据文档回答，帮我写一首诗',
])
async def test_writing_concepts_and_negated_retrieval_do_not_force_knowledge(text):
    matcher = KeywordIntentMatcher()
    match = await matcher.classify(text)
    assert match is None or match.scores.knowledge < .7
    route = await service(LLM(result(general=.99)), Branch(result(general=.98)), matcher).route('u', 'c', text)
    assert route.intents == ['general']


async def test_knowledge_request_keeps_independent_general_task():
    route = await service(LLM(result(general=.99)), Branch(result(general=.98)),
        KeywordIntentMatcher()).route('u', 'c', '查一下知识库中的解决方案，再帮我写个笑话')
    assert route.route_type == 'multi_agent'
    assert route.intents == ['general', 'knowledge']


async def test_knowledge_request_keeps_independent_business_task():
    route = await service(LLM(result(venue=.99)), Branch(result(venue=.98)),
        KeywordIntentMatcher()).route('u', 'c', '查知识库中的预约规定，再帮我预约体育馆')
    assert route.intents == ['knowledge', 'venue']


async def test_business_keyword_does_not_override_other_fused_scores():
    route = await service(LLM(result(general=.99)), Branch(result(general=.98)),
        KeywordIntentMatcher()).route('u', 'c', '查我的账单')
    assert route.intents == ['general']


async def test_failed_keyword_branch_does_not_invent_knowledge_evidence():
    route = await service(LLM(result(general=.99)), Branch(result(general=.98)),
        Branch(error=RuntimeError())).route('u', 'c', '我的知识库里面有说具体解决方案吗')
    assert route.intents == ['general']


async def test_keyword_only_fallback_can_retrieve_uploaded_documents():
    route = await service(LLM(error=RuntimeError()), Branch(error=RuntimeError()),
        KeywordIntentMatcher()).route('u', 'c', '我的知识库里面有说具体解决方案吗')
    assert route.intents == ['knowledge'] and route.source == 'fusion'


async def test_explicit_knowledge_does_not_bypass_conversation_ownership():
    from app.core.errors import AppError

    class DeniedHistory(History):
        async def state(self, user, cid):
            raise AppError('CONVERSATION_NOT_FOUND', '会话不存在。', 404)

    class MustNotRun:
        async def classify_intent(self, messages):
            pytest.fail('Classification must follow authorization')
        async def classify(self, text):
            pytest.fail('Matching must follow authorization')

    branch = MustNotRun()
    routing = IntentRoutingService(DeniedHistory(), branch, Settings(_env_file=None, intent_enabled=True),
        semantic_matcher=branch, keyword_matcher=branch)
    with pytest.raises(AppError) as error:
        await routing.route('other', 'c', '我的知识库里面有说具体解决方案吗')
    assert error.value.code == 'CONVERSATION_NOT_FOUND'


async def test_explicit_document_lookup_still_honors_clarification():
    uncertain = IntentClassification(scores=IntentScores(general=.99, knowledge=0., venue=0., billing=0.),
                                     needs_clarification=True)
    route = await service(LLM(uncertain), Branch(result(general=.98)),
        KeywordIntentMatcher()).route('u', 'c', '查知识库，或者帮我写篇文章')
    assert route.route_type == 'clarification' and route.target_agents == []


@pytest.mark.parametrize('text', [
    '我的知识库里面有说具体解决方案吗',
    '根据上传的论文解释解决方案',
])
async def test_academic_enabled_routes_uploaded_material_to_knowledge(text):
    from app.schemas.intent_v2 import IntentClassificationV2, IntentScoresV2

    generic = IntentClassificationV2(scores=IntentScoresV2(
        general=.99, knowledge=0., venue=0., billing=0., academic=0.), needs_clarification=False)
    routing = IntentRoutingService(History(), LLM(generic),
        Settings(_env_file=None, intent_enabled=True, academic_enabled=True, mcp_enabled=True,
            redis_url='redis://127.0.0.1:6379/15', mcp_venue_service_token='test-venue',
            mcp_billing_service_token='test-billing', mcp_academic_service_token='test-academic'),
        semantic_matcher=Branch(generic), keyword_matcher=KeywordIntentMatcher(academic=True))
    route = await routing.route('u', 'c', text)
    assert route.schema_version == 2
    assert route.target_agents == ['knowledge_agent']


@pytest.mark.parametrize('text', [
    '这份文档里面说了什么', '文档中有没有说不需要预约',
    '知识库里面有没有说不需要使用工具的方案',
])
async def test_document_topic_does_not_become_a_business_operation(text):
    match = await KeywordIntentMatcher(academic=True).classify(text)
    assert match.scores.knowledge >= .7
    assert match.scores.venue == match.scores.billing == match.scores.academic == 0.


async def test_slow_llm_does_not_discard_completed_keyword_result():
    routing = service(LLM(result(general=.99), delay=.3), Branch(error=RuntimeError()), KeywordIntentMatcher())
    routing.settings.intent_timeout_seconds = .06
    route = await routing.route('u', 'c', '查知识库里面的解决方案')
    assert route.intents == ['knowledge'] and route.source == 'fusion'


async def test_all_classifier_timeouts_use_multi_agent_fallback():
    routing = service(LLM(result(), delay=.3), Branch(result(), delay=.3), Branch(result(), delay=.3))
    routing.settings.intent_timeout_seconds = .06
    route = await routing.route('u', 'c', '帮我处理一下')
    assert route.route_type == 'multi_agent' and route.source == 'fallback'


async def test_parent_cancellation_is_not_converted_to_fallback():
    routing = service(LLM(result(), delay=1), Branch(result(), delay=1), Branch(result(), delay=1))
    task = asyncio.create_task(routing.route('u', 'c', '查知识库'))
    await asyncio.sleep(.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.parametrize('question,expected', [
    ('这个方案具体怎么实现？', ['knowledge']),
    ('还有其他解决方案吗？', ['knowledge']),
    ('换个话题，解释一下牛顿定律', ['general']),
    ('帮我写一首诗', ['general']),
])
async def test_followup_uses_saved_document_focus_without_inheriting_new_topic(question, expected):
    class FocusHistory(History):
        async def completed(self, *args, **kwargs):
            return [dict(role='user', content='根据上传的文档介绍长期记忆解决方案', run_id='r'),
                    dict(role='assistant', content='方案见资料[S1]', run_id='r',
                         metadata={'knowledge': {'sources': [{'title': '长期记忆技术方案', 'document_id': 'd'}]}})]
    routing = service(LLM(result(general=.99)), Branch(result(general=.98)), KeywordIntentMatcher())
    routing.repo = FocusHistory()
    route = await routing.route('u', 'c', question)
    assert route.intents == expected


async def test_semantic_examples_are_embedded_individually():
    from app.services.intent_matchers import EmbeddingIntentMatcher
    class Embedding:
        async def embed(self, texts):
            assert all('；' not in text for text in texts)
            return [[1., 0.] for _ in texts]
    match = await EmbeddingIntentMatcher(Embedding()).classify('文档中的解决方案')
    assert match.scores.knowledge > 0


def test_semantic_cosine_does_not_promote_weak_match():
    from app.services.intent_matchers import EmbeddingIntentMatcher
    assert EmbeddingIntentMatcher._cosine([1.,0.],[.6,.8]) == pytest.approx(.6)
    assert EmbeddingIntentMatcher._cosine([1.,0.],[0.,1.]) == 0


async def test_unmatched_semantic_branch_abstains_instead_of_diluting_keyword():
    from app.services.intent_matchers import EmbeddingIntentMatcher
    class Embedding:
        async def embed(self,texts):
            return [[1.,0.] if len(texts)>1 else [.6,.8] for _ in texts]
    assert await EmbeddingIntentMatcher(Embedding()).classify('设计agent，如何设计长期记忆') is None


@pytest.mark.parametrize('semantic_available',[False,True])
@pytest.mark.parametrize('academic',[False,True])
async def test_first_technical_design_question_stays_general_when_llm_fails(semantic_available,academic):
    scores=dict(general=.9,knowledge=.8,venue=.8,billing=.8)
    if academic:
        from app.schemas.intent_v2 import IntentClassificationV2,IntentScoresV2
        classification=IntentClassificationV2(scores=IntentScoresV2(**scores,academic=.8),needs_clarification=False)
    else: classification=result(**scores)
    semantic=Branch(classification) if semantic_available else Branch(error=TimeoutError())
    cfg=Settings(_env_file=None,intent_enabled=True).model_copy(update={'academic_enabled':academic})
    routing=IntentRoutingService(History(),LLM(error=TimeoutError()),cfg,
        semantic_matcher=semantic,keyword_matcher=KeywordIntentMatcher(academic=academic))
    route=await routing.route(
        'u','c','设计agent，如何设计长期记忆')
    assert route.route_type=='single_agent' and route.intents==['general']


async def test_optional_catalog_failure_does_not_discard_llm_or_keyword_route():
    routing=service(LLM(result(knowledge=.99)),Branch(error=RuntimeError()),KeywordIntentMatcher())
    async def failed_catalog(): raise RuntimeError('metadata offline')
    routing.catalog_provider=failed_catalog
    route=await routing.route('u','c','查询知识库中的方案')
    assert route.intents==['knowledge'] and route.source=='fusion'
