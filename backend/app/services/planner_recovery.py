"""Retry planning transport failures without replaying specialist actions."""
import asyncio
import logging
import random
from time import monotonic

from app.core.errors import AppError
from app.services.agent_results import GoalValidator
from app.services.run_budget import current_budget

log=logging.getLogger(__name__)
TRANSIENT=frozenset(('MODEL_TIMEOUT','MODEL_CONNECTION_ERROR','MODEL_RATE_LIMITED','MODEL_UNAVAILABLE'))
RECOVERABLE=frozenset(('PLANNER_REVIEW_TIMEOUT','PLANNER_UNAVAILABLE'))


async def decide_with_recovery(model,request,settings):
    budget=current_budget.get()
    deadline=(budget.deadline if budget else monotonic()+settings.chat_total_timeout_seconds)
    deadline-=settings.planner_compose_timeout_seconds+settings.orchestration_finalize_reserve_seconds
    phase='首次任务规划' if not request.state.tasks else '任务复评'
    for attempt in range(2):
        began=monotonic()
        try:
            if deadline<=began: raise TimeoutError()
            async with asyncio.timeout(min(settings.planner_review_timeout_seconds,deadline-began)):
                return await model.decide_loop(request)
        except (TimeoutError,AppError) as error:
            if isinstance(error,AppError) and error.code not in TRANSIENT: raise
            timeout=isinstance(error,TimeoutError) or error.code=='MODEL_TIMEOUT'
            code='PLANNER_REVIEW_TIMEOUT' if timeout else 'PLANNER_UNAVAILABLE'
            label='超时' if timeout else '服务暂时不可用'
            message=phase+label+'；'
            message+=('本轮尚未启动任何子任务，请稍后重试。' if not request.state.tasks else
                '已停止新增任务，以下保留已完成的结果；未完成事项请稍后重试。')
            failure=AppError(code,message,503)
            log.warning('planner_attempt_failed phase=%s attempt=%d code=%s elapsed_ms=%d',
                'initial' if not request.state.tasks else 'review',attempt+1,code,round((monotonic()-began)*1000))
            delay=settings.tool_retry_backoff_seconds*random.uniform(.8,1.2)
            if attempt or deadline-monotonic()<=delay+.05:
                raise failure from None
            if budget:
                # The coordinator alone uses this allowance. Keep one model
                # request for final composition; physical calls reserve in the adapter.
                if budget.planner_retries>=1 or budget.llm_calls>=budget.llm_limit-1:
                    raise failure from None
                budget.planner_retries+=1
            if delay: await asyncio.sleep(delay)


def assess_committed_goals(state,evidence):
    """Only declare success when the existing evidence validator permits it."""
    reports=[task.report for task in state.tasks if task.report]
    goals=[]
    for goal in state.goals:
        if goal.assessment.status!='pending':
            goals.append(goal)
            continue
        related=[report for report in reports if goal.goal_id in report.goal_ids]
        answered=[report for report in related if report.execution_status=='completed' and report.outcome=='answered']
        previews=[report for report in related if report.preview_ids]
        clarified=[report for report in related if report.outcome=='needs_clarification']
        candidates=[]
        if answered: candidates.append(('satisfied',answered))
        if previews: candidates.append(('awaiting_confirmation',previews))
        if clarified: candidates.append(('needs_clarification',clarified))
        assessment=goal.assessment.model_copy(update={'status':'unable_to_complete'})
        for status,supporting in candidates:
            proposal=type(goal.assessment)(goal_id=goal.goal_id,status=status,
                supporting_task_ids=[report.task_id for report in supporting],
                evidence_refs=list(dict.fromkeys(ref for report in supporting for ref in report.evidence_refs)))
            try:
                assessment=GoalValidator().validate(proposal,goal,reports,evidence)
                break
            except AppError as error:
                if error.code!='PLANNER_DECISION_INVALID': raise
        goals.append(goal.model_copy(update={'assessment':assessment}))
    return goals
