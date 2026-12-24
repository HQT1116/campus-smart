import type {KnowledgeSource,KnowledgeMetadata,ToolActivity} from './api.ts'
import {checkAcademic,type AgentIdV5 as AgentId,type RoutingV2 as RoutingSummary,type PaperSource} from './academic.ts'

export type GoalStatus='pending'|'satisfied'|'needs_clarification'|'awaiting_confirmation'|'unable_to_complete'|'condition_not_met'
type Decision='continue'|'finalize'|'needs_clarification'|'awaiting_confirmation'|'unable_to_complete'
type TaskStatus='pending'|'running'|'completed'|'failed'|'interrupted'
interface Assessment {goal_id:string;status:GoalStatus;supporting_task_ids:string[];evidence_refs:string[];unresolved_item_refs:{task_id:string;item_index:number}[]}
interface Goal {goal_id:string;intent:string;spec:{goal_id:string;intent:string;objective:string;completion_criteria:{kind:string;output_type:string|null}[]}|null;assessment:Assessment}
export interface PlannerTask {
  assignment:{task_id:string;ordinal:number;round_no:number;goal_ids:string[];agent_id:AgentId;purpose:string;objective:string}
  status:TaskStatus;steps:{step_no:number;action_kind:'tool'|'retrieve'|'finish';action_name:string;status:string;elapsed_ms:number;error_code:string|null}[]
  report:{schema_version:1;task_id:string;round_no:number;agent_id:AgentId;goal_ids:string[];execution_status:TaskStatus;outcome:string|null;answer:string;evidence_refs:string[];
    unresolved_items:{code:string;goal_id:string;missing_fields:string[];message:string;suggested_agent_id:AgentId|null}[];preview_ids:string[];error:{code:string;message:string}|null;elapsed_ms:number}|null
}
interface Evidence {evidence_id:string;task_id:string;step_no:number;kind:'tool'|'knowledge'|'paper';origin_id:string;observed_at:string;source_version:string;digest:string;source:KnowledgeSource|null;paper:PaperSource|null}
interface Section {goal_ids:string[];text:string;evidence_refs:string[];task_refs:string[]}
export interface PlannerMetadata {
  schema_version:5;answer_mode:'auto';strategy:'planner_loop';routing:RoutingSummary;goals:Goal[]
  rounds:{round_no:number;plan_status:'completed';task_ids:string[];review_status:string;validated_decision:Decision|null;safe_reason_code:string|null}[]
  tasks:PlannerTask[];evidence:Evidence[]
  final_answer:{decision:Decision;sections:Section[];user_requests:{kind:string;goal_ids:string[];missing_fields:string[];question:string|null;preview_id:string|null}[];goal_statuses:Assessment[];preview_ids:string[];evidence:Evidence[];composition_status:'model_generated'|'deterministic_fallback';content:string}|null
  termination:{decision:Decision;reason_code:string;resolved:boolean;partial:boolean;error:{code:string;message:string}|null}|null
  usage_breakdown:{llm_calls:number;action_calls:number;complete:false}
}
const fail=():never=>{throw new Error('多轮服务状态格式无效，请刷新查询已保存结果。')}
const record=(x:unknown):Record<string,unknown>=>{if(!x||typeof x!=='object'||Array.isArray(x))fail();return x as Record<string,unknown>}
function keys(x:unknown,expected:string[]){const r=record(x);if(Object.keys(r).length!==expected.length||expected.some(k=>!Object.hasOwn(r,k)))fail()}
const str=(v:unknown):v is string=>typeof v==='string'&&v.length>0
function list(v:unknown,max:number):asserts v is unknown[]{if(!Array.isArray(v)||v.length>max)fail()}
function refs(v:unknown,max:number,pattern?:RegExp):asserts v is string[]{list(v,max);if(new Set(v).size!==v.length||v.some(x=>!str(x)||(pattern&&!pattern.test(x))))fail()}
const integer=(v:unknown,min:number,max:number)=>Number.isInteger(v)&&Number(v)>=min&&Number(v)<=max
const statuses=['pending','satisfied','needs_clarification','awaiting_confirmation','unable_to_complete','condition_not_met']
const decisions=['continue','finalize','needs_clarification','awaiting_confirmation','unable_to_complete']
const taskId=/^t[1-8]$/,goalId=/^g[1-5]$/,evidenceId=/^e(?:[1-9]|[1-5][0-9]|6[0-4])$/
const same=(a:unknown,b:unknown)=>JSON.stringify(a)===JSON.stringify(b)
function safeError(value:unknown){if(value!==null){keys(value,['code','message']);const r=record(value);if(!str(r.code)||!str(r.message))fail()}}
function assessment(value:unknown){
  keys(value,['goal_id','status','supporting_task_ids','evidence_refs','unresolved_item_refs']);const a=record(value)
  if(!goalId.test(String(a.goal_id))||!statuses.includes(String(a.status)))fail()
  refs(a.supporting_task_ids,8,taskId);refs(a.evidence_refs,64,evidenceId);list(a.unresolved_item_refs,8)
  for(const item of a.unresolved_item_refs){keys(item,['task_id','item_index']);const r=record(item);if(!taskId.test(String(r.task_id))||!integer(r.item_index,0,3))fail()}
}
export function checkPlannerMetadata(value:unknown):asserts value is PlannerMetadata {
  keys(value,['schema_version','answer_mode','strategy','routing','goals','rounds','tasks','evidence','final_answer','termination','usage_breakdown'])
  const r=record(value)
  if(r.schema_version!==5||r.answer_mode!=='auto'||r.strategy!=='planner_loop'||new TextEncoder().encode(JSON.stringify(value)).length>524288)fail()
  const route=record(r.routing)
  if(route.route_type!=='multi_agent')fail()
  refs(route.intents,5);refs(route.target_agents,5)
  const targets=route.target_agents
  if(route.intents.length<2||route.intents.some((id,i)=>!['general','knowledge','venue','billing','academic'].includes(id)||targets[i]!==id+'_agent'))fail()
  list(r.goals,5);list(r.tasks,8);list(r.rounds,3);list(r.evidence,64)
  // This cast follows all structural checks; nested fields are checked below.
  const m=value as PlannerMetadata
  if(m.goals.length!==route.intents.length)fail()
  for(const [i,g] of m.goals.entries()){
    keys(g,['goal_id','intent','spec','assessment']);assessment(g.assessment)
    if(g.goal_id!=='g'+(i+1)||g.intent!==route.intents[i]||g.assessment.goal_id!==g.goal_id)fail()
    if(g.spec){keys(g.spec,['goal_id','intent','objective','completion_criteria']);if(g.spec.goal_id!==g.goal_id||g.spec.intent!==g.intent||!str(g.spec.objective))fail();list(g.spec.completion_criteria,4)}
  }
  for(const [i,t] of m.tasks.entries()){
    keys(t,['assignment','status','steps','report']);keys(t.assignment,['task_id','ordinal','round_no','goal_ids','agent_id','purpose','objective'])
    const a=t.assignment
    if(a.task_id!=='t'+(i+1)||a.ordinal!==i+1||!integer(a.round_no,1,m.rounds.length)||!m.routing.target_agents.includes(a.agent_id)||!str(a.objective)||!str(a.purpose))fail()
    const purposes:Record<string,string>={answer:'general_agent',retrieve_evidence:'knowledge_agent',research_papers:'academic_agent',query_venues:'venue_agent',query_availability:'venue_agent',query_reservations:'venue_agent',prepare_reservation:'venue_agent',query_bills:'billing_agent',prepare_bill:'billing_agent'}
    if(purposes[a.purpose]!==a.agent_id)fail()
    refs(a.goal_ids,5,goalId);if(!a.goal_ids.length||a.goal_ids.some(id=>!m.goals.some(g=>g.goal_id===id)))fail()
    if(!['pending','running','completed','failed','interrupted'].includes(t.status))fail()
    list(t.steps,5)
    for(const [j,s] of t.steps.entries()){
      keys(s,['step_no','action_kind','action_name','status','elapsed_ms','error_code'])
      if(s.step_no!==j+1||!['tool','retrieve','finish'].includes(s.action_kind)||!['running','succeeded','failed','blocked','interrupted'].includes(s.status)||!str(s.action_name)||!integer(s.elapsed_ms,0,3600000)||(s.error_code!==null&&!str(s.error_code)))fail()
    }
    if(['completed','failed','interrupted'].includes(t.status)!==(t.report!==null))fail()
    if(t.report){
      const p=t.report
      keys(p,['schema_version','task_id','round_no','agent_id','goal_ids','execution_status','outcome','answer','evidence_refs','unresolved_items','preview_ids','error','elapsed_ms'])
      if(p.schema_version!==1||p.task_id!==a.task_id||p.round_no!==a.round_no||p.agent_id!==a.agent_id||!same(p.goal_ids,a.goal_ids)||p.execution_status!==t.status||!integer(p.elapsed_ms,0,3600000)||typeof p.answer!=='string')fail()
      refs(p.evidence_refs,64,evidenceId);refs(p.preview_ids,2);list(p.unresolved_items,5);safeError(p.error)
      if(t.status==='completed'){if(!str(p.answer)||p.error||!['answered','insufficient_evidence','needs_clarification','pending_confirmation','unable_to_complete'].includes(p.outcome??''))fail()}
      else if(p.answer||p.outcome!==null||!p.error)fail()
      if(p.outcome==='pending_confirmation'&&!p.preview_ids.length)fail()
      if(p.preview_ids.length&&!['venue_agent','billing_agent'].includes(a.agent_id))fail()
      for(const item of p.unresolved_items){keys(item,['code','goal_id','missing_fields','message','suggested_agent_id']);refs(item.missing_fields,8);if(!a.goal_ids.includes(item.goal_id)||!str(item.message))fail()}
    }
  }
  for(const [i,b] of m.rounds.entries()){
    keys(b,['round_no','plan_status','task_ids','review_status','validated_decision','safe_reason_code']);refs(b.task_ids,4,taskId)
    const tasks=m.tasks.filter(t=>t.assignment.round_no===i+1)
    if(b.round_no!==i+1||b.plan_status!=='completed'||!b.task_ids.length||!['pending','completed','failed','interrupted'].includes(b.review_status)||!same(tasks.map(t=>t.assignment.task_id),b.task_ids)||new Set(tasks.map(t=>t.assignment.agent_id)).size!==tasks.length)fail()
  }
  if(new Set(m.evidence.map(e=>e.evidence_id)).size!==m.evidence.length)fail()
  for(const e of m.evidence){
    keys(e,['evidence_id','task_id','step_no','kind','origin_id','observed_at','source_version','digest','source','paper'])
    if(!evidenceId.test(e.evidence_id)||!m.tasks.some(t=>t.assignment.task_id===e.task_id)||!integer(e.step_no,1,5)||!['tool','knowledge','paper'].includes(e.kind)||!str(e.origin_id)||!str(e.observed_at)||!str(e.source_version)||!/^[a-f0-9]{64}$/.test(e.digest))fail()
    if(e.kind==='paper'){
      if(!e.paper||e.source!==null||e.paper.source_id!==e.evidence_id.toUpperCase())fail()
      checkAcademic({schema_version:1,basis:'abstract',sources:[e.paper],cited_source_ids:[]})
    }else if(e.kind==='knowledge'){const s=record(e.source);if(e.paper!==null||!str(s.source_id)||!str(s.chunk_id)||!str(s.title)||typeof s.excerpt!=='string'||!Array.isArray(s.heading_path))fail()}else if(e.source!==null||e.paper!==null)fail()
  }
  for(const t of m.tasks)for(const id of t.report?.evidence_refs??[])if(!m.evidence.some(e=>e.evidence_id===id&&e.task_id===t.assignment.task_id))fail()
  for(const g of m.goals){
    if(g.assessment.supporting_task_ids.some(id=>!m.tasks.some(t=>t.assignment.task_id===id&&t.assignment.goal_ids.includes(g.goal_id))))fail()
    if(g.assessment.evidence_refs.some(id=>!m.evidence.some(e=>e.evidence_id===id&&g.assessment.supporting_task_ids.includes(e.task_id))))fail()
  }
  keys(m.usage_breakdown,['llm_calls','action_calls','complete'])
  if(!integer(m.usage_breakdown.llm_calls,0,40)||!integer(m.usage_breakdown.action_calls,0,16)||m.usage_breakdown.complete!==false)fail()
  if(m.termination){
    keys(m.termination,['decision','reason_code','resolved','partial','error']);safeError(m.termination.error)
    if(!decisions.includes(m.termination.decision)||m.termination.decision==='continue'||typeof m.termination.partial!=='boolean'||!str(m.termination.reason_code)||m.tasks.some(t=>['pending','running'].includes(t.status))||m.termination.resolved!==m.goals.every(g=>['satisfied','condition_not_met'].includes(g.assessment.status)))fail()
  }
  if(m.final_answer){
    const f=m.final_answer
    keys(f,['decision','sections','user_requests','goal_statuses','preview_ids','evidence','composition_status','content'])
    if(!m.termination||f.decision!==m.termination.decision||!same(f.goal_statuses,m.goals.map(g=>g.assessment))||!same(f.evidence,m.evidence)||!str(f.content)||!['model_generated','deterministic_fallback'].includes(f.composition_status))fail()
    refs(f.preview_ids,2);list(f.sections,8);list(f.user_requests,4)
    if(!same(f.preview_ids,[...new Set(m.tasks.flatMap(t=>t.report?.preview_ids??[]))]))fail()
    for(const s of f.sections){
      keys(s,['goal_ids','text','evidence_refs','task_refs']);refs(s.goal_ids,5,goalId);refs(s.evidence_refs,64,evidenceId);refs(s.task_refs,8,taskId)
      if(!str(s.text)||s.goal_ids.some(id=>!m.goals.some(g=>g.goal_id===id))||s.task_refs.some(id=>!m.tasks.some(t=>t.assignment.task_id===id))||s.evidence_refs.some(id=>!m.evidence.some(e=>e.evidence_id===id&&s.task_refs.includes(e.task_id))))fail()
      if([...s.text.matchAll(/[[]E([1-9][0-9]?)]/g)].some(v=>!s.evidence_refs.includes('e'+v[1])))fail()
    }
    if(new Set(f.sections.flatMap(s=>s.goal_ids)).size!==m.goals.length)fail()
  }
}

export function plannerKnowledge(m:PlannerMetadata,task:PlannerTask):KnowledgeMetadata|null {
  const sources=m.evidence.filter(e=>e.task_id===task.assignment.task_id&&e.kind==='knowledge'&&e.source).map(e=>({...e.source!,source_id:'E'+e.evidence_id.slice(1)}))
  if(!sources.length)return null
  const cited=[...(task.report?.answer??'').matchAll(/[[]E([1-9][0-9]?)]/g)].map(v=>'E'+v[1])
  return {schema_version:1,answer_mode:'knowledge',answer_status:task.report?.outcome==='answered'?'answered':'insufficient_evidence',knowledge_base_revision:0,sources,cited_source_ids:[...new Set(cited)]}
}
export const goalText:Record<GoalStatus,string>={pending:'待处理',satisfied:'已完成',needs_clarification:'需要补充信息',awaiting_confirmation:'预览待确认',unable_to_complete:'无法继续处理',condition_not_met:'前置条件不成立'}

export class PlannerStreamState {
  metadata:PlannerMetadata|undefined
  tools=new Map<string,ToolActivity>()
  synthesis=false
  constructor(publicRouting:unknown){this.routing=publicRouting}
  private routing:unknown
  consume(event:Record<string,unknown>){
    const type=String(event.type)
    if(type==='error')return
    if(!['orchestration_start','round_start','round_plan','planner_review','task_start','task_result','task_error','agent_step_start','agent_step_result','task_retrieval_result','tool_start','tool_result','synthesis_start','synthesis_result','message_delta','done'].includes(type))fail()
    if(type==='message_delta'){if(!this.synthesis||!this.metadata?.final_answer||event.content!==this.metadata.final_answer.content)fail();return}
    checkPlannerMetadata(event.metadata)
    const next=event.metadata,old=this.metadata
    if(!same(next.routing,this.routing))fail()
    if(!old){if(type!=='orchestration_start'||event.metadata_schema_version!==5||next.tasks.length)fail()}
    else{
      if(type==='orchestration_start'||next.tasks.length<old.tasks.length||next.rounds.length<old.rounds.length)fail()
      for(const [i,t] of old.tasks.entries()){
        const n=next.tasks[i]!
        if(!same(t.assignment,n.assignment)||(['completed','failed','interrupted'].includes(t.status)&&!same(t,n))||(t.status==='running'&&n.status==='pending')||n.steps.length<t.steps.length)fail()
        for(const [j,s] of t.steps.entries())if(s.status!=='running'&&!same(s,n.steps[j]))fail()
      }
      if(old.termination&&!same(old,next))fail()
      if(old.evidence.some(e=>!next.evidence.some(n=>same(e,n))))fail()
      for(const [i,g] of old.goals.entries()){
        const n=next.goals[i]!
        if(g.spec&&!same(g.spec,n.spec)||g.assessment.status==='satisfied'&&n.assessment.status!=='satisfied')fail()
      }
    }
    if(['task_start','task_result','task_error','agent_step_start','agent_step_result','task_retrieval_result','tool_start','tool_result'].includes(type)){
      const task=next.tasks.find(t=>t.assignment.task_id===event.task_id)
      if(!task) return fail()
      if(task.assignment.round_no!==event.round_no)fail()
      if(type==='task_start'&&task.status!=='running')fail()
      if(type==='task_result'&&task.status!=='completed')fail()
      if(type==='task_error'&&task.status!=='failed')fail()
      if(type==='agent_step_start'||type==='agent_step_result'){
        const step=record(event.step),saved=task.steps.find(s=>s.step_no===step.step_no)
        if(!saved||!same(saved,event.step)||(saved.status==='running')!==(type==='agent_step_start'))fail()
      }
      if(type==='tool_start'||type==='tool_result'){
        const step=task.steps.find(s=>s.step_no===event.step_no),id=String(event.tool_call_id),before=this.tools.get(id)
        if(task.status!=='running'||!step||step.action_kind!=='tool'||step.action_name!==event.tool_name)fail()
        if(type==='tool_start'?Boolean(before)||event.status!=='running':!before||before.status!=='running'||before.task_id!==event.task_id||before.tool_name!==event.tool_name||event.status==='running')fail()
        this.tools.set(id,event as unknown as ToolActivity)
      }
    }
    if(type==='synthesis_start'&&next.tasks.some(t=>['pending','running'].includes(t.status)))fail()
    if(type==='synthesis_result'){if(!next.final_answer||!next.termination)fail();this.synthesis=true}
    if(type==='done'&&(!this.synthesis||!next.final_answer||!next.termination||event.metadata_schema_version!==5))fail()
    this.metadata=next
  }
}
