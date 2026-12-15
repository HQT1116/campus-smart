import axios from 'axios'
import { consumeEvents, type RawEvent } from './sse.ts'

export const baseURL = import.meta.env?.VITE_API_BASE_URL ?? '/api/v1'
export const api = axios.create({ baseURL, timeout: 15_000, headers: { 'Content-Type': 'application/json', 'X-Demo-User-Id': 'demo-user' } })

export type MessageStatus = 'pending' | 'streaming' | 'completed' | 'failed' | 'interrupted' | 'unknown'
export type AnswerMode = 'chat' | 'knowledge' | 'tools'
export interface ToolActivity { tool_call_id:string; tool_name:'list_venues'|'check_availability'|'list_bills'|'list_reservations'|'preview_reservation'|'preview_bill'|'unregistered'; status:'running'|'succeeded'|'failed'|'blocked'|'interrupted'; elapsed_ms:number; error_code:string|null; message:string }
export type DegradedStep = 'rewrite_unavailable'|'bm25_unavailable'|'dense_unavailable'|'rerank_unavailable'
export interface KnowledgeSource { source_id:string; document_id:string; version_id:string; version:number; chunk_id:string; title:string; heading_path:string[]; line_start:number|null; line_end:number|null; page_start:number|null; page_end:number|null; content_hash:string; excerpt:string; source_url:string|null }
export interface KnowledgeMetadata { schema_version:number; answer_mode:AnswerMode; answer_status:'pending'|'answered'|'insufficient_evidence'; knowledge_base_revision:number; sources:KnowledgeSource[]; cited_source_ids:string[]; degraded_steps?:DegradedStep[] }
export interface KnowledgeChunk { content:string; title:string; heading_path:string[]; version:number; version_status:'ready'|'retired'; line_start?:number; line_end?:number; page_start?:number; page_end?:number }
export interface ChatMessage { id: string; run_id?: string; role: 'user' | 'assistant'; content: string; status: MessageStatus; seq?: number; metadata?:KnowledgeMetadata|null; tool_calls?:ToolActivity[] }
export interface Conversation { conversation_id: string; title: string; updated_at?: string; active_run_id?: string | null }
export interface History { items: ChatMessage[]; has_more: boolean; next_before_seq: number | null }
export interface RunSnapshot { run_id: string; conversation_id: string; status: MessageStatus | 'running'; user_message: ChatMessage; assistant_message: ChatMessage; error_code?: string; error_message?: string }
export interface StreamEvent extends RawEvent { type: 'accepted' | 'retrieval_result' | 'message_delta' | 'tool_start' | 'tool_result' | 'error' | 'done'; request_id: string; run_id: string; conversation_id: string; event_seq: number; user_message_id?: string; assistant_message_id?: string; message_id?: string; content?: string; message?: string; code?: string; status?:string; knowledge_base_revision?:number; sources?:KnowledgeSource[]; answer_status?:KnowledgeMetadata['answer_status']; cited_source_ids?:string[]; degraded_steps?:DegradedStep[]; needs_clarification?:boolean }

export class ApiError extends Error {
  code: string
  details?: { run_id?: string; status?: string }
  constructor(message: string, code: string, details?: { run_id?: string; status?: string }) {
    super(message); this.code = code; this.details = details
  }
}

export function toolActivity(event:Record<string,unknown>): ToolActivity {
  if (typeof event.tool_call_id!=='string' || !event.tool_call_id || event.tool_call_id.length>128
    || !['list_venues','check_availability','list_bills','list_reservations','preview_reservation','preview_bill','unregistered'].includes(String(event.tool_name))
    || !['running','succeeded','failed','blocked','interrupted'].includes(String(event.status))
    || !Number.isInteger(event.elapsed_ms) || Number(event.elapsed_ms)<0
    || (event.error_code!==null && typeof event.error_code!=='string') || typeof event.message!=='string') throw new Error('工具状态格式无效。')
  return {tool_call_id:event.tool_call_id,tool_name:event.tool_name as ToolActivity['tool_name'],status:event.status as ToolActivity['status'],elapsed_ms:Number(event.elapsed_ms),error_code:event.error_code as string|null,message:event.message}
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
export const getHistory = (id: string, before?: number) => request<History>('/conversations/' + id + '/messages?limit=40' + (before ? '&before_seq=' + before : ''))
export const getRun = (id: string) => request<RunSnapshot>('/chat/runs/' + id)
export const getKnowledgeChunk = (id:string) => request<KnowledgeChunk>('/knowledge/chunks/' + encodeURIComponent(id))

export async function streamChat(conversationId: string, clientRequestId: string, message: string, onEvent: (event: StreamEvent) => void, signal: AbortSignal, answerMode:AnswerMode='chat') {
  const response = await fetch(baseURL + '/chat/stream', {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Demo-User-Id': 'demo-user', Accept: 'text/event-stream' },
    body: JSON.stringify({ conversation_id: conversationId, client_request_id: clientRequestId, message, answer_mode:answerMode }), signal,
  })
  if (!response.ok) await checked(response)
  if (!response.body) throw new Error('聊天服务没有返回数据。')
  let terminal = false
  await consumeEvents(response.body, raw => {
    const event = raw as StreamEvent
    if (!['accepted', 'retrieval_result', 'message_delta', 'tool_start', 'tool_result', 'error', 'done'].includes(event.type)
      || typeof event.run_id !== 'string' || typeof event.conversation_id !== 'string'
      || !Number.isInteger(event.event_seq)) throw new Error('聊天事件格式无效。')
    if (terminal) throw new Error('聊天终止后收到额外事件。')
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
    terminal = event.type === 'done' || event.type === 'error'
    onEvent(event)
  })
  if (!terminal) throw new Error('连接提前结束，回答状态待确认。')
}
