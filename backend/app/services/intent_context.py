"""Bounded, non-authoritative conversation focus used only for routing."""
import re
from dataclasses import dataclass

from app.services.intent_matchers import knowledge_request_evidence


@dataclass(frozen=True)
class IntentContext:
    matching_text: str
    focus: str = ''


def routing_context(question, rows):
    if (len(question) > 160 or re.search(r'换.*话题|另外问|不谈|不查|不要|不用|帮我写|写一|查.*账单|我的预约|帮我预约|检索.*论文', question)
            or not re.search(r'这个|那个|这些|那些|它|该方案|还有|继续|具体呢|详细一点|再详细|为什么呢|^那.+呢', question)):
        return IntentContext(question)
    last_user = next((row.get('content', '') for row in reversed(rows) if row.get('role') == 'user'), '')
    last_assistant = next((row for row in reversed(rows) if row.get('role') == 'assistant'), {})
    metadata = last_assistant.get('metadata') or {}
    state = metadata.get('state') or metadata
    knowledge = state.get('knowledge') or (metadata if metadata.get('answer_mode') == 'knowledge' else {})
    if not knowledge:
        tasks = state.get('tasks') or (state.get('orchestration') or {}).get('tasks') or []
        sources = [s for task in tasks for s in (task.get('knowledge') or {}).get('sources', [])]
        if not sources:
            sources = [entry.get('source') for entry in state.get('evidence', [])
                       if entry.get('kind') == 'knowledge' and isinstance(entry.get('source'), dict)]
        knowledge = {'sources': sources}
    sources = knowledge.get('sources') or []
    documents = {s.get('document_id') for s in sources if s.get('document_id')}
    if len(documents) > 1:
        return IntentContext(question)
    if sources or knowledge_request_evidence(last_user).requested:
        titles = list(dict.fromkeys(s.get('title', '')[:120] for s in sources))[:2]
        focus = ('；'.join(titles) + '；' + last_user[:500]).strip('；')
        return IntentContext(f'根据已上传文档，围绕“{focus}”继续回答：{question}', focus)
    agent = (state.get('execution') or {}).get('agent_id')
    domain = {'venue_agent':'场馆预约服务', 'billing_agent':'本人账单服务', 'academic_agent':'外部论文检索'}.get(agent)
    if domain:
        return IntentContext(f'继续咨询{domain}：{question}', domain)
    return IntentContext(question)
