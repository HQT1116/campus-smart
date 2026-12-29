import axios from 'axios'
import {checkPlannerMetadata,PlannerStreamState} from './plannerLoop.ts'
import type {PlannerMetadata} from './plannerLoop.ts'
import { consumeEvents, type RawEvent } from './sse.ts'
import {checkMultiMetadata,MultiStreamState} from './multi.ts'
import type {MultiAgentMessageMetadata,OrchestrationSummary,TaskSnapshot} from './multi.ts'
import {memoryActivity,type MemoryActivity} from './memory.ts'
import {checkV5,checkRoutingV2,V5StreamState,type MetadataV5,type RoutingV2,type AcademicMetadata} from './academic.ts'

export const baseURL = import.meta.env?.VITE_API_BASE_URL ?? '/api/v1'
export const api = axios.create({ baseURL, timeout: 15_000, headers: { 'Content-Type': 'application/json', 'X-Demo-User-Id': 'demo-user' } })

export type MessageStatus = 'pending' | 'streaming' | 'completed' | 'failed' | 'interrupted' | 'unknown'
export type AnswerMode = 'chat' | 'knowledge' | 'tools' | 'auto'
export type AgentId = 'general_agent'|'knowledge_agent'|'venue_agent'|'billing_agent'
export interface RoutingSummary { schema_version:1; route_type:'single_agent'|'multi_agent'|'clarification'; intents:('general'|'knowledge'|'venue'|'billing')[]; target_agents:AgentId[]; reason_code:'simple_expression'|'single_intent'|'multiple_intents'|'ambiguous_intent'|'low_confidence'; source:'prefilter'|'llm'|'fusion'|'fallback'; elapsed_ms:number; context_version:number }
export interface ExecutionSummary { agent_id:AgentId|null; effective_mode:'chat'|'knowledge'|'tools'|null; status:'pending'|'running'|'completed'|'failed'|'interrupted'|'skipped'; elapsed_ms:number|null; error_code:string|null }
export interface AutoMessageMetadata { schema_version:2; answer_mode:'auto'; answer_status:'pending'|'answered'|'insufficient_evidence'|'needs_clarification'|'needs_split'|'pending_confirmation'; routing:RoutingSummary|null; execution:ExecutionSummary; knowledge:KnowledgeMetadata|null; preview_ids:string[] }
export type ChatMetadata = KnowledgeMetadata | AutoMessageMetadata | MultiAgentMessageMetadata | PlannerMetadata | MetadataV5
export function autoMetadata():AutoMessageMetadata { return {schema_version:2,answer_mode:'auto',answer_status:'pending',routing:null,execution:{agent_id:null,effective_mode:null,status:'pending',elapsed_ms:null,error_code:null},knowledge:null,preview_ids:[]} }
export function knowledgeMetadata(metadata?:ChatMetadata|null):KnowledgeMetadata|null { return metadata?.answer_mode==='auto'?(metadata.schema_version!==2?null:metadata.knowledge):metadata??null }
export interface ToolActivity { step_no?:number; task_id?:string|null; tool_call_id:string; tool_name:'list_venues'|'check_availability'|'list_bills'|'list_reservations'|'preview_reservation'|'preview_bill'|'search_papers'|'get_paper'|'unregistered'; status:'running'|'succeeded'|'failed'|'blocked'|'interrupted'; elapsed_ms:number; error_code:string|null; message:string }
export type DegradedStep = 'rewrite_unavailable'|'bm25_unavailable'|'dense_unavailable'|'rerank_unavailable'
export interface KnowledgeSource { source_id:string; document_id:string; version_id:string; version:number; chunk_id:string; title:string; heading_path:string[]; line_start:number|null; line_end:number|null; page_start:number|null; page_end:number|null; content_hash:string; excerpt:string; source_url:string|null }
export interface KnowledgeMetadata { schema_version:number; answer_mode:'knowledge'; answer_status:'pending'|'answered'|'insufficient_evidence'; knowledge_base_revision:number; sources:KnowledgeSource[]; cited_source_ids:string[]; degraded_steps?:DegradedStep[] }
export interface KnowledgeChunk { content:string; title:string; heading_path:string[]; version:number; version_status:'ready'|'retired'; line_start?:number; line_end?:number; page_start?:number; page_end?:number }
export interface KnowledgeDocumentStatus { document_id:string; version_id:string|null; version:number|null; source_key:string; title:string; source_url:string|null; status:string; chunk_count:number; error_code:string|null; enabled:boolean; active:boolean }
export interface KnowledgeDocumentList { knowledge_base_revision:number; items:KnowledgeDocumentStatus[] }
export interface KnowledgeImportStatus extends KnowledgeDocumentStatus { import_id:string; idempotency_key:string }
export interface ChatMessage { id: string; run_id?: string; role: 'user' | 'assistant'; content: string; status: MessageStatus; seq?: number; metadata?:ChatMetadata|null; tool_calls?:ToolActivity[];memory_activity?:MemoryActivity[]; error_message?:string; error_code?:string }
export interface Conversation { conversation_id: string; title: string; updated_at?: string; active_run_id?: string | null }
export interface History { items: ChatMessage[]; has_more: boolean; next_before_seq: number | null }
export interface RunSnapshot { run_id: string; conversation_id: string; status: MessageStatus | 'running'; user_message: ChatMessage; assistant_message: ChatMessage; error_code?: string; error_message?: string }
export interface StreamEvent extends RawEvent { type: 'academic_result' | 'memory_status' | 'accepted' | 'routing_result' | 'agent_start' | 'retrieval_result' | 'message_delta' | 'tool_start' | 'tool_result' | 'error' | 'done' | 'orchestration_start' | 'round_start' | 'round_plan' | 'planner_review' | 'agent_step_start' | 'agent_step_result' | 'synthesis_start' | 'synthesis_result' | 'planning_start' | 'plan_result' | 'task_start' | 'task_retrieval_result' | 'task_result' | 'task_error'; request_id: string; run_id: string; conversation_id: string; event_seq: number; user_message_id?: string; assistant_message_id?: string; message_id?: string; content?: string; message?: string; code?: string; status?:string; knowledge_base_revision?:number; sources?:KnowledgeSource[]; answer_status?:AutoMessageMetadata['answer_status']|MultiAgentMessageMetadata['answer_status']; cited_source_ids?:string[]; degraded_steps?:DegradedStep[]; needs_clarification?:boolean; routing?:RoutingSummary|RoutingV2;academic?:AcademicMetadata; execution?:ExecutionSummary; preview_ids?:string[]; metadata_schema_version?:3|4|5; metadata?:PlannerMetadata|MetadataV5; round_no?:number; step_no?:number; orchestration?:OrchestrationSummary; task?:TaskSnapshot; task_id?:string; agent_id?:AgentId; strategy?:string; decision?:OrchestrationSummary["plan_decision"]; reason_code?:string; tasks?:Pick<TaskSnapshot,"task_id"|"ordinal"|"intent"|"agent_id">[]; retrieval?:Record<string,unknown>;memory_activity?:MemoryActivity }

const agentModes:Record<AgentId,string>={general_agent:'chat',knowledge_agent:'knowledge',venue_agent:'tools',billing_agent:'tools'}
export function checkRouting(value:unknown):asserts value is RoutingSummary {
  const r=value as RoutingSummary
  if(!r || r.schema_version!==1 || !['single_agent','multi_agent','clarification'].includes(r.route_type)
    || !['prefilter','llm','fusion','fallback'].includes(r.source) || !Number.isInteger(r.elapsed_ms) || r.elapsed_ms<0 || !Number.isInteger(r.context_version) || r.context_version<0
    || !Array.isArray(r.intents) || !Array.isArray(r.target_agents) || r.intents.length>4 || new Set(r.intents).size!==r.intents.length
    || r.target_agents.length!==r.intents.length || r.intents.some((intent,i)=>!['general','knowledge','venue','billing'].includes(intent)||r.target_agents[i]!==intent+'_agent')
    || (r.route_type==='single_agent' && (r.intents.length!==1||!['single_intent','simple_expression'].includes(r.reason_code)))
    || (r.route_type==='multi_agent' && (r.intents.length<2||r.reason_code!=='multiple_intents'))
    || (r.route_type==='clarification' && (r.intents.length!==0||!['ambiguous_intent','low_confidence'].includes(r.reason_code)))
    || (r.source==='prefilter' && (r.reason_code!=='simple_expression'||r.intents.join()!=='general'))
    || (r.source!=='prefilter' && r.reason_code==='simple_expression')) throw new Error('意图识别状态格式无效。')
}
export function checkExecution(value:unknown):asserts value is ExecutionSummary {
  const e=value as ExecutionSummary
  if(!e || !['pending','running','completed','failed','interrupted','skipped'].includes(e.status)
    || (e.agent_id!==null && !Object.hasOwn(agentModes,e.agent_id))
    || e.effective_mode!==(e.agent_id===null?null:agentModes[e.agent_id])
    || (['running','completed'].includes(e.status)&&e.agent_id===null) || (e.status==='skipped'&&e.agent_id!==null)
    || (e.elapsed_ms!==null&&(!Number.isInteger(e.elapsed_ms)||e.elapsed_ms<0))
    || (!['pending','running'].includes(e.status)&&e.elapsed_ms===null)
    || (e.error_code!==null&&typeof e.error_code!=='string')
    || (e.error_code!==null&&!['failed','interrupted'].includes(e.status))) throw new Error('服务执行状态格式无效。')
}

function checkResult(agent:AgentId|null, status:unknown, previews:unknown, citations:unknown=[]) {
  if(!Array.isArray(previews)||previews.length>4||new Set(previews).size!==previews.length||previews.some(id=>typeof id!=='string'||!id)
    || !Array.isArray(citations)||citations.length>10||new Set(citations).size!==citations.length||citations.some(id=>typeof id!=='string')
    || (agent!=='knowledge_agent'&&citations.length>0)
    || (!['venue_agent','billing_agent'].includes(agent??'')&&previews.length>0)
    || (agent==='general_agent'&&status!=='answered')
    || (agent==='knowledge_agent'&&!['answered','insufficient_evidence','needs_clarification'].includes(String(status)))
    || (['venue_agent','billing_agent'].includes(agent??'')&&!['answered','needs_clarification','pending_confirmation'].includes(String(status)))
    || ((status==='pending_confirmation')!==(previews.length>0)))throw new Error('自动服务结果与能力不一致。')
}

function checkMetadata(message:ChatMessage) {
  message.memory_activity?.forEach(memoryActivity)
  const m=message?.metadata
  if(m?.schema_version===5&&m.answer_mode==='auto'){
    checkV5(m)
    if(message.status==='completed'&&(m.execution_kind==='single'?!['completed','skipped'].includes(m.state.execution.status):m.execution_kind==='planner_loop'?!m.state.termination:!['success','partial_success','skipped'].includes(m.state.orchestration.aggregate_status)))throw new Error('运行终态不一致。')
    const allowed:Record<string,string[]>={academic_agent:['search_papers','get_paper'],venue_agent:['list_venues','check_availability','list_reservations','preview_reservation'],billing_agent:['list_bills','preview_bill']}
    for(const call of message.tool_calls??[]){
      toolActivity({...call})
      let agent:string|null=null
      if(m.execution_kind==='single'){
        if(call.task_id!=null||call.step_no!=null)throw new Error('工具步骤归属无效。')
        agent=m.state.agent_id
      }else if(m.execution_kind==='planner_loop'){
        const task=m.state.tasks.find(t=>t.assignment.task_id===call.task_id),step=task?.steps.find(s=>s.step_no===call.step_no)
        if(!task||!step||step.action_kind!=='tool'||step.action_name!==call.tool_name)throw new Error('工具步骤归属无效。')
        agent=task.assignment.agent_id
      }else{
        const task=m.state.orchestration.tasks.find(t=>t.task_id===call.task_id)
        if(!task||call.step_no!=null)throw new Error('工具步骤归属无效。')
        agent=task.agent_id
      }
      if(call.status==='succeeded'&&!allowed[agent??'']?.includes(call.tool_name))throw new Error('工具结果与能力不一致。')
    }
    return
  }
  if(m?.answer_mode==='auto'&&m.schema_version===4){
    checkRouting(m.routing);checkPlannerMetadata(m)
    if(message.status==='completed'&&(!m.final_answer||!m.termination))throw new Error('多轮服务缺少最终结果。')
    for(const call of message.tool_calls??[]){
      const task=m.tasks.find(t=>t.assignment.task_id===call.task_id),step=task?.steps.find(s=>s.step_no===call.step_no)
      if(!task||!step||step.action_kind!=='tool'||step.action_name!==call.tool_name)throw new Error('工具步骤归属无效。')
    }
    return
  }
  if(m?.answer_mode==='auto'&&m.schema_version===3){
    checkRouting(m.routing);checkMultiMetadata(m)
    const state=m.orchestration.aggregate_status
    if((message.status==='completed'&&!['success','partial_success','skipped'].includes(state))
      ||(message.status==='failed'&&state!=='failed')||(message.status==='interrupted'&&state!=='interrupted'))throw new Error('多事项记录终态不一致。')
    for(const call of message.tool_calls??[]){
      const task=m.orchestration.tasks.find(t=>t.task_id===call.task_id)
      if(!task||!['venue_agent','billing_agent'].includes(task.agent_id))throw new Error('工具记录任务归属无效。')
    }
    return
  }
  if(m?.answer_mode!=='auto')return
  if(m.schema_version!==2||!Array.isArray(m.preview_ids)||!['pending','answered','insufficient_evidence','needs_clarification','needs_split','pending_confirmation'].includes(m.answer_status))throw new Error('自动服务记录格式无效。')
  checkExecution(m.execution)
  if(m.routing)checkRouting(m.routing)
  const e=m.execution,r=m.routing
  if((e.agent_id&&(!r||r.route_type!=='single_agent'||r.target_agents[0]!==e.agent_id))
    || (e.status==='skipped'&&(!r||r.route_type==='single_agent'))
    || (m.knowledge&&e.agent_id!=='knowledge_agent')
    || (m.preview_ids.length&&!['venue_agent','billing_agent'].includes(e.agent_id??''))
    || (message.status==='completed'&&!['completed','skipped'].includes(e.status)))throw new Error('自动服务记录状态不一致。')
  if(e.status==='completed'){
    checkResult(e.agent_id,m.answer_status,m.preview_ids,m.knowledge?.cited_source_ids)
    if(e.agent_id==='knowledge_agent'&&!m.knowledge)throw new Error('自动资料服务缺少来源记录。')
  }
  if(e.status==='skipped'&&m.answer_status!==(r?.route_type==='multi_agent'?'needs_split':'needs_clarification'))throw new Error('自动服务跳过状态无效。')
  if(m.knowledge&&(!Array.isArray(m.knowledge.sources)||!Array.isArray(m.knowledge.cited_source_ids)
    || m.knowledge.cited_source_ids.some(id=>!m.knowledge!.sources.some(s=>s.source_id===id))))throw new Error('自动资料服务来源无效。')
}

export class ApiError extends Error {
  code: string
  details?: { run_id?: string; status?: string }
  constructor(message: string, code: string, details?: { run_id?: string; status?: string }) {
    super(message); this.code = code; this.details = details
  }
}

export function toolActivity(event:Record<string,unknown>): ToolActivity {
  if(event.task_id!==undefined&&event.task_id!==null&&!(event.step_no!==undefined?/^t[1-8]$/:/^t[1-4]$/).test(String(event.task_id)))throw new Error('工具任务归属无效。')
  if (typeof event.tool_call_id!=='string' || !event.tool_call_id || event.tool_call_id.length>128
    || !['list_venues','check_availability','list_bills','list_reservations','preview_reservation','preview_bill','search_papers','get_paper','unregistered'].includes(String(event.tool_name))
    || !['running','succeeded','failed','blocked','interrupted'].includes(String(event.status))
    || !Number.isInteger(event.elapsed_ms) || Number(event.elapsed_ms)<0
    || (event.error_code!==null && typeof event.error_code!=='string') || typeof event.message!=='string') throw new Error('工具状态格式无效。')
  if(event.step_no!==undefined&&(!Number.isInteger(event.step_no)||Number(event.step_no)<1||Number(event.step_no)>5||!event.task_id))throw new Error('工具步骤编号无效。')
  return {...(event.step_no!==undefined?{step_no:Number(event.step_no)}:{}),...(event.task_id!==undefined?{task_id:event.task_id as string|null}:{}),tool_call_id:event.tool_call_id,tool_name:event.tool_name as ToolActivity['tool_name'],status:event.status as ToolActivity['status'],elapsed_ms:Number(event.elapsed_ms),error_code:event.error_code as string|null,message:event.message}
}

async function checked(response: Response) {
  const invalid = () => new ApiError(
    response.ok ? '服务响应格式无效，请稍后重试。' : '服务暂时不可用，请确认后端已启动后重试。',
    response.ok ? 'INVALID_RESPONSE' : 'HTTP_ERROR',
  )
  let body
  try { body = await response.json() }
  catch (cause) {
    if (cause instanceof Error && cause.name === 'AbortError') throw cause
    throw invalid()
  }
  if (!body || typeof body !== 'object' || Array.isArray(body)) throw invalid()
  if (body.error != null) {
    if (typeof body.error !== 'object' || typeof body.error.message !== 'string' || typeof body.error.code !== 'string') throw invalid()
    throw new ApiError(body.error.message, body.error.code, body.error.details)
  }
  if (!response.ok || !Object.hasOwn(body, 'data')) throw invalid()
  return body.data
}
export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(baseURL + path, { ...init, headers: { 'Content-Type': 'application/json', 'X-Demo-User-Id': 'demo-user', ...init?.headers } })
  return checked(response) as Promise<T>
}
export const createConversation = () => request<Conversation>('/conversations', { method: 'POST', body: '{}' })
export const listConversations = (page = 1) => request<{ items: Conversation[]; total: number }>('/conversations?page=' + page + '&page_size=20')
export async function getHistory(id: string, before?: number) {
  const history=await request<History>('/conversations/' + id + '/messages?limit=40' + (before ? '&before_seq=' + before : ''))
  history.items.forEach(checkMetadata);return history
}
export async function getRun(id: string) {
  const snapshot=await request<RunSnapshot>('/chat/runs/' + id)
  checkMetadata(snapshot.assistant_message);return snapshot
}
export const getKnowledgeChunk = (id:string) => request<KnowledgeChunk>('/knowledge/chunks/' + encodeURIComponent(id))
export const listKnowledgeDocuments = () => request<KnowledgeDocumentList>('/knowledge/documents')
export async function uploadKnowledgeDocument(file: File, metadata: { source_key:string; title:string; source_url?:string }, idempotencyKey: string = crypto.randomUUID()) {
  const form = new FormData()
  form.append('file', file)
  form.append('source_key', metadata.source_key)
  form.append('title', metadata.title)
  if (metadata.source_url?.trim()) form.append('source_url', metadata.source_url.trim())
  const response = await fetch(baseURL + '/knowledge/documents/upload', {
    method: 'POST',
    headers: { 'X-Demo-User-Id': 'demo-user', 'Idempotency-Key': idempotencyKey },
    body: form,
  })
  return checked(response) as Promise<KnowledgeDocumentStatus>
}
export const getKnowledgeImport = (idempotencyKey:string) => request<KnowledgeImportStatus>('/knowledge/imports/' + encodeURIComponent(idempotencyKey))

export async function streamChat(conversationId: string, clientRequestId: string, message: string, onEvent: (event: StreamEvent) => void, signal: AbortSignal, answerMode:AnswerMode='chat') {
  const response = await fetch(baseURL + '/chat/stream', {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Demo-User-Id': 'demo-user', Accept: 'text/event-stream' },
    body: JSON.stringify({ conversation_id: conversationId, client_request_id: clientRequestId, message, answer_mode:answerMode }), signal,
  })
  if (!response.ok) await checked(response)
  if (!response.body) throw new Error('聊天服务没有返回数据。')
  let terminal = false
  let accepted=false, routing:RoutingSummary|RoutingV2|undefined, execution:ExecutionSummary|undefined, retrieved=false
  let sourceIds:string[]=[]
  let multi:MultiStreamState|undefined
  let planner:PlannerStreamState|undefined
  let v5:V5StreamState|undefined
  await consumeEvents(response.body, raw => {
    const event = raw as StreamEvent
    const plannerTypes=['orchestration_start','round_start','round_plan','planner_review','agent_step_start','agent_step_result','synthesis_start','synthesis_result']
    const multiTypes=['planning_start','plan_result','task_start','task_retrieval_result','task_result','task_error']
    if (!['academic_result','memory_status', 'accepted', 'routing_result', 'agent_start', 'retrieval_result', 'message_delta', 'tool_start', 'tool_result', 'error', 'done',...multiTypes,...plannerTypes].includes(event.type)
      || typeof event.run_id !== 'string' || typeof event.conversation_id !== 'string'
      || !Number.isInteger(event.event_seq)) throw new Error('聊天事件格式无效。')
    if (terminal) throw new Error('聊天终止后收到额外事件。')
    if(event.type==='memory_status'){if(!accepted)throw new Error('Invalid memory activity');memoryActivity(event.memory_activity);onEvent(event);return}
    if(event.type==='routing_result'&&event.routing?.schema_version===2){
      if(answerMode!=='auto'||!accepted||routing)throw new Error('路由状态无效。')
      checkRoutingV2(event.routing);routing=event.routing;v5=new V5StreamState(event.routing);onEvent(event);return
    }
    if(v5){
      if(event.type==='tool_start'||event.type==='tool_result')toolActivity(event)
      v5.consume(event);terminal=event.type==='done'||event.type==='error';onEvent(event);return
    }
    if(event.type==='orchestration_start'){
      if(answerMode!=='auto'||!accepted||routing?.route_type!=='multi_agent'||multi||planner||event.strategy!=='planner_loop')throw new Error('多轮服务开始无效。')
      planner=new PlannerStreamState(routing)
    }
    if(planner){
      if(event.type==='tool_start'||event.type==='tool_result')toolActivity(event)
      planner.consume(event);terminal=event.type==='done'||event.type==='error';onEvent(event);return
    }
    if(plannerTypes.includes(event.type))throw new Error('多轮事件缺少开始状态。')
    if(event.type==='planning_start'){
      if(answerMode!=='auto'||!accepted||routing?.route_type!=='multi_agent'||multi||event.strategy!=='independent_parallel')throw new Error('规划开始状态无效。')
      multi=new MultiStreamState(routing as RoutingSummary);onEvent(event);return
    }
    if(multi){
      if(event.type==='tool_start'||event.type==='tool_result')toolActivity(event)
      multi.consume(event)
      terminal=event.type==='done'||event.type==='error';onEvent(event);return
    }
    if(multiTypes.includes(event.type))throw new Error('多事项事件缺少规划开始。')
    if(event.type==='accepted'){if(accepted)throw new Error('重复的聊天开始事件。');accepted=true}
    if(answerMode==='auto'){
      if(!accepted)throw new Error('自动服务缺少开始事件。')
      if(event.type==='routing_result'){
        checkRouting(event.routing)
        if(routing)throw new Error('重复的意图识别事件。')
        routing=event.routing
      }
      if(event.type==='agent_start'){
        checkExecution(event.execution)
        if(!routing||routing.route_type!=='single_agent'||execution||event.execution.status!=='running'||routing.target_agents[0]!==event.execution.agent_id)throw new Error('服务开始状态与意图不一致。')
        execution=event.execution
      }
      if(event.type==='message_delta'&&(!routing||(routing.route_type==='single_agent'&&!execution)))throw new Error('文本没有对应的自动服务。')
      if(event.type==='retrieval_result'){
        if(execution?.agent_id!=='knowledge_agent'||retrieved)throw new Error('检索结果没有对应的资料服务。')
        retrieved=true
      }
      if((event.type==='tool_start'||event.type==='tool_result')&&!['venue_agent','billing_agent'].includes(execution?.agent_id??''))throw new Error('工具事件没有对应的业务服务。')
      if(event.type==='done'){
        checkExecution(event.execution)
        if(!routing||!['answered','insufficient_evidence','needs_clarification','needs_split','pending_confirmation'].includes(event.answer_status??'')
          || !Array.isArray(event.preview_ids)||event.preview_ids.length>4||event.preview_ids.some(id=>typeof id!=='string'||!id)
          || (routing.route_type==='single_agent'&&(!execution||event.execution.agent_id!==execution.agent_id||event.execution.status!=='completed'))
          || (routing.route_type!=='single_agent'&&(execution||event.execution.status!=='skipped'||event.answer_status!==(routing.route_type==='multi_agent'?'needs_split':'needs_clarification')))
          || (execution?.agent_id==='knowledge_agent'&&!retrieved))throw new Error('自动服务完成状态无效。')
        checkResult(event.execution.agent_id,event.answer_status,event.preview_ids,event.cited_source_ids)
        if(execution?.agent_id==='knowledge_agent'&&(!Array.isArray(event.cited_source_ids)
          || event.cited_source_ids.some(id=>!sourceIds.includes(id))
          || (event.answer_status==='answered'&&!event.cited_source_ids.length)))throw new Error('自动资料服务引用无效。')
      }
    }else if(event.type==='routing_result'||event.type==='agent_start')throw new Error('当前模式不支持自动服务事件。')
    if (event.type === 'message_delta' && typeof event.content !== 'string') throw new Error('聊天文本格式无效。')
    if (event.type === 'tool_start' || event.type === 'tool_result') {
      const activity=toolActivity(event)
      if ((event.type==='tool_start') !== (activity.status==='running')) throw new Error('工具事件状态无效。')
    }
    if (event.type === 'retrieval_result' && (!['matched','no_evidence'].includes(event.status ?? '')
      || (event.needs_clarification !== undefined && typeof event.needs_clarification !== 'boolean')
      || (event.degraded_steps !== undefined && (!Array.isArray(event.degraded_steps) || event.degraded_steps.some(s=>!['rewrite_unavailable','bm25_unavailable','dense_unavailable','rerank_unavailable'].includes(s))))
      || !Number.isInteger(event.knowledge_base_revision) || !Array.isArray(event.sources) || event.sources.length>10
      || (event.status==='matched') !== (event.sources.length>0)
      || event.sources.some(s=>!s || typeof s.source_id!=='string' || typeof s.chunk_id!=='string' || typeof s.title!=='string' || typeof s.excerpt!=='string' || !Array.isArray(s.heading_path)))) throw new Error('资料来源格式无效。')
    if(event.type==='retrieval_result')sourceIds=event.sources!.map(s=>s.source_id)
    terminal = event.type === 'done' || event.type === 'error'
    onEvent(event)
  })
  if (!terminal) throw new Error('连接提前结束，回答状态待确认。')
}
