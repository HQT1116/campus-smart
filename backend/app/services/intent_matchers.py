"""Local intent template matchers used as bounded routing fallbacks.

The keyword matcher is deliberately deterministic and has no external
dependency.  The semantic matcher is an optional adapter around the configured
embedding service; callers can inject another implementation in tests or in a
different deployment.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Protocol

from app.schemas.intent import IntentClassification, IntentScores


TEMPLATES: dict[str, tuple[str, ...]] = {
    'general': ('通用问答', '学习计划', '学习建议', '解释一下', '写一份', '怎么学习', '如何设计', '怎么设计', '你好', '谢谢'),
    'knowledge': ('校历', '规章制度', '学校规定', '办事流程', '申请流程', '通知',
                  '开放时间', '预约规则', '校园资料', '查询知识库内容', '根据上传的文档回答',
                  '文档中的具体解决方案', '总结这篇文章', '上传的技术资料', 'PDF中的内容'),
    'venue': ('场馆', '篮球场', '体育馆', '预约场地', '预约场馆', '空闲场地', '我的预约', '预约'),
    'billing': ('账单', '待缴', '缴费', '充值', '费用', '欠费', '我的账单'),
    'academic': ('论文', '文献', 'arxiv', '摘要', '研究论文'),
}
SEMANTIC_EXAMPLES = {
    'general': ('解释一下牛顿定律', '帮我写一份学习计划', '聊聊大学生活'),
    'knowledge': ('我的知识库里面有说具体解决方案吗', '根据上传文档解释技术方案', '学校体育馆预约规定是什么'),
    'venue': ('查明天体育馆空闲时段', '帮我预约篮球场', '查询我的场馆预约'),
    'billing': ('查询我的待缴账单', '帮我创建模拟账单预览', '我还有多少费用未缴'),
    'academic': ('查找关于长期记忆的研究论文', '检索arxiv文献', '比较这些论文的摘要'),
}

_CLAUSE_SEPARATOR = re.compile(
    r'[，,。.!！?？；;\n]|然后|同时|另外|(?:并且|并|再)(?=帮我|替我|请|查|写|聊|解释)')
_SOURCE = r'(?:知识库|文档|资料|文件|文章|文本|pdf|手册)'
_SOURCE_REQUEST = re.compile(
    rf'(?:这份|那份|这篇|那篇|该|上述){_SOURCE}'
    rf'|(?:已上传的?|刚上传的?|刚才上传的?|上传的)[^，,。；;！？\n]{{0,24}}(?:{_SOURCE}|论文)'
    rf'|{_SOURCE}(?:里|中|内|内容|提到|讲了|说了|有没有|是否)'
    rf'|(?:根据|依据|参考|查阅|查找|查询|检索|搜索|查看|阅读|总结|概括|解读|查(?:一下)?|读(?:一下)?|看(?:一下)?)'
    rf'(?:我的|已上传的|上传的|刚上传的|这份|那份|这篇|那篇|该|上述|\s)*{_SOURCE}')
_NEGATED_RETRIEVAL = re.compile(
    r'(?:不要|不用|无需|别|不必|不需要|不想)(?:再|去|帮我|替我)?(?:查|检索|搜索|读|参考|根据|使用|用|看)'
    r'|不(?:查|检索|搜索)')
_CAMPUS_POLICY = re.compile(
    r'校历|规章制度|学校规定|校园资料|办事流程|申请流程|通知|开放时间'
    r'|预约(?:的)?(?:规定|规则|流程|要求)'
    r'|(?:体育馆|场馆|篮球场|预约).{0,20}(?:提前多久|申请条件)'
    r'|(?:账单|缴费).{0,12}(?:规定|规则|流程|要求)')
_GENERAL_TASKS = ('学习计划', '学习建议', '解释一下', '怎么学习', '写', '润色', '翻译', '聊', '笑话')


def _is_knowledge_request(clause: str) -> bool:
    # Negation applies to the requested lookup, not arbitrary phrases in the
    # document such as “文档中有没有说不需要预约”.
    source = _SOURCE_REQUEST.search(clause)
    if source:
        return not _NEGATED_RETRIEVAL.search(clause[:source.end()])
    if re.search(r'写|起草|润色|翻译', clause):
        return False
    policy = _CAMPUS_POLICY.search(clause)
    return bool(policy and not _NEGATED_RETRIEVAL.search(clause[:policy.end()]))


@dataclass(frozen=True)
class KnowledgeRequestEvidence:
    requested: bool
    independent_general: bool


def knowledge_request_evidence(text: str) -> KnowledgeRequestEvidence:
    clauses = [part.strip() for part in _CLAUSE_SEPARATOR.split(text.casefold()) if part.strip()]
    return KnowledgeRequestEvidence(
        requested=any(_is_knowledge_request(part) for part in clauses),
        independent_general=any(not _is_knowledge_request(part) and
                                any(term in part for term in _GENERAL_TASKS) for part in clauses))


class SemanticMatcher(Protocol):
    async def classify(self, text: str) -> IntentClassification | None: ...


def _classification(scores: dict[str, float], *, academic: bool) -> IntentClassification:
    if academic:
        from app.schemas.intent_v2 import IntentClassificationV2, IntentScoresV2
        return IntentClassificationV2(scores=IntentScoresV2(**scores), needs_clarification=False)
    return IntentClassification(scores=IntentScores(**scores), needs_clarification=False)


class KeywordIntentMatcher:
    """Match domain templates without calling a model or external service."""

    def __init__(self, *, academic: bool = False):
        self.intents = ('general', 'knowledge', 'venue', 'billing', 'academic') if academic else (
            'general', 'knowledge', 'venue', 'billing')

    async def classify(self, text: str) -> IntentClassification | None:
        value = text.casefold()
        scores = {intent: 0.0 for intent in self.intents}
        for clause in _CLAUSE_SEPARATOR.split(value):
            if _is_knowledge_request(clause):
                scores['knowledge'] = .94
                # A document's topic does not create a separate business or
                # external-paper-search task. Other clauses are still matched.
                continue
            for intent in self.intents:
                if intent == 'knowledge':
                    continue
                matches = [term for term in TEMPLATES[intent] if term.casefold() in clause]
                score = min(1.0, 0.58 + 0.18 * len(matches)) if matches else 0.0
                scores[intent] = max(scores[intent], score)
        domain_hits = any(scores[intent] for intent in self.intents if intent != 'general')
        if domain_hits and not knowledge_request_evidence(text).independent_general:
            scores['general'] = 0.0
        elif not domain_hits and any(term.casefold() in value for term in TEMPLATES['general']):
            scores['general'] = 0.88
        if not domain_hits and scores['general'] == 0.0:
            return None
        # Phrases such as “帮我处理一下” contain no safe template signal.
        # Returning low scores lets the fusion layer ask for clarification.
        return _classification(scores, academic='academic' in self.intents)


class EmbeddingIntentMatcher:
    """Semantic matcher backed by an injected embedding adapter."""

    def __init__(self, embedding, *, academic: bool = False, min_confidence: float = .70):
        self.embedding = embedding
        self.min_confidence = min_confidence
        self.intents = ('general', 'knowledge', 'venue', 'billing', 'academic') if academic else (
            'general', 'knowledge', 'venue', 'billing')
        self._vectors: dict[str, list[list[float]]] | None = None

    @staticmethod
    def _cosine(left: list[float], right: list[float]) -> float:
        if len(left) != len(right):
            raise ValueError('embedding dimensions differ')
        dot = sum(a * b for a, b in zip(left, right))
        left_norm = math.sqrt(sum(a * a for a in left))
        right_norm = math.sqrt(sum(b * b for b in right))
        if not left_norm or not right_norm:
            return 0.0
        return max(0.0, min(1.0, dot / (left_norm * right_norm)))

    async def _template_vectors(self) -> dict[str, list[list[float]]]:
        if self._vectors is None:
            texts = [text for intent in self.intents for text in SEMANTIC_EXAMPLES[intent]]
            vectors = await self.embedding.embed(texts)
            if len(vectors) != len(texts):
                raise ValueError('invalid template embedding count')
            self._vectors = {intent: vectors[i*3:i*3+3] for i,intent in enumerate(self.intents)}
        return self._vectors

    async def classify(self, text: str) -> IntentClassification | None:
        vectors = await self._template_vectors()
        query = (await self.embedding.embed([text]))[0]
        scores = {intent: max(self._cosine(query, vector) for vector in examples) for intent, examples in vectors.items()}
        if max(scores.values()) < self.min_confidence:
            return None
        return _classification(scores, academic='academic' in self.intents)

