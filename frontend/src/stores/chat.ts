import { computed, ref } from 'vue'
import {checkPlannerMetadata} from '../services/plannerLoop.ts'
import { defineStore } from 'pinia'
import {initialMulti,queuedTask,checkMultiMetadata} from '../services/multi.ts'
import {memoryActivity} from '../services/memory.ts'
import {V5StreamState,type RoutingV2} from '../services/academic.ts'
import { ApiError, createConversation, listConversations, getHistory, getRun, streamChat, toolActivity, autoMetadata, knowledgeMetadata, type KnowledgeMetadata, type ChatMessage, type Conversation, type AnswerMode } from '../services/api.ts'

export const useChatStore = defineStore('chat', () => {
  const conversationId = ref<string>()
  const conversations = ref<Conversation[]>([])
  const total = ref(0), page = ref(1)
  const messages = ref<ChatMessage[]>([])
  const loading = ref(false), historyLoading = ref(false), hasMore = ref(false)
  const error = ref<string>()
  // Kept for legacy callers that still set an explicit mode. The workbench
  // passes auto explicitly, so users never need to choose this value.
  const answerMode = ref<AnswerMode>('chat')
  const canSend = computed(() => !loading.value && !historyLoading.value)
  let generation = 0, controller: AbortController | undefined, before: number | null = null
  let wake: (() => void) | undefined

  function cancel() { generation++; controller?.abort(); controller = undefined; wake?.(); wake = undefined; loading.value = false; historyLoading.value = false }
  function remember(id?: string) { if (typeof localStorage !== 'undefined') id ? localStorage.setItem('campus-conversation', id) : localStorage.removeItem('campus-conversation') }
  async function refreshConversations(more = false) {
    try {
      const next = more ? page.value + 1 : 1
      const result = await listConversations(next)
      conversations.value = more ? [...conversations.value, ...result.items] : result.items
      total.value = result.total; page.value = next
    } catch (cause) { error.value = cause instanceof Error ? cause.message : '读取会话失败' }
  }
  function upsert(message: ChatMessage) {
    const index = messages.value.findIndex(m => m.id === message.id)
    if (index >= 0) messages.value[index] = { ...message }
    else messages.value.push({ ...message })
  }
  async function recover(runId: string, ticket: number) {
    const deadline = Date.now() + 360_000
    loading.value = true
    try {
      while (ticket === generation && Date.now() < deadline) {
        const snapshot = await getRun(runId)
        if (ticket !== generation || snapshot.conversation_id !== conversationId.value) return
        upsert(snapshot.user_message); upsert({...snapshot.assistant_message,
          error_message:snapshot.error_message,error_code:snapshot.error_code})
        if (!['pending', 'running'].includes(snapshot.status)) {
          error.value = snapshot.status === 'completed' ? undefined : snapshot.error_message ?? '生成已中断，可重新发送问题。'
          return
        }
        await new Promise<void>(resolve => { const timer = setTimeout(() => { wake = undefined; resolve() }, 2000); wake = () => { clearTimeout(timer); resolve() } })
      }
      if (ticket === generation) error.value = '状态待确认，请稍后刷新。'
    } catch (cause) {
      if (ticket === generation) error.value = '状态待确认：' + (cause instanceof Error ? cause.message : '暂时无法查询')
    } finally { if (ticket === generation) loading.value = false }
  }
  async function selectConversation(id: string) {
    cancel(); const ticket = generation
    conversationId.value = id; remember(id); messages.value = []; error.value = undefined; historyLoading.value = true
    try {
      const result = await getHistory(id)
      if (ticket !== generation) return
      messages.value = result.items; before = result.next_before_seq; hasMore.value = result.has_more
      const active = [...result.items].reverse().find(m => m.role === 'assistant' && ['pending', 'streaming'].includes(m.status))
      if (active?.run_id) void recover(active.run_id, ticket)
    } catch (cause) { if (ticket === generation) error.value = cause instanceof Error ? cause.message : '读取历史失败' }
    finally { if (ticket === generation) historyLoading.value = false }
  }
  async function loadOlder() {
    if (!conversationId.value || !before || historyLoading.value) return
    const ticket = generation, id = conversationId.value
    historyLoading.value = true
    try {
      const result = await getHistory(id, before)
      if (ticket !== generation) return
      const ids = new Set(messages.value.map(m => m.id))
      messages.value = [...result.items.filter(m => !ids.has(m.id)), ...messages.value]
      before = result.next_before_seq; hasMore.value = result.has_more
    } catch (cause) { if (ticket === generation) error.value = cause instanceof Error ? cause.message : '读取历史失败' }
    finally { if (ticket === generation) historyLoading.value = false }
  }
  async function sendMessage(content: string, modeOverride?: AnswerMode) {
    const text = content.trim()
    if (!text || !canSend.value) return
    const ticket = generation
    const sendingMode = modeOverride ?? answerMode.value
    loading.value = true; error.value = undefined
    let runId: string | undefined, assistantId: string | undefined, userId: string | undefined, accepted = false
    try {
      if (!conversationId.value) {
        const conversation = await createConversation()
        if (ticket !== generation) return
        conversationId.value = conversation.conversation_id; remember(conversationId.value)
        conversations.value.unshift(conversation); total.value++
      }
      const cid = conversationId.value
      userId = crypto.randomUUID(); assistantId = crypto.randomUUID()
      messages.value.push({ id: userId, role: 'user', content: text, status: 'pending' }, { id: assistantId, role: 'assistant', content: '', status: 'pending' })
      controller = new AbortController()
      let sequence = 0
      let v5:V5StreamState|undefined
      await streamChat(cid, crypto.randomUUID(), text, event => {
        if (ticket !== generation || cid !== conversationId.value || event.conversation_id !== cid) return
        if (runId && event.run_id !== runId) throw new Error('聊天运行编号不一致。')
        if (event.event_seq <= sequence) return
        sequence = event.event_seq
        if (event.type === 'accepted') {
          if (!event.user_message_id || !event.assistant_message_id) throw new Error('聊天消息编号缺失。')
          accepted = true; runId = event.run_id
          const u = messages.value.find(m => m.id === userId)!, a = messages.value.find(m => m.id === assistantId)!
          u.id = event.user_message_id; u.run_id = runId; u.status = 'completed'
          a.id = event.assistant_message_id; a.run_id = runId
          if(sendingMode==='auto')a.metadata=autoMetadata()
          userId = u.id; assistantId = a.id
        }
        const a = messages.value.find(m => m.id === assistantId)
        if(event.type==='memory_status'){
          if(!accepted||!a)throw new Error('记忆活动没有对应消息。')
          const activity=memoryActivity(event.memory_activity)
          a.memory_activity??=[]
          const index=a.memory_activity.findIndex(x=>x.activity_id===activity.activity_id)
          if(index<0)a.memory_activity.push(activity);else a.memory_activity[index]=activity
          return
        }
        if(event.type==='routing_result'&&event.routing?.schema_version===2){
          if(!a)throw new Error('路由没有对应消息。')
          v5=new V5StreamState(event.routing);a.metadata=v5.metadata;return
        }
        if(v5){
          v5.consume(event);if(a)a.metadata=structuredClone(v5.metadata)
          if(a&&(event.type==='tool_start'||event.type==='tool_result')){
            const activity=toolActivity(event);a.tool_calls??=[]
            const index=a.tool_calls.findIndex(c=>c.tool_call_id===activity.tool_call_id)
            if(index<0)a.tool_calls.push(activity);else a.tool_calls[index]=activity
          }
          if(a&&event.type==='message_delta'){a.content+=event.content;a.status='streaming'}
          if(a&&event.type==='done')a.status='completed'
          if(event.type==='error'){if(a){a.status='failed';a.error_message=event.message;a.error_code=event.code}error.value=event.message??'处理失败';throw new Error(error.value)}
          return
        }
        if(event.metadata_schema_version===4||event.metadata?.schema_version===4){
          if(!a)throw new Error('多轮状态没有对应消息。')
          checkPlannerMetadata(event.metadata);a.metadata=event.metadata
        }
        if(event.type==='routing_result'){
          if(!a||a.metadata?.answer_mode!=='auto')throw new Error('意图识别没有对应消息。')
          a.metadata.routing=event.routing!
        }
        if(event.type==='agent_start'){
          if(!a||a.metadata?.answer_mode!=='auto')throw new Error('服务开始没有对应消息。')
          if(a.metadata.schema_version!==2)throw new Error('服务开始状态无效。')
          a.metadata.execution=event.execution!
        }
        if(event.type==='planning_start'){
          if(!a||a.metadata?.answer_mode!=='auto'||!a.metadata.routing||a.metadata.schema_version===5)throw new Error('规划没有对应消息。')
          a.metadata=initialMulti(a.metadata.routing)
        }
        if(a?.metadata?.answer_mode==='auto'&&a.metadata.schema_version===3){
          const m=a.metadata,o=m.orchestration
          if(event.type==='plan_result'){
            o.planning_status='completed';o.plan_decision=event.decision!;o.plan_reason_code=event.reason_code!
            o.tasks=event.tasks!.map(queuedTask);o.aggregate_status=event.decision==='execute'?'running':'skipped'
            m.answer_status=event.decision==='execute'?'pending':event.decision!
            m.usage_breakdown.tasks=o.tasks.map(t=>({task_id:t.task_id,usage:null}))
          }
          if(event.type==='task_start')o.tasks.find(t=>t.task_id===event.task_id)!.status='running'
          if(event.type==='task_retrieval_result'){
            const t=o.tasks.find(t=>t.task_id===event.task_id)!,r=event.retrieval!
            t.knowledge={schema_version:1,answer_mode:'knowledge',answer_status:'pending',knowledge_base_revision:r.knowledge_base_revision as number,
              sources:r.sources as KnowledgeMetadata['sources'],cited_source_ids:[],degraded_steps:r.degraded_steps as KnowledgeMetadata['degraded_steps']}
          }
          if(event.type==='task_result'||event.type==='task_error'){
            o.tasks[event.task!.ordinal-1]=event.task!
            m.preview_ids=[...new Set(o.tasks.flatMap(t=>t.preview_ids))]
          }
          if(event.type==='done'){
            m.orchestration=event.orchestration!;m.answer_status=event.answer_status!;m.preview_ids=event.preview_ids!
            checkMultiMetadata(m)
          }
        }
        if (event.type==='tool_start' || event.type==='tool_result') {
          if (!accepted || !a) throw new Error('工具事件没有对应消息。')
          const activity=toolActivity(event)
          a.tool_calls ??= []
          const index=a.tool_calls.findIndex(c=>c.tool_call_id===activity.tool_call_id)
          if (event.type==='tool_start') {
            if(index>=0) throw new Error('工具调用编号重复。')
            a.tool_calls.push(activity)
          } else {
            if(index<0 || a.tool_calls[index].tool_name!==activity.tool_name || a.tool_calls[index].status!=='running') throw new Error('工具结果没有对应调用。')
            a.tool_calls[index]=activity
          }
        }
        if (event.type === 'retrieval_result') {
          if (!accepted || !a) throw new Error('资料检索没有对应消息。')
          const knowledge:KnowledgeMetadata = { schema_version:1,answer_mode:'knowledge',answer_status:'pending',knowledge_base_revision:event.knowledge_base_revision!,sources:event.sources!,cited_source_ids:[] }
          if (event.degraded_steps?.length) knowledge.degraded_steps = event.degraded_steps
          if(a.metadata?.answer_mode==='auto'&&a.metadata.schema_version===2)a.metadata.knowledge=knowledge
          else a.metadata=knowledge
        }
        if (event.type === 'message_delta') {
          if (!accepted || !a || event.message_id !== a.id) throw new Error('聊天文本没有对应消息。')
          a.content += event.content; a.status = 'streaming'
        }
        if (event.type === 'done') {
          if (!accepted || !a || event.message_id !== a.id) throw new Error('聊天完成事件缺少对应消息。')
          const knowledge=knowledgeMetadata(a.metadata)
          if (knowledge) {
            if (!['answered','insufficient_evidence',...(sendingMode==='auto'?['needs_clarification']:[])].includes(event.answer_status ?? '') || !Array.isArray(event.cited_source_ids) || event.cited_source_ids.some(id=>!knowledge.sources.some(s=>s.source_id===id))) throw new Error('回答引用格式无效。')
            knowledge.answer_status=event.answer_status==='answered'?'answered':'insufficient_evidence'; knowledge.cited_source_ids=event.cited_source_ids
          }
          if(a.metadata?.answer_mode==='auto'&&a.metadata.schema_version===2){
            const metadata=a.metadata
            metadata.answer_status=event.answer_status as typeof metadata.answer_status
            metadata.execution=event.execution!;metadata.preview_ids=event.preview_ids!
          }
          a.status = 'completed'
        }
        if (event.type === 'error') {
          if (a) {
            a.status = 'failed'
            a.error_message=event.message;a.error_code=event.code
            if(a.metadata?.answer_mode==='auto'&&a.metadata.schema_version===2)a.metadata.execution={...a.metadata.execution,status:'failed',elapsed_ms:0,error_code:event.code??null}
          }
          error.value = event.message ?? '生成失败'
          if(event.code==='RESULT_PERSIST_FAILED'||[3,4].includes(a?.metadata?.schema_version??0))throw new Error(error.value)
        }
      }, controller.signal, sendingMode)
    } catch (cause) {
      if (ticket !== generation) return
      error.value = cause instanceof Error ? cause.message : '聊天服务暂时不可用'
      const a = messages.value.find(m => m.id === assistantId)
      if (a) a.status = accepted ? 'unknown' : 'failed'
      const existingRun = cause instanceof ApiError ? cause.details?.run_id : undefined
      if (existingRun) {
        messages.value = messages.value.filter(m => m.id !== userId && m.id !== assistantId)
        await recover(existingRun, ticket)
      } else if (runId) await recover(runId, ticket)
      else if (conversationId.value) {
        // accepted may have been lost: history is the source of run IDs. Never replay POST.
        const history = await getHistory(conversationId.value).catch(() => undefined)
        if (ticket !== generation) return
        if (history?.items.length) {
          messages.value = history.items
          const active = [...history.items].reverse().find(m => m.role === 'assistant' && ['pending', 'streaming'].includes(m.status))
          if (active?.run_id) await recover(active.run_id, ticket)
        }
      }
    } finally {
      if (ticket === generation) { loading.value = false; controller = undefined; void refreshConversations() }
    }
  }
  function reset() { cancel(); conversationId.value = undefined; remember(); messages.value = []; error.value = undefined; before = null; hasMore.value = false }
  async function stop() {
    const id = conversationId.value
    cancel()
    if (id) await selectConversation(id)
  }
  async function initialize(preferred?: string) {
    await refreshConversations()
    const stored = preferred ?? (typeof localStorage !== 'undefined' ? localStorage.getItem('campus-conversation') : null)
    if (stored) await selectConversation(stored)
  }
  return { answerMode, conversationId, conversations, total, messages, loading, historyLoading, hasMore, error, canSend, sendMessage, reset, stop, initialize, selectConversation, loadOlder, refreshConversations }
})
