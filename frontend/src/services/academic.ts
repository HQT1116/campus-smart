import type {ExecutionSummary,KnowledgeMetadata,RoutingSummary,StreamEvent} from './api.ts'
import {checkMultiMetadata,MultiStreamState,type MultiAgentMessageMetadata} from './multiV5.ts'
import {checkPlannerMetadata,PlannerStreamState,type PlannerMetadata} from './plannerLoopV5.ts'

export type AgentIdV5='general_agent'|'knowledge_agent'|'venue_agent'|'billing_agent'|'academic_agent'
export interface RoutingV2 extends Omit<RoutingSummary,'schema_version'|'intents'|'target_agents'> {schema_version:2;intents:readonly string[];target_agents:readonly AgentIdV5[]}
export interface ExecutionV5 extends Omit<ExecutionSummary,'agent_id'|'effective_mode'> {agent_id:AgentIdV5|null;effective_mode:'chat'|'knowledge'|'tools'|'academic'|null}
export interface PaperSource {source_id:string;provider:'arxiv';paper_id:string;version:number;title:string;authors:string[];abs_url:string;doi:string|null;published_at:string;updated_at:string;excerpt:string;abstract_complete:boolean;observed_at:string}
export interface AcademicMetadata {schema_version:1;basis:'abstract';sources:PaperSource[];cited_source_ids:string[]}
export interface SingleState {agent_id:AgentIdV5|null;answer_status:string;knowledge:KnowledgeMetadata|null;academic:AcademicMetadata|null;preview_ids:string[];execution:ExecutionV5}
export type MetadataV5={schema_version:5;answer_mode:'auto';routing:RoutingV2}&(
  {execution_kind:'single';state:SingleState}|{execution_kind:'independent_parallel';state:MultiAgentMessageMetadata}|{execution_kind:'planner_loop';state:PlannerMetadata})
const fail=():never=>{throw new Error('学术服务状态格式无效，请刷新查询已保存结果。')}
const record=(x:unknown):Record<string,any>=>{if(!x||typeof x!=='object'||Array.isArray(x))fail();return x as Record<string,any>}
function keys(x:unknown,fields:string[]){const r=record(x);if(Object.keys(r).length!==fields.length||fields.some(k=>!Object.hasOwn(r,k)))fail()}
const same=(a:unknown,b:unknown)=>JSON.stringify(a)===JSON.stringify(b)
const modes={general_agent:'chat',knowledge_agent:'knowledge',venue_agent:'tools',billing_agent:'tools',academic_agent:'academic'}
export function checkRoutingV2(value:unknown):asserts value is RoutingV2 {
  keys(value,['schema_version','route_type','intents','target_agents','reason_code','source','elapsed_ms','context_version'])
  const r=record(value)
  if(r.schema_version!==2||!['single_agent','multi_agent','clarification'].includes(r.route_type)||!['prefilter','llm','fusion','fallback'].includes(r.source)
    ||!Number.isInteger(r.elapsed_ms)||r.elapsed_ms<0||!Number.isInteger(r.context_version)||r.context_version<0
    ||!Array.isArray(r.intents)||r.intents.length>5||new Set(r.intents).size!==r.intents.length||!Array.isArray(r.target_agents)||r.target_agents.length!==r.intents.length
    ||r.intents.some((id:string,i:number)=>!['general','knowledge','venue','billing','academic'].includes(id)||r.target_agents[i]!==id+'_agent'))fail()
  if(r.route_type==='single_agent'?(r.intents.length!==1||!['single_intent','simple_expression'].includes(r.reason_code)):
    r.route_type==='multi_agent'?(r.intents.length<2||r.reason_code!=='multiple_intents'):(r.intents.length||!['ambiguous_intent','low_confidence'].includes(r.reason_code)))fail()
  if(r.source==='prefilter'?(r.reason_code!=='simple_expression'||r.intents.join()!=='general'):r.reason_code==='simple_expression')fail()
}
export function checkExecutionV5(value:unknown):asserts value is ExecutionV5 {
  keys(value,['agent_id','effective_mode','status','elapsed_ms','error_code']);const e=record(value)
  if(!['pending','running','completed','failed','interrupted','skipped'].includes(e.status)
    ||(e.agent_id!==null&&!Object.hasOwn(modes,e.agent_id))||e.effective_mode!==(e.agent_id===null?null:modes[e.agent_id as AgentIdV5])
    ||(['running','completed'].includes(e.status)&&e.agent_id===null)||(e.status==='skipped'&&e.agent_id!==null)
    ||(e.elapsed_ms!==null&&(!Number.isInteger(e.elapsed_ms)||e.elapsed_ms<0))||(!['pending','running'].includes(e.status)&&e.elapsed_ms===null)
    ||(e.error_code!==null&&(typeof e.error_code!=='string'||!['failed','interrupted'].includes(e.status))))fail()
}
export function checkAcademic(value:unknown):asserts value is AcademicMetadata {
  keys(value,['schema_version','basis','sources','cited_source_ids']);const m=record(value)
  if(m.schema_version!==1||m.basis!=='abstract'||!Array.isArray(m.sources)||m.sources.length>10||!Array.isArray(m.cited_source_ids)
    ||new Set(m.cited_source_ids).size!==m.cited_source_ids.length)fail()
  for(const s of m.sources){
    keys(s,['source_id','provider','paper_id','version','title','authors','abs_url','doi','published_at','updated_at','excerpt','abstract_complete','observed_at'])
    if(!/^(P(?:[1-9]|10)|E(?:[1-9]|[1-5][0-9]|6[0-4]))$/.test(s.source_id)||s.provider!=='arxiv'
      ||!/^(?:[0-9]{4}\.[0-9]{4,5}|[a-z][a-z0-9-]*(?:\.[A-Z]{2})?\/[0-9]{7})$/.test(s.paper_id)||!Number.isInteger(s.version)||s.version<1
      ||s.abs_url!==('https://arxiv.org/abs/'+s.paper_id+'v'+s.version)||typeof s.title!=='string'||!s.title||s.title.length>500
      ||!Array.isArray(s.authors)||s.authors.length>20||s.authors.some((a:unknown)=>typeof a!=='string'||!a||a.length>100)
      ||typeof s.excerpt!=='string'||s.excerpt.length>240||typeof s.abstract_complete!=='boolean'||(s.doi!==null&&typeof s.doi!=='string')
      ||[s.published_at,s.updated_at,s.observed_at].some(v=>typeof v!=='string'||!Number.isFinite(Date.parse(v))))fail()
  }
  if(new Set(m.sources.map((s:PaperSource)=>s.source_id)).size!==m.sources.length||m.cited_source_ids.some((id:string)=>!m.sources.some((s:PaperSource)=>s.source_id===id)))fail()
}
export function initialV5(routing:RoutingV2):MetadataV5 {
  return {schema_version:5,answer_mode:'auto',execution_kind:'single',routing,state:{agent_id:null,answer_status:'pending',knowledge:null,academic:null,preview_ids:[],execution:{agent_id:null,effective_mode:null,status:'pending',elapsed_ms:null,error_code:null}}}
}
export function checkV5(value:unknown):asserts value is MetadataV5 {
  keys(value,['schema_version','answer_mode','execution_kind','routing','state']);const m=record(value)
  if(m.schema_version!==5||m.answer_mode!=='auto'||new TextEncoder().encode(JSON.stringify(m)).length>524288)fail()
  checkRoutingV2(m.routing)
  if(m.execution_kind==='planner_loop'){checkPlannerMetadata(m.state);if(!same(m.routing,m.state.routing))fail();return}
  if(m.execution_kind==='independent_parallel'){checkMultiMetadata(m.state);if(!same(m.routing,m.state.routing))fail();return}
  if(m.execution_kind!=='single')fail()
  const s=m.state;keys(s,['agent_id','answer_status','knowledge','academic','preview_ids','execution']);checkExecutionV5(s.execution)
  if(s.agent_id!==s.execution.agent_id||!['pending','answered','insufficient_evidence','needs_clarification','needs_split','pending_confirmation','failed','interrupted'].includes(s.answer_status)
    ||(s.agent_id!==null&&(m.routing.route_type!=='single_agent'||m.routing.target_agents[0]!==s.agent_id))
    ||!Array.isArray(s.preview_ids)||s.preview_ids.length>4||new Set(s.preview_ids).size!==s.preview_ids.length
    ||s.preview_ids.some((id:unknown)=>typeof id!=='string'||!id)||s.preview_ids.length&&!['venue_agent','billing_agent'].includes(s.agent_id)
    ||s.knowledge&&s.agent_id!=='knowledge_agent'||s.academic&&s.agent_id!=='academic_agent')fail()
  if(s.academic)checkAcademic(s.academic)
  if(s.execution.status==='completed'&&s.agent_id==='academic_agent'&&(!s.academic||s.answer_status==='answered'&&!s.academic.cited_source_ids.length))fail()
}
export class V5StreamState {
  metadata:MetadataV5
  parallel:MultiStreamState|undefined
  planner:PlannerStreamState|undefined
  tools=new Map<string,Record<string,unknown>>()
  constructor(routing:RoutingV2){this.metadata=initialV5(routing)}
  consume(event:Record<string,any>){
    const type=event.type,m=this.metadata
    if(type==='error')return
    if(['orchestration_start','planning_start'].includes(type)&&(this.parallel||this.planner||m.execution_kind!=='single'||m.state.agent_id))fail()
    if(type==='orchestration_start')this.planner=new PlannerStreamState(m.routing)
    if(type==='planning_start')this.parallel=new MultiStreamState(m.routing)
    if(this.planner){
      if(type!=='message_delta'){checkV5(event.metadata);if(event.metadata.execution_kind!=='planner_loop')fail()}
      this.planner.consume({...event,metadata:event.metadata?.state})
      if(event.metadata)this.metadata=event.metadata
      return
    }
    if(this.parallel){
      if(type!=='planning_start'){
        if(type==='done'){
          checkV5(event.metadata);if(event.metadata.execution_kind!=='independent_parallel')return fail()
          const state=event.metadata.state
          this.parallel.consume({...event,metadata_schema_version:3,orchestration:state.orchestration,answer_status:state.answer_status,preview_ids:state.preview_ids})
        }else this.parallel.consume(event)
      }
      this.metadata={schema_version:5,answer_mode:'auto',execution_kind:'independent_parallel',routing:m.routing,state:this.parallel.metadata}
      return
    }
    if(m.execution_kind!=='single')return fail()
    const state=m.state
    if(type==='agent_start'){checkExecutionV5(event.execution);if(state.agent_id||event.execution.status!=='running'||event.execution.agent_id!==m.routing.target_agents[0])fail();state.execution=event.execution;state.agent_id=event.execution.agent_id}
    else if(type==='academic_result'){if(state.agent_id!=='academic_agent'||state.academic)fail();checkAcademic(event.academic);state.academic=event.academic}
    else if(type==='retrieval_result'){if(state.agent_id!=='knowledge_agent'||state.knowledge)fail();state.knowledge={schema_version:1,answer_mode:'knowledge',answer_status:'pending',knowledge_base_revision:event.knowledge_base_revision,sources:event.sources,cited_source_ids:[],degraded_steps:event.degraded_steps}}
    else if(type==='tool_start'||type==='tool_result'){
      const old=this.tools.get(event.tool_call_id)
      if(!state.agent_id||event.task_id!=null||(type==='tool_start'?(!!old||event.status!=='running'):(!old||old.status!=='running'||event.status==='running'||old.tool_name!==event.tool_name)))fail()
      const allowed=state.agent_id==='academic_agent'?['search_papers','get_paper']:state.agent_id==='venue_agent'?['list_venues','check_availability','list_reservations','preview_reservation']:state.agent_id==='billing_agent'?['list_bills','preview_bill']:[]
      if(event.status==='succeeded'&&!allowed.includes(event.tool_name))fail()
      this.tools.set(event.tool_call_id,event)
    }else if(type==='message_delta'){if(m.routing.route_type==='single_agent'&&(!state.agent_id||state.agent_id==='academic_agent'&&!state.academic))fail()}
    else if(type==='done'){
      checkV5(event.metadata)
      if(event.metadata.execution_kind!=='single'||!same(event.metadata.routing,m.routing)||[...this.tools.values()].some(t=>t.status==='running'))return fail()
      const next=event.metadata.state
      if(state.academic&&!same(state.academic.sources,next.academic?.sources))fail()
      if(!['completed','skipped'].includes(next.execution.status))fail()
      this.metadata=event.metadata
    }else fail()
  }
}
