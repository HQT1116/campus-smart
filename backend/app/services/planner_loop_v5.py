"""Planner validation and final composition over committed specialist reports."""
import asyncio
import re
from pydantic import ValidationError
from app.core.errors import AppError
from app.schemas.agent_runtime_v5 import TaskAssignment
from app.schemas.planner_loop_v5 import (PlannerLoopDecision,GoalSnapshot,ValidatedDecision,FinalAnswerDraft,
    FinalAnswer,AnswerSection,CompositionRequest)
from app.services.agent_results import BindingRegistry,GoalValidator,fail
from app.services.planner_recovery import decide_with_recovery


TITLES={'general':'通用问答','knowledge':'校园资料','venue':'场馆服务','billing':'账单服务','academic':'学术论文'}
STATUS_TEXT={'pending':'该事项尚未完成。','satisfied':'该事项已得到答复。',
    'needs_clarification':'该事项需要补充信息，请核对缺失字段。',
    'awaiting_confirmation':'已保存模拟预览，请在业务面板核对并独立确认；尚未产生预约或账单结果。',
    'unable_to_complete':'该事项未完成，当前无法继续自动处理。',
    'condition_not_met':'前置条件不成立，后续操作未执行。'}


def _bounded_text(text,limit):
    if len(text.encode())<=limit: return text
    suffix='…（内容已缩短，请展开事项结果）'
    return text.encode()[:limit-len(suffix.encode())].decode('utf-8',errors='ignore')+suffix


class PlannerLoopService:
    def __init__(self,model,settings): self.model,self.settings=model,settings

    async def decide(self,request,evidence):
        try:
            raw=await decide_with_recovery(self.model,request,self.settings)
            proposal=PlannerLoopDecision.model_validate(raw.model_dump() if hasattr(raw,'model_dump') else raw)
        except (ValidationError,ValueError,TypeError): fail('PLANNER_DECISION_INVALID')
        state=request.state
        first=not any(g.spec for g in state.goals)
        if first:
            if [(g.goal_id,g.intent) for g in proposal.proposed_goals]!=[(g.goal_id,g.intent) for g in state.goals]: fail('PLANNER_DECISION_INVALID')
            goals=[]
            for old,spec in zip(state.goals,proposal.proposed_goals):
                if spec.request_excerpt not in request.message: fail('PLANNER_DECISION_INVALID')
                kinds={c.kind for c in spec.completion_criteria}
                required='answer_available' if spec.intent=='general' else 'evidence_available' if spec.intent in ('knowledge','academic') else None
                if required and required not in kinds: fail('PLANNER_DECISION_INVALID')
                if spec.intent in ('venue','billing') and not kinds <= {'query_result_available','preview_ready'}: fail('PLANNER_DECISION_INVALID')
                if spec.intent in ('venue','billing') and any(c.kind=='query_result_available' and c.output_type not in
                    ({'venue_list','venue_availability','reservation_list'} if spec.intent=='venue' else {'bill_summary'}) for c in spec.completion_criteria):
                    fail('PLANNER_DECISION_INVALID')
                goals.append(old.model_copy(update={'spec':spec}))
        else:
            if proposal.proposed_goals: fail('PLANNER_DECISION_INVALID')
            goals=list(state.goals)
        if [a.goal_id for a in proposal.goal_assessments]!=[g.goal_id for g in goals]: fail('PLANNER_DECISION_INVALID')
        reports=[t.report for t in state.tasks if t.report]
        validator=GoalValidator()
        goals=[g.model_copy(update={'assessment':validator.validate(a,g,reports,evidence)}) for g,a in zip(goals,proposal.goal_assessments)]
        if any(g.assessment.status=='satisfied' and n.assessment.status!='satisfied' for g,n in zip(state.goals,goals)):
            fail('PLANNER_DECISION_INVALID')
        assignments=[]
        if proposal.decision=='continue':
            if not request.remaining_rounds or len(proposal.next_tasks)>request.max_new_tasks: fail('PLANNER_DECISION_INVALID')
            if proposal.reason_code not in ('initial_plan','additional_evidence_required','dependent_task_ready','recoverable_read_retry'): fail('PLANNER_DECISION_INVALID')
            for task in proposal.next_tasks:
                if task.request_excerpt not in request.message or not set(task.goal_ids)<={g.goal_id for g in goals}: fail('PLANNER_DECISION_INVALID')
                if any(next(g for g in goals if g.goal_id==gid).assessment.status in ('satisfied','awaiting_confirmation','condition_not_met') for gid in task.goal_ids):
                    fail('PLANNER_DECISION_INVALID')
                if task.purpose.startswith('prepare_'):
                    expected='venue' if task.purpose=='prepare_reservation' else 'billing'
                    relevant=[g for g in goals if g.goal_id in task.goal_ids and g.intent==expected]
                    if not relevant or not any(c.kind=='preview_ready' for g in relevant for c in g.spec.completion_criteria): fail('PLANNER_DECISION_INVALID')
                    # Explicit write intent in original scope; a proposal cannot create permission.
                    words=('预约','预览') if expected=='venue' else ('创建','生成','预览','新增')
                    if not any(w in request.message for w in words): fail('PLANNER_DECISION_INVALID')
                    denied=('不要','无需','不需要','禁止','别','勿')
                    clauses=re.split('[，。；,;!?！？]',request.message)
                    for clause in clauses:
                        if any(w in clause for w in words) and any(w in clause for w in denied): fail('PLANNER_DECISION_INVALID')
                    if expected=='venue' and not any(w in task.request_excerpt for w in ('预览','帮我预约','帮忙预约','预约一下','则预约','就预约','要预约','请预约')):
                        fail('PLANNER_DECISION_INVALID')
                    if any(w in task.request_excerpt for w in ('如果','若','前提','条件','才')) and task.execution_condition is None:
                        fail('PLANNER_DECISION_INVALID')
                    if any(w in task.request_excerpt for w in ('欠费','余额','缴清','付清','支付','收费','价格')):
                        fail('PLANNER_DECISION_INVALID')
                if task.supersedes_task_id:
                    old=next((t for t in state.tasks if t.assignment.task_id==task.supersedes_task_id),None)
                    if not old or old.status!='failed' or old.assignment.purpose.startswith('prepare_') or task.purpose.startswith('prepare_'):
                        fail('PLANNER_DECISION_INVALID')
                inputs=BindingRegistry().resolve(task,reports,request.message,request.draft_refs,len(state.rounds)+1)
                number=len(state.tasks)+len(assignments)+1
                assignments.append(TaskAssignment(**task.model_dump(),task_id=f't{number}',ordinal=number,
                    round_no=len(state.rounds)+1,resolved_inputs=inputs))
        else:
            statuses={g.assessment.status for g in goals}
            expected=('needs_clarification' if 'needs_clarification' in statuses else
                'awaiting_confirmation' if 'awaiting_confirmation' in statuses else
                'unable_to_complete' if statuses & {'pending','unable_to_complete'} else 'finalize')
            if proposal.decision!=expected: fail('PLANNER_DECISION_INVALID')
            reasons={'finalize':{'goals_satisfied','condition_not_met'},'needs_clarification':{'missing_input'},
                'awaiting_confirmation':{'user_confirmation_required'},
                'unable_to_complete':{'unsupported_capability','insufficient_evidence','no_progress','budget_exhausted'}}
            if proposal.reason_code not in reasons[proposal.decision]: fail('PLANNER_DECISION_INVALID')
        return ValidatedDecision(proposal=proposal,goals=goals,assignments=assignments)

    async def compose(self,state,message,decision,*,recovery_error=None):
        composition='model_generated'
        try:
            if recovery_error: raise recovery_error
            observations=[]
            from app.services.run_budget import current_memory_context,current_prepared_memory
            context=current_memory_context.get();scoped=current_prepared_memory.get()
            if getattr(self,'memory',None) and context and scoped:
                observations=await self.memory.recall(context,'planner',scoped[3],{'phase':'compose'})
            async with asyncio.timeout(self.settings.planner_compose_timeout_seconds):
                raw=await self.model.compose_answer(CompositionRequest(message=message,state=state,decision=decision,memory_observations=observations))
                draft=FinalAnswerDraft.model_validate(raw.model_dump() if hasattr(raw,'model_dump') else raw)
            self._validate_answer(draft,state)
        except (TimeoutError,AppError,ValueError,TypeError,ValidationError):
            composition='deterministic_fallback'
            draft=self._fallback(state)
        previews=list(dict.fromkeys(p for t in state.tasks if t.report for p in t.report.preview_ids))
        notices=[]
        if recovery_error: notices.append(recovery_error.message)
        for goal in state.goals:
            if goal.assessment.status!='satisfied': notices.append(TITLES[goal.intent]+'：'+STATUS_TEXT[goal.assessment.status])
        for task in state.tasks:
            if task.report and task.status in ('failed','interrupted'):
                notices.append(TITLES[task.assignment.agent_id.removesuffix('_agent')]+'事项未完成：'+task.report.error.message)
            if task.report:
                for item in task.report.unresolved_items:
                    notices.append(item.message+('（'+ '、'.join(item.missing_fields)+'）' if item.missing_fields else ''))
        notices.extend(request.question for request in draft.user_requests if request.kind=='clarification')
        # Keep all state notices within the total capacity before allocating answer space.
        notices=[_bounded_text(text,512) for text in dict.fromkeys(notices)]
        suffix=('\n\n'+'\n\n'.join(notices)) if notices else ''
        content='\n\n'.join(s.text for s in draft.sections)+suffix
        if len(content.encode())>32768:
            draft=self._fallback(state,compact=True).model_copy(update={'user_requests':draft.user_requests})
            section_limit=(32768-len(suffix.encode())-2*(len(draft.sections)-1))//len(draft.sections)
            draft=draft.model_copy(update={'sections':[s.model_copy(update={'text':_bounded_text(s.text,section_limit)}) for s in draft.sections]})
            content='\n\n'.join(s.text for s in draft.sections)+suffix
            composition='deterministic_fallback'
        return FinalAnswer(**draft.model_dump(),decision=decision,goal_statuses=[g.assessment for g in state.goals],
            preview_ids=previews,evidence=state.evidence,composition_status=composition,content=content)

    def _validate_answer(self,draft,state):
        goals={g.goal_id for g in state.goals}
        if set(g for s in draft.sections for g in s.goal_ids)!=goals: fail('PLANNER_COMPOSITION_INVALID')
        tasks={t.assignment.task_id:t for t in state.tasks}
        evidence={e.evidence_id:e for e in state.evidence}
        for section in draft.sections:
            if not set(section.goal_ids)<=goals or not set(section.task_refs)<=set(tasks): fail('PLANNER_COMPOSITION_INVALID')
            if any(not set(section.goal_ids)&set(tasks[t].assignment.goal_ids) for t in section.task_refs): fail('PLANNER_COMPOSITION_INVALID')
            for ref in section.evidence_refs:
                entry=evidence.get(ref)
                if not entry or entry.task_id not in section.task_refs or tasks[entry.task_id].status!='completed': fail('PLANNER_COMPOSITION_INVALID')
            cited={'e'+n for n in re.findall(r'\[E([1-9][0-9]?)\]',section.text)}
            if not cited<=set(section.evidence_refs): fail('PLANNER_COMPOSITION_INVALID')
            for gid in section.goal_ids:
                goal=next(g for g in state.goals if g.goal_id==gid)
                if goal.intent!='general' and goal.assessment.status=='satisfied' and not section.evidence_refs: fail('PLANNER_COMPOSITION_INVALID')
                if goal.intent in ('knowledge','academic') and goal.assessment.status=='satisfied' and not cited: fail('PLANNER_COMPOSITION_INVALID')
        previews={p for t in state.tasks if t.report for p in t.report.preview_ids}
        for request in draft.user_requests:
            if not set(request.goal_ids)<=goals: fail('PLANNER_COMPOSITION_INVALID')
            if request.kind=='confirmation' and request.preview_id not in previews: fail('PLANNER_COMPOSITION_INVALID')

    def _fallback(self,state,compact=False):
        sections=[]
        for goal in state.goals:
            reports=[t.report for t in state.tasks if t.report and goal.goal_id in t.assignment.goal_ids]
            successful=[r for r in reports if r.execution_status=='completed']
            texts=[r.answer for r in successful]
            if compact: texts=[r.answer[:800] for r in successful]
            text=TITLES[goal.intent]+'：\n'+('\n'.join(texts) if texts else STATUS_TEXT[goal.assessment.status])
            sections.append(AnswerSection(goal_ids=[goal.goal_id],text=text[:8000],
                task_refs=[r.task_id for r in successful],evidence_refs=list(dict.fromkeys(e for r in successful for e in r.evidence_refs))))
        return FinalAnswerDraft(sections=sections)
