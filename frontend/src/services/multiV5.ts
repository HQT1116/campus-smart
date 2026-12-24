import type {KnowledgeMetadata,ToolActivity} from './api.ts'
import {checkAcademic,type AgentIdV5 as AgentId,type RoutingV2 as RoutingSummary,type AcademicMetadata} from './academic.ts'

export interface TaskSnapshot {
  task_id:string; ordinal:number; intent:'general'|'knowledge'|'venue'|'billing'|'academic'; agent_id:AgentId
  status:'queued'|'running'|'completed'|'failed'|'interrupted'
  answer_status:'answered'|'insufficient_evidence'|'needs_clarification'|'pending_confirmation'|null
  content:string; knowledge:KnowledgeMetadata|null; academic:AcademicMetadata|null; preview_ids:string[]
  error:{code:string;message:string}|null; elapsed_ms:number|null; usage:TokenUsage|null
}
interface TokenUsage {prompt_tokens:number;completion_tokens:number;total_tokens:number}
export interface OrchestrationSummary {
  schema_version:1;strategy:'independent_parallel';planning_status:'pending'|'running'|'completed'|'failed'|'interrupted'
  plan_decision:'execute'|'needs_split'|'needs_clarification'|null;plan_reason_code:string|null;memory_context_version:number|null
  tasks:TaskSnapshot[];aggregate_status:'pending'|'running'|'success'|'partial_success'|'failed'|'interrupted'|'skipped'
  error:{code:string;message:string}|null
}
export interface MultiAgentMessageMetadata {
  schema_version:3;answer_mode:'auto';answer_status:'pending'|'answered'|'partial_answer'|'insufficient_evidence'|'needs_clarification'|'needs_split'|'pending_confirmation'|'failed'|'interrupted'
  routing:RoutingSummary;orchestration:OrchestrationSummary;preview_ids:string[]
  usage_breakdown:{preparation:TokenUsage|null;planner:TokenUsage|null;tasks:{task_id:string;usage:TokenUsage|null}[];complete:false}
}
const fail=()=>{throw new Error('多事项服务状态格式无效，请刷新查询已保存结果。')}
const integer=(x:unknown)=>Number.isInteger(x)&&Number(x)>=0
const bytes=(x:unknown)=>new TextEncoder().encode(typeof x==='string'?x:JSON.stringify(x)).length
function keys(x:any,fields:string[]){if(!x||typeof x!=='object'||Array.isArray(x)||Object.keys(x).length!==fields.length||fields.some(k=>!Object.hasOwn(x,k)))fail()}
function refs(x:any,max:number){if(!Array.isArray(x)||x.length>max||new Set(x).size!==x.length||x.some(p=>typeof p!=='string'||!p||p.length>64))fail()}
function error(x:any){if(x!==null){keys(x,['code','message']);if(typeof x.code!=='string'||!x.code||x.code.length>64||typeof x.message!=='string'||!x.message||x.message.length>200)fail()}}
function usage(x:any){if(x!==null){keys(x,['prompt_tokens','completion_tokens','total_tokens']);if(Object.values(x).some(v=>!integer(v)))fail()}}
export function checkTask(value:unknown):asserts value is TaskSnapshot {
  const t=value as TaskSnapshot
  keys(t,['task_id','ordinal','intent','agent_id','status','answer_status','content','knowledge','academic','preview_ids','error','elapsed_ms','usage'])
  if(!Number.isInteger(t.ordinal)||t.ordinal<1||t.ordinal>4||t.task_id!=='t'+t.ordinal||!['general','knowledge','venue','billing','academic'].includes(t.intent)
    ||t.agent_id!==t.intent+'_agent'||!['queued','running','completed','failed','interrupted'].includes(t.status)||typeof t.content!=='string'
    ||bytes(t.content)>16384||bytes(t)>28672)fail()
  refs(t.preview_ids,4);error(t.error);usage(t.usage)
  if(t.preview_ids.length&&!['venue','billing'].includes(t.intent))fail()
  if(t.knowledge){
    const k=t.knowledge
    if(t.intent!=='knowledge'||k.schema_version!==1||k.answer_mode!=='knowledge'||!['pending','answered','insufficient_evidence'].includes(k.answer_status)
      ||!integer(k.knowledge_base_revision)||!Array.isArray(k.sources)||k.sources.length>10||!Array.isArray(k.cited_source_ids)
      ||new Set(k.sources.map(s=>s.source_id)).size!==k.sources.length||new Set(k.cited_source_ids).size!==k.cited_source_ids.length
      ||k.cited_source_ids.some(id=>!k.sources.some(s=>s.source_id===id)))fail()
    for(const s of k.sources){if(!s||typeof s.source_id!=='string'||typeof s.chunk_id!=='string'||typeof s.title!=='string'||typeof s.excerpt!=='string'||!Array.isArray(s.heading_path))fail()}
  }
  if(t.academic){if(t.intent!=='academic')fail();checkAcademic(t.academic)}
  if(t.status==='completed'&&t.intent==='academic'&&(!t.academic||t.answer_status==='answered'&&!t.academic.cited_source_ids.length))fail()
  const terminal=['completed','failed','interrupted'].includes(t.status)
  if(terminal?!integer(t.elapsed_ms):t.elapsed_ms!==null)fail()
  if(t.status==='completed'){
    if(!t.content.trim()||t.error||!['answered','insufficient_evidence','needs_clarification','pending_confirmation'].includes(t.answer_status??''))fail()
    if((t.answer_status==='pending_confirmation')!==Boolean(t.preview_ids.length))fail()
    if(t.intent==='general'&&t.answer_status!=='answered')fail()
    if(t.intent==='knowledge'&&(!t.knowledge||t.answer_status==='pending_confirmation'||(t.answer_status==='answered'&&!t.knowledge.cited_source_ids.length)))fail()
    if(['venue','billing'].includes(t.intent)&&t.answer_status==='insufficient_evidence')fail()
  }else if(t.content||t.answer_status!==null||Boolean(t.error)!==['failed','interrupted'].includes(t.status)||t.knowledge?.cited_source_ids.length)fail()
}
const reasons:Record<string,string[]>={execute:['independent_tasks'],needs_clarification:['ambiguous_scope'],needs_split:['dependency_required','conditional_request','same_domain_conflict','unsupported_scope']}
export function checkOrchestration(value:unknown):asserts value is OrchestrationSummary {
  const o=value as OrchestrationSummary
  keys(o,['schema_version','strategy','planning_status','plan_decision','plan_reason_code','memory_context_version','tasks','aggregate_status','error'])
  if(o.schema_version!==1||o.strategy!=='independent_parallel'||!['pending','running','completed','failed','interrupted'].includes(o.planning_status)
    ||!['pending','running','success','partial_success','failed','interrupted','skipped'].includes(o.aggregate_status)
    ||(o.memory_context_version!==null&&!integer(o.memory_context_version))||!Array.isArray(o.tasks)||o.tasks.length>4
    ||((o.plan_decision===null)!==(o.plan_reason_code===null))||(o.plan_decision!==null&&!reasons[o.plan_decision]?.includes(o.plan_reason_code??''))
    ||(o.planning_status==='completed'&&!o.plan_decision))fail()
  error(o.error);o.tasks.forEach(checkTask)
  if(o.tasks.some((t,i)=>t.ordinal!==i+1)||new Set(o.tasks.map(t=>t.agent_id)).size!==o.tasks.length
    ||(o.plan_decision==='execute'?o.tasks.length<2:o.tasks.length>0))fail()
  if(o.aggregate_status==='success'&&(!o.tasks.length||o.tasks.some(t=>t.status!=='completed')))fail()
  if(o.aggregate_status==='partial_success'&&(!o.tasks.some(t=>t.status==='completed')||!o.tasks.some(t=>t.status==='failed')||o.tasks.some(t=>!['completed','failed'].includes(t.status))))fail()
  if(o.aggregate_status==='skipped'&&(o.tasks.length||!['needs_split','needs_clarification'].includes(o.plan_decision??'')))fail()
}
export function checkMultiMetadata(value:unknown):asserts value is MultiAgentMessageMetadata {
  const m=value as MultiAgentMessageMetadata
  keys(m,['schema_version','answer_mode','answer_status','routing','orchestration','preview_ids','usage_breakdown'])
  if(m.schema_version!==3||m.answer_mode!=='auto'||m.routing?.route_type!=='multi_agent'||bytes(m)>131072)fail()
  checkOrchestration(m.orchestration);refs(m.preview_ids,16)
  const o=m.orchestration,targets=o.tasks.map(t=>t.agent_id),previews=[...new Set(o.tasks.flatMap(t=>t.preview_ids))]
  if((targets.length&&(targets.length!==m.routing.target_agents.length||targets.some(id=>!m.routing.target_agents.includes(id))))||JSON.stringify(previews)!==JSON.stringify(m.preview_ids))fail()
  const expected:Record<string,string>={pending:'pending',running:'pending',partial_success:'partial_answer',failed:'failed',interrupted:'interrupted',skipped:o.plan_decision??''}
  if(expected[o.aggregate_status]&&m.answer_status!==expected[o.aggregate_status])fail()
  if(o.aggregate_status==='success'){
    const answer=['pending_confirmation','needs_clarification','insufficient_evidence'].find(s=>o.tasks.some(t=>t.answer_status===s))??'answered'
    if(m.answer_status!==answer)fail()
  }
  const u=m.usage_breakdown;keys(u,['preparation','planner','tasks','complete']);usage(u.preparation);usage(u.planner)
  if(u.complete!==false||!Array.isArray(u.tasks)||u.tasks.length!==o.tasks.length)fail()
  u.tasks.forEach((t,i)=>{keys(t,['task_id','usage']);if(t.task_id!==o.tasks[i].task_id)fail();usage(t.usage)})
}
export function initialMulti(routing:RoutingSummary):MultiAgentMessageMetadata {
  return {schema_version:3,answer_mode:'auto',answer_status:'pending',routing,
    orchestration:{schema_version:1,strategy:'independent_parallel',planning_status:'running',plan_decision:null,plan_reason_code:null,memory_context_version:null,tasks:[],aggregate_status:'pending',error:null},
    preview_ids:[],usage_breakdown:{preparation:null,planner:null,tasks:[],complete:false}}
}
export function queuedTask(t:Pick<TaskSnapshot,'task_id'|'ordinal'|'intent'|'agent_id'>):TaskSnapshot {
  return {...t,status:'queued',answer_status:null,content:'',knowledge:null,academic:null,preview_ids:[],error:null,elapsed_ms:null,usage:null}
}
export function taskPresentation(task:TaskSnapshot,calls:ToolActivity[]) {
  return {title:({general:'通用问答',knowledge:'校园资料',venue:'场馆服务',billing:'账单服务',academic:'学术论文'})[task.intent],
    state:({queued:'等待处理',running:'处理中',completed:'处理完成',failed:'处理失败',interrupted:'已停止'})[task.status],
    error:task.error?.message,hasPreview:task.preview_ids.length>0,calls:calls.filter(c=>c.task_id===task.task_id)}
}

/** Per-stream protocol guard. State cannot jump from queued to a fabricated success. */
export class MultiStreamState {
  metadata:MultiAgentMessageMetadata
  planned=false
  tools=new Map<string,ToolActivity>()
  constructor(routing:RoutingSummary){this.metadata=initialMulti(routing)}
  consume(event:any){
    const m=this.metadata,o=m.orchestration
    if(event.type==='plan_result'){
      if(this.planned||!reasons[event.decision]?.includes(event.reason_code)||!Array.isArray(event.tasks))fail()
      this.planned=true;o.planning_status='completed';o.plan_decision=event.decision;o.plan_reason_code=event.reason_code
      o.tasks=event.tasks.map((t:any)=>{keys(t,['task_id','ordinal','intent','agent_id']);return queuedTask(t)})
      o.aggregate_status=event.decision==='execute'?'running':'skipped'
      m.answer_status=event.decision==='execute'?'pending':event.decision
      m.usage_breakdown.tasks=o.tasks.map(t=>({task_id:t.task_id,usage:null}))
    }else if(event.type==='done'){
      if(!this.planned||event.metadata_schema_version!==3)fail()
      checkOrchestration(event.orchestration)
      if(JSON.stringify(event.orchestration.tasks)!==JSON.stringify(o.tasks)||!['success','partial_success','skipped'].includes(event.orchestration.aggregate_status))fail()
      m.orchestration=event.orchestration;m.answer_status=event.answer_status;m.preview_ids=event.preview_ids
    }else if(event.type==='message_delta'){
      if(!this.planned||typeof event.content!=='string'||typeof event.message_id!=='string'||o.tasks.some(t=>!['completed','failed'].includes(t.status)))fail()
    }else if(event.type==='error'){
      return
    }else{
      if(!this.planned||o.plan_decision!=='execute')fail()
      const id=event.task_id??event.task?.task_id,t=o.tasks.find(t=>t.task_id===id)
      if(!t)fail()
      if(event.agent_id!==undefined&&event.agent_id!==t!.agent_id)fail()
      if(event.type==='task_start'){
        if(t!.status!=='queued')fail();t!.status='running'
      }else if(event.type==='task_result'||event.type==='task_error'){
        checkTask(event.task)
        if(event.task.ordinal!==t!.ordinal||event.task.intent!==t!.intent||event.task.agent_id!==t!.agent_id
          ||event.task.status!==(event.type==='task_result'?'completed':'failed')
          ||(t!.status!=='running'&&!(t!.status==='queued'&&event.task.error?.code==='TASK_NOT_STARTED'))
          ||(event.type==='task_result'&&[...this.tools.values()].some(c=>c.task_id===id&&c.status==='running')))fail()
        if(event.task.knowledge&&event.task.status==='completed'){
          if(!t!.knowledge||JSON.stringify(event.task.knowledge.sources)!==JSON.stringify(t!.knowledge.sources))fail()
        }
        if(event.task.academic&&event.task.status==='completed'){
          if(!t!.academic||JSON.stringify(event.task.academic.sources)!==JSON.stringify(t!.academic.sources))fail()
        }
        o.tasks[t!.ordinal-1]=event.task
        m.preview_ids=[...new Set(o.tasks.flatMap(t=>t.preview_ids))]
      }else if(event.type==='task_retrieval_result'){
        if(t!.status!=='running'||t!.agent_id!=='knowledge_agent'||t!.knowledge)fail()
        const r=event.retrieval
        if(!r||!['matched','no_evidence'].includes(r.status)||(r.status==='matched')!==(r.sources?.length>0)||typeof r.needs_clarification!=='boolean')fail()
        t!.knowledge={schema_version:1,answer_mode:'knowledge',answer_status:'pending',knowledge_base_revision:r.knowledge_base_revision,sources:r.sources,cited_source_ids:[],degraded_steps:r.degraded_steps}
      }else if(event.type==='academic_result'){
        if(t!.status!=='running'||t!.intent!=='academic'||t!.academic)fail()
        checkAcademic(event.academic);t!.academic=event.academic
      }else if(event.type==='tool_start'||event.type==='tool_result'){
        if(t!.status!=='running'||!['venue','billing','academic'].includes(t!.intent))fail()
        const old=this.tools.get(event.tool_call_id)
        if(event.type==='tool_start'?Boolean(old)||event.status!=='running':!old||old.status!=='running'||old.task_id!==id||old.tool_name!==event.tool_name||event.status==='running')fail()
        const allowed=t!.intent==='academic'?['search_papers','get_paper']:t!.intent==='venue'?['list_venues','check_availability','list_reservations','preview_reservation']:['list_bills','preview_bill']
        if(event.status==='succeeded'&&!allowed.includes(event.tool_name))fail()
        this.tools.set(event.tool_call_id,event)
      }else fail()
    }
    checkMultiMetadata(m)
  }
}
