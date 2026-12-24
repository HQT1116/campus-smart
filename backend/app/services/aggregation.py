from dataclasses import dataclass
from app.core.errors import AppError

TITLES={'general_agent':'通用问答','knowledge_agent':'校园资料','venue_agent':'场馆服务','billing_agent':'账单服务','academic_agent':'学术论文'}


@dataclass(frozen=True)
class RenderedResult:
    content: str
    aggregate_status: str
    answer_status: str
    preview_ids: tuple[str,...]


class ResultRenderer:
    def render(self,tasks):
        sections=[]
        for task in sorted(tasks,key=lambda t:t.ordinal):
            title=TITLES[task.agent_id]
            if task.status=='completed':
                note={'pending_confirmation':'（待分别确认）','needs_clarification':'（需补充信息）',
                      'insufficient_evidence':'（资料不足）'}.get(task.answer_status,'')
                body=task.content
            else:
                note='（已中断）' if task.status=='interrupted' else '（处理失败）'
                body=task.error.message if task.error else '本事项未执行完成。'
                if task.preview_ids: body+=' 已保存业务预览，请查看后决定是否确认。'
            sections.append(f'### {title}{note}\n\n{body}')
        content='\n\n'.join(sections)
        if len(content.encode('utf-8'))>81920:
            raise AppError('MULTI_AGENT_RESULT_LIMIT','本轮汇总超过容量，请查看各事项结果。',503)
        completed=[t for t in tasks if t.status=='completed']
        aggregate='success' if len(completed)==len(tasks) else 'partial_success' if completed else 'failed'
        statuses={t.answer_status for t in tasks}
        answer='partial_answer' if aggregate=='partial_success' else 'failed' if aggregate=='failed' else next(
            (s for s in ('pending_confirmation','needs_clarification','insufficient_evidence') if s in statuses),'answered')
        previews=tuple(dict.fromkeys(p for t in tasks for p in t.preview_ids))
        return RenderedResult(content,aggregate,answer,previews)
