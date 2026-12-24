"""Trusted projections, fixed bindings and deterministic goal checks."""
from decimal import Decimal
from datetime import datetime
from zoneinfo import ZoneInfo
import hashlib
import json
import re

from app.core.errors import AppError
from app.schemas.agent_runtime import OutputAdapter, EvidenceRef


def fail(code='TASK_BINDING_INVALID'):
    raise AppError(code, '任务数据或证据未通过校验，本事项未执行。', 503)


def canonical(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)


def normalize_amount_cents(value):
    if not isinstance(value, Decimal) or not value.is_finite() or value <= 0 or value > 100000 or value != value.quantize(Decimal('.01')):
        raise ValueError('Amount requires an exact finite Decimal')
    return int(value * 100)


def now_iso():
    return datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()


class EvidenceRegistry:
    def __init__(self, existing=(), *, version=4):
        self.entries = {e.evidence_id:e for e in existing}
        self.version=version

    def register(self, task_id, step_no, kind, origin_id, data, *, source=None, paper=None, version='1'):
        if kind=='knowledge': data={k:v for k,v in data.items() if k!='source_id'}
        digest = hashlib.sha256(canonical(data).encode()).hexdigest()
        for entry in self.entries.values():
            if (entry.task_id,entry.kind,entry.origin_id,entry.digest) == (task_id,kind,origin_id,digest): return entry
        if len(self.entries) >= 64: fail('ORCHESTRATION_BUDGET_EXHAUSTED')
        cls=EvidenceRef
        extra={}
        if self.version==5:
            from app.schemas.agent_runtime_v5 import EvidenceRef as cls
            if paper: paper=paper.model_copy(update={'source_id':f'E{len(self.entries)+1}'})
            extra['paper']=paper
        entry = cls(evidence_id=f'e{len(self.entries)+1}',task_id=task_id,step_no=step_no,
            kind=kind,origin_id=origin_id,observed_at=now_iso(),source_version=str(version),digest=digest,source=source,**extra)
        if sum(len(e.model_dump_json().encode()) for e in [*self.entries.values(),entry]) > 98304:
            fail('TASK_EVIDENCE_INVALID')
        self.entries[entry.evidence_id] = entry
        return entry

    def resolve(self, identity, task_id=None):
        result = self.entries.get(identity)
        if result is None or (task_id is not None and result.task_id != task_id): fail('TASK_EVIDENCE_INVALID')
        return result


class OutputFactory:
    @staticmethod
    def from_tool(name, result, inputs, evidence_id):
        refs = [evidence_id]
        if name == 'list_venues':
            items=result['items'][:20]
            data=dict(items=items,complete=len(result['items'])<=20,
                selected_venue_id=inputs.get('venue_id') if any(i['venue_id']==inputs.get('venue_id') for i in items) else None)
            values=[('venue_list',data)]
        elif name == 'check_availability':
            slots=result['slots']
            if inputs.get('start_time'): slots=[s for s in slots if s['start_time']==inputs['start_time'] and s['end_time']==inputs.get('end_time')]
            values=[('venue_availability',dict(venue_id=result['venue_id'],date=result['date'],**slot,
                observed_at=now_iso(),simulated=True)) for slot in slots[:2]]
        elif name == 'list_bills':
            items=result['items'][:20]
            values=[('bill_summary',dict(items=items,returned_count=len(items),
                total_amount_cents=sum(i['amount_cents'] for i in items),complete=result['complete'] and len(result['items'])<=20,simulated=True))]
        elif name == 'list_reservations':
            values=[('reservation_list',dict(items=result['items'][:20],complete=result['complete'] and len(result['items'])<=20,simulated=True))]
        elif result.get('status') == 'pending_confirmation':
            values=[('business_preview',{k:result[k] for k in ('preview_id','kind','status','expires_at')})]
        else: fail('AGENT_RESULT_INVALID')
        return [OutputAdapter.validate_python(dict(output_id=f'o{i}',type=kind,evidence_refs=refs,data=data))
                for i,(kind,data) in enumerate(values,1)]


class BindingRegistry:
    def source_output(self, ref, reports, round_no):
        report = next((r for r in reports if r.task_id==ref.source_task_id),None)
        if report is None or report.round_no >= round_no or report.execution_status != 'completed': fail()
        output = next((o for o in report.outputs if o.output_id == ref.output_id),None)
        if output is None: fail()
        return output

    def resolve(self, proposal, reports, message, drafts, round_no):
        result = {}
        for binding in proposal.input_bindings:
            if binding.kind == 'literal':
                src=binding.source_ref
                if src.kind == 'draft_snapshot':
                    if src.draft_ref not in drafts or drafts[src.draft_ref].get(src.field) != binding.value or src.field != binding.target_field: fail()
                else:
                    if src.excerpt not in message: fail()
                    if binding.target_field == 'amount':
                        try: value=Decimal(str(binding.value))
                        except Exception: fail()
                        matches=re.findall(r'(?<![\w.])\d+(?:\.\d{1,2})?(?![\w.])',src.excerpt)
                        if not any(Decimal(x)==value for x in matches): fail()
                    elif not isinstance(binding.value,str) or binding.value not in src.excerpt: fail()
                result[binding.target_field] = binding.value
            else:
                output = self.source_output(binding,reports,round_no)
                allowed = ((output.type=='venue_availability' and binding.source_field==binding.target_field and
                    binding.source_field in ('venue_id','date','start_time','end_time')) or
                    (output.type=='venue_list' and binding.source_field=='selected_venue_id' and binding.target_field=='venue_id'))
                if not allowed: fail()
                value=getattr(output.data,binding.source_field,None)
                if value is None: fail()
                result[binding.target_field]=value
        return result

    def condition(self, condition, reports, round_no):
        if condition is None: return True
        output=self.source_output(condition,reports,round_no)
        if condition.kind=='availability_is_true':
            if output.type!='venue_availability': fail()
            return output.data.available
        if output.type not in ('venue_list','bill_summary','reservation_list') or not output.data.complete: fail()
        return bool(output.data.items) if condition.kind=='query_has_items' else not output.data.items

    def validate_arguments(self, assignment, name, arguments):
        expected=assignment.resolved_inputs
        fields = {'check_availability':('venue_id','date'),
            'preview_reservation':('venue_id','date','start_time','end_time'),
            'preview_bill':('bill_type','amount','due_date')}.get(name,())
        for field in fields:
            if field not in expected or arguments.get(field) != expected[field]: fail()
        if name.startswith('preview_') and arguments.get('reset',False): fail()
        if set(arguments) - set(fields): fail()


class TaskLedger:
    def __init__(self): self.completed={}; self.progress=set()

    @staticmethod
    def key(task):
        return hashlib.sha256(canonical(dict(agent=task.agent_id,purpose=task.purpose,
            goals=sorted(task.goal_ids),inputs=task.resolved_inputs,search_query=task.search_query)).encode()).hexdigest()

    def record(self, assignment, report):
        if report.execution_status=='completed': self.completed[self.key(assignment)] = report

    def observe_progress(self,reports,evidence):
        signatures=set()
        for report in reports:
            if report.execution_status!='completed': continue
            digests=sorted({evidence.resolve(ref).digest for ref in report.evidence_refs})
            signatures.add(canonical(dict(agent=report.agent_id,goals=sorted(report.goal_ids),
                outcome=report.outcome,evidence=digests,previews=report.preview_ids,
                unresolved=[x.model_dump() for x in report.unresolved_items])))
        fresh=bool(signatures-self.progress)
        self.progress.update(signatures)
        return fresh


class GoalValidator:
    def validate(self, assessment, goal, reports, evidence):
        known={r.task_id:r for r in reports}
        supporting=[]
        for tid in assessment.supporting_task_ids:
            report=known.get(tid)
            if report is None or goal.goal_id not in report.goal_ids: fail('PLANNER_DECISION_INVALID')
            supporting.append(report)
        for ref in assessment.evidence_refs:
            entry=evidence.resolve(ref)
            if entry.task_id not in assessment.supporting_task_ids: fail('PLANNER_DECISION_INVALID')
        for ref in assessment.unresolved_item_refs:
            report=known.get(ref.task_id)
            if report is None or ref.item_index>=len(report.unresolved_items) or report.unresolved_items[ref.item_index].goal_id!=goal.goal_id:
                fail('PLANNER_DECISION_INVALID')
        if assessment.status == 'satisfied':
            valid=[r for r in supporting if r.execution_status=='completed' and r.outcome=='answered']
            if not valid: fail('PLANNER_DECISION_INVALID')
            for criterion in goal.spec.completion_criteria:
                if criterion.kind=='preview_ready': fail('PLANNER_DECISION_INVALID')
                if criterion.kind=='evidence_available' and (not assessment.evidence_refs or
                    not any(evidence.resolve(ref).kind==('paper' if goal.intent=='academic' else 'knowledge') for ref in assessment.evidence_refs)):
                    fail('PLANNER_DECISION_INVALID')
                if criterion.kind=='query_result_available' and not any(o.type==criterion.output_type for r in valid for o in r.outputs):
                    fail('PLANNER_DECISION_INVALID')
        elif assessment.status=='awaiting_confirmation':
            if not any(c.kind=='preview_ready' for c in goal.spec.completion_criteria) or not any(r.preview_ids for r in supporting): fail('PLANNER_DECISION_INVALID')
        elif assessment.status=='needs_clarification':
            if supporting and not any(r.outcome=='needs_clarification' for r in supporting): fail('PLANNER_DECISION_INVALID')
        elif assessment.status=='condition_not_met':
            # Set only by the coordinator after evaluating an actual condition.
            if goal.assessment.status != 'condition_not_met': fail('PLANNER_DECISION_INVALID')
        return assessment
