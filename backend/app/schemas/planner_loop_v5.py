"""Version four is separate from the immutable M1 plan contract."""
from typing import Literal
from pydantic import Field, model_validator
from app.schemas.agent_v5 import RoutingSummary
from app.schemas.intent_v2 import IntentId
from app.schemas.agent_runtime_v5 import (RuntimeModel, GoalId, TaskId, EvidenceId, GoalSpec, TaskProposal,
    TaskAssignment, TaskReport, EvidenceRef)
from app.schemas.orchestration import SafeError
from app.schemas.memory import MemoryObservation

Decision = Literal['continue','finalize','needs_clarification','awaiting_confirmation','unable_to_complete']
GoalStatus = Literal['pending','satisfied','needs_clarification','awaiting_confirmation','unable_to_complete','condition_not_met']
Reason = Literal['initial_plan','additional_evidence_required','dependent_task_ready','recoverable_read_retry',
    'goals_satisfied','condition_not_met','missing_input','user_confirmation_required','unsupported_capability',
    'insufficient_evidence','no_progress','budget_exhausted']


class UnresolvedRef(RuntimeModel):
    task_id: TaskId
    item_index: int = Field(ge=0,le=3)


class GoalAssessment(RuntimeModel):
    goal_id: GoalId
    status: GoalStatus = 'pending'
    supporting_task_ids: list[TaskId] = Field(default_factory=list,max_length=8)
    evidence_refs: list[EvidenceId] = Field(default_factory=list,max_length=64)
    unresolved_item_refs: list[UnresolvedRef] = Field(default_factory=list,max_length=8)


class GoalSnapshot(RuntimeModel):
    goal_id: GoalId
    intent: IntentId
    spec: GoalSpec | None = None
    assessment: GoalAssessment

    @model_validator(mode='after')
    def consistent(self):
        if self.assessment.goal_id != self.goal_id: raise ValueError('Goal identity mismatch')
        if self.spec and (self.spec.goal_id != self.goal_id or self.spec.intent != self.intent):
            raise ValueError('Goal scope mismatch')
        return self


class PlannerLoopDecision(RuntimeModel):
    decision: Decision
    reason_code: Reason
    proposed_goals: list[GoalSpec] = Field(default_factory=list,max_length=5)
    goal_assessments: list[GoalAssessment] = Field(max_length=5)
    next_tasks: list[TaskProposal] = Field(default_factory=list,max_length=4)

    @model_validator(mode='after')
    def consistent(self):
        if (self.decision == 'continue') != bool(self.next_tasks): raise ValueError('Invalid next task set')
        if len({t.agent_id for t in self.next_tasks}) != len(self.next_tasks): raise ValueError('Duplicate agent in batch')
        ids = [g.goal_id for g in self.goal_assessments]
        if len(set(ids)) != len(ids): raise ValueError('Duplicate assessment')
        return self


class StepSnapshot(RuntimeModel):
    step_no: int = Field(ge=1,le=5)
    action_kind: Literal['tool','retrieve','finish']
    action_name: str
    status: Literal['running','succeeded','failed','blocked','interrupted']
    elapsed_ms: int = Field(ge=0)
    error_code: str | None = None


class TaskSnapshotV4(RuntimeModel):
    assignment: TaskAssignment
    status: Literal['pending','running','completed','failed','interrupted'] = 'pending'
    steps: list[StepSnapshot] = Field(default_factory=list,max_length=5)
    report: TaskReport | None = None

    @model_validator(mode='after')
    def consistent(self):
        terminal = self.status in ('completed','failed','interrupted')
        if terminal != (self.report is not None): raise ValueError('Task terminal report mismatch')
        if self.report and (self.report.execution_status != self.status or
            any(getattr(self.report,k) != getattr(self.assignment,k) for k in ('task_id','agent_id','round_no','goal_ids'))):
            raise ValueError('Report identity mismatch')
        if [s.step_no for s in self.steps] != list(range(1,len(self.steps)+1)): raise ValueError('Step order')
        if terminal and any(s.status=='running' for s in self.steps): raise ValueError('Unsettled terminal steps')
        return self


class RoundSnapshot(RuntimeModel):
    round_no: int = Field(ge=1,le=3)
    plan_status: Literal['completed'] = 'completed'
    task_ids: list[TaskId] = Field(min_length=1,max_length=4)
    review_status: Literal['pending','completed','interrupted','failed'] = 'pending'
    validated_decision: Decision | None = None
    safe_reason_code: Reason | None = None


class AnswerSection(RuntimeModel):
    goal_ids: list[GoalId] = Field(min_length=1,max_length=5)
    text: str = Field(min_length=1,max_length=8000)
    evidence_refs: list[EvidenceId] = Field(default_factory=list,max_length=64)
    task_refs: list[TaskId] = Field(default_factory=list,max_length=8)


class UserRequest(RuntimeModel):
    kind: Literal['clarification','confirmation']
    goal_ids: list[GoalId] = Field(min_length=1,max_length=5)
    missing_fields: list[str] = Field(default_factory=list,max_length=8)
    question: str | None = Field(default=None,min_length=1,max_length=1000)
    preview_id: str | None = None

    @model_validator(mode='after')
    def consistent(self):
        if self.kind == 'confirmation':
            if not self.preview_id or self.question or self.missing_fields: raise ValueError('Confirmation reference required')
        elif not self.question or self.preview_id: raise ValueError('Clarification question required')
        return self


class FinalAnswerDraft(RuntimeModel):
    sections: list[AnswerSection] = Field(min_length=1,max_length=8)
    user_requests: list[UserRequest] = Field(default_factory=list,max_length=4)


class FinalAnswer(FinalAnswerDraft):
    decision: Decision
    goal_statuses: list[GoalAssessment] = Field(max_length=5)
    preview_ids: list[str] = Field(default_factory=list,max_length=2)
    evidence: list[EvidenceRef] = Field(default_factory=list,max_length=64)
    composition_status: Literal['model_generated','deterministic_fallback']
    content: str


class Termination(RuntimeModel):
    decision: Decision
    reason_code: Reason
    resolved: bool
    partial: bool
    error: SafeError | None = None


class LoopUsage(RuntimeModel):
    llm_calls: int = Field(default=0,ge=0,le=40)
    action_calls: int = Field(default=0,ge=0,le=16)
    complete: Literal[False] = False


class PlannerLoopMetadata(RuntimeModel):
    schema_version: Literal[5] = 5
    answer_mode: Literal['auto'] = 'auto'
    strategy: Literal['planner_loop'] = 'planner_loop'
    routing: RoutingSummary
    goals: list[GoalSnapshot] = Field(min_length=2,max_length=5)
    rounds: list[RoundSnapshot] = Field(default_factory=list,max_length=3)
    tasks: list[TaskSnapshotV4] = Field(default_factory=list,max_length=8)
    evidence: list[EvidenceRef] = Field(default_factory=list,max_length=64)
    final_answer: FinalAnswer | None = None
    termination: Termination | None = None
    usage_breakdown: LoopUsage = Field(default_factory=LoopUsage)

    @model_validator(mode='after')
    def consistent(self):
        if self.routing.route_type != 'multi_agent': raise ValueError('Multi route required')
        if [(g.goal_id,g.intent) for g in self.goals] != [(f'g{i}',intent) for i,intent in enumerate(self.routing.intents,1)]:
            raise ValueError('Goal coverage mismatch')
        goal_ids = {g.goal_id for g in self.goals}
        if [t.assignment.ordinal for t in self.tasks] != list(range(1,len(self.tasks)+1)): raise ValueError('Task order')
        if [r.round_no for r in self.rounds] != list(range(1,len(self.rounds)+1)): raise ValueError('Round order')
        for r in self.rounds:
            batch = [t for t in self.tasks if t.assignment.round_no == r.round_no]
            if [t.assignment.task_id for t in batch] != r.task_ids or len({t.assignment.agent_id for t in batch}) != len(batch):
                raise ValueError('Batch mismatch')
        if any(t.assignment.round_no > len(self.rounds) or not set(t.assignment.goal_ids) <= goal_ids for t in self.tasks):
            raise ValueError('Task outside goals/rounds')
        evidence = {e.evidence_id:e for e in self.evidence}
        if len(evidence) != len(self.evidence): raise ValueError('Duplicate evidence')
        tasks = {t.assignment.task_id:t for t in self.tasks}
        for e in self.evidence:
            if e.task_id not in tasks: raise ValueError('Foreign evidence')
        for t in self.tasks:
            if t.report:
                if any(e not in evidence or evidence[e].task_id != t.assignment.task_id for e in t.report.evidence_refs):
                    raise ValueError('Report evidence ownership')
        for goal in self.goals:
            assessment=goal.assessment
            if any(tid not in tasks or goal.goal_id not in tasks[tid].assignment.goal_ids for tid in assessment.supporting_task_ids):
                raise ValueError('Goal task ownership')
            if any(ref not in evidence or evidence[ref].task_id not in assessment.supporting_task_ids for ref in assessment.evidence_refs):
                raise ValueError('Goal evidence ownership')
            if any(ref.task_id not in tasks or not tasks[ref.task_id].report or
                ref.item_index>=len(tasks[ref.task_id].report.unresolved_items) or
                tasks[ref.task_id].report.unresolved_items[ref.item_index].goal_id!=goal.goal_id for ref in assessment.unresolved_item_refs):
                raise ValueError('Goal unresolved ownership')
        if self.termination:
            if any(t.status in ('pending','running') for t in self.tasks): raise ValueError('Unsettled terminal tasks')
            resolved = all(g.assessment.status in ('satisfied','condition_not_met') for g in self.goals)
            if self.termination.resolved != resolved: raise ValueError('False resolution')
        if self.final_answer:
            if not self.termination or self.final_answer.decision != self.termination.decision: raise ValueError('Final decision mismatch')
            if self.final_answer.goal_statuses != [g.assessment for g in self.goals]: raise ValueError('Final goals mismatch')
        if len(self.model_dump_json().encode()) > 524288: raise ValueError('Metadata capacity exceeded')
        return self


class PlannerLoopRequest(RuntimeModel):
    message: str
    current_time: str
    summary: str
    history: list[dict[str,str]]
    state: PlannerLoopMetadata
    max_new_tasks: int = Field(ge=0,le=4)
    remaining_rounds: int = Field(ge=0,le=3)
    draft_refs: dict[str,dict[str,str | float | int]] = Field(default_factory=dict)
    memory_observations: list[MemoryObservation] = Field(default_factory=list,max_length=9)


class CompositionRequest(RuntimeModel):
    message: str
    state: PlannerLoopMetadata
    decision: Decision
    memory_observations: list[MemoryObservation] = Field(default_factory=list,max_length=9)


class ValidatedDecision(RuntimeModel):
    proposal: PlannerLoopDecision
    goals: list[GoalSnapshot]
    assignments: list[TaskAssignment] = Field(default_factory=list,max_length=4)


class PlannerLoopEvent(RuntimeModel):
    type: Literal['orchestration_start','round_start','round_plan','task_start','agent_step_start',
        'agent_step_result','tool_start','tool_result','task_retrieval_result','task_result','task_error',
        'planner_review','synthesis_start','synthesis_result','message_delta']
    payload: dict

    @model_validator(mode='after')
    def validate_payload(self):
        p=self.payload
        if self.type=='message_delta':
            if set(p)!={'content'} or not isinstance(p['content'],str) or not p['content']: raise ValueError('Invalid text event')
            return self
        state=PlannerLoopMetadata.model_validate(p.get('metadata'))
        common={'metadata'}
        fields={'orchestration_start':{'metadata_schema_version','strategy'},'round_start':{'round_no'},'round_plan':{'round_no'},
            'task_start':{'task_id','round_no','agent_id'},'task_result':{'task_id','round_no'},'task_error':{'task_id','round_no'},
            'agent_step_start':{'task_id','round_no','step'},'agent_step_result':{'task_id','round_no','step'},
            'task_retrieval_result':{'task_id','round_no','step_no','evidence'},
            'planner_review':{'round_no','decision','reason_code'},'synthesis_start':set(),
            'synthesis_result':{'composition_status'}}
        if self.type in ('tool_start','tool_result'):
            from app.schemas.tools import RuntimeToolActivity
            activity=RuntimeToolActivity.model_validate({k:v for k,v in p.items() if k not in ('metadata','round_no')})
            if (activity.status=='running')!=(self.type=='tool_start'): raise ValueError('Tool event state')
        elif set(p)!=common|fields[self.type]: raise ValueError('Unexpected event fields')
        if 'task_id' in p:
            task=next((t for t in state.tasks if t.assignment.task_id==p['task_id']),None)
            if not task or task.assignment.round_no!=p.get('round_no'): raise ValueError('Event task ownership')
            expected={'task_start':'running','task_result':'completed','task_error':'failed'}.get(self.type)
            if expected and task.status!=expected: raise ValueError('Event task state')
            if 'agent_id' in p and task.assignment.agent_id!=p['agent_id']: raise ValueError('Event agent identity')
            if 'step' in p:
                step=StepSnapshot.model_validate(p['step'])
                if step not in task.steps or (step.status=='running')!=(self.type=='agent_step_start'): raise ValueError('Event step state')
        if self.type=='orchestration_start' and (p['metadata_schema_version']!=5 or p['strategy']!='planner_loop'): raise ValueError('Event version')
        if self.type=='synthesis_result' and (not state.final_answer or p['composition_status']!=state.final_answer.composition_status): raise ValueError('Event composition')
        return self
