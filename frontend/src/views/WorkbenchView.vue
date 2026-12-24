<script setup lang="ts">
import { nextTick, ref, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useChatStore } from '../stores/chat'
import KnowledgeSources from '../components/KnowledgeSources.vue'
import ToolCalls from '../components/ToolCalls.vue'
import BusinessPanel from '../components/BusinessPanel.vue'
import AgentStatus from '../components/AgentStatus.vue'
import AcademicStatus from '../components/AcademicStatus.vue'
import MultiAgentStatus from '../components/MultiAgentStatus.vue'
import PlannerLoopStatus from '../components/PlannerLoopStatus.vue'
import MemoryPanel from '../components/MemoryPanel.vue'
import MemoryActivity from '../components/MemoryActivity.vue'
import { knowledgeMetadata } from '../services/api'

const chat = useChatStore()
const draft = ref('')
const section=ref<'chat'|'reservation'|'bill'>('chat')
const businessRefresh=ref(0)
const showBusiness=computed(()=>chat.answerMode==='tools'||chat.messages.some(m=>m.metadata?.answer_mode==='auto' &&
  ((m.metadata.schema_version===5?m.metadata.routing.target_agents.some(id=>['venue_agent','billing_agent'].includes(id)):m.metadata.schema_version===4?m.metadata.tasks.some(t=>t.report?.preview_ids.length):m.metadata.preview_ids.length>0)||(m.metadata.schema_version===2?['venue_agent','billing_agent'].includes(m.metadata.execution.agent_id??''):
    m.metadata.routing.target_agents.some(id=>['venue_agent','billing_agent'].includes(id))))))
watch(()=>chat.loading,loading=>{if(!loading) businessRefresh.value++})
const messagesEl = ref<HTMLElement>()
const route = useRoute(), router = useRouter()
let initialized = false
onMounted(async () => {
  await chat.initialize(typeof route.query.conversation === 'string' ? route.query.conversation : undefined)
  initialized = true
  if (chat.conversationId) void router.replace({ query: { conversation: chat.conversationId } })
})
watch(() => chat.conversationId, id => {
  if (initialized) void router.replace({ query: id ? { conversation: id } : {} })
})
watch(() => route.query.conversation, id => {
  if (!initialized || id === chat.conversationId) return
  if (typeof id === 'string') void chat.selectConversation(id)
  else chat.reset()
})
watch(() => chat.messages.map(m => m.content).join(''), async () => {
  await nextTick()
  messagesEl.value?.scrollTo({ top: messagesEl.value.scrollHeight })
})
onBeforeUnmount(() => chat.reset())

async function send() {
  const text = draft.value
  draft.value = ''
  await chat.sendMessage(text)
  await nextTick()
  messagesEl.value?.scrollTo({ top: messagesEl.value.scrollHeight, behavior: 'smooth' })
}

function useSuggestion(text: string) {
  draft.value = text
}
</script>

<template>
  <div class="app-shell">
    <header class="topbar">
      <div class="brand"><span class="brand-mark">智</span><div><strong>校园智能服务平台</strong><small>Campus Service Copilot</small></div></div>
      <div class="topbar-actions"><el-tag type="success" effect="plain">演示环境</el-tag><el-avatar :size="32">同</el-avatar></div>
    </header>
    <div class="workspace">
      <aside class="sidebar">
        <el-button class="new-chat" type="primary" @click="section='chat'; chat.reset()">＋ 新建对话</el-button>
        <div class="nav-title">工作台</div>
        <nav><button class="nav-item" :class="{active:section==='chat'}" @click="section='chat'">💬 智能问答</button><button class="nav-item" :class="{active:section==='reservation'}" @click="section='reservation'">📅 我的预约</button><button class="nav-item" :class="{active:section==='bill'}" @click="section='bill'">🧾 账单中心</button></nav>
        <div class="nav-title">对话历史</div>
        <div class="conversation-list"><button v-for="item in chat.conversations" :key="item.conversation_id" class="conversation-item" :class="{ selected: item.conversation_id === chat.conversationId }" @click="section='chat'; chat.selectConversation(item.conversation_id)">{{ item.title }}</button><el-button v-if="chat.conversations.length < chat.total" text @click="chat.refreshConversations(true)">更多会话</el-button></div>
        <div class="sidebar-footer">开发演示用户 · 对话保存于服务端</div>
      </aside>
      <main v-if="section==='chat'" class="chat-panel">
        <div ref="messagesEl" class="messages">
          <div class="history-controls"><el-button v-if="chat.hasMore" text :loading="chat.historyLoading" @click="chat.loadOlder">加载更早消息</el-button><span v-if="chat.historyLoading">正在读取历史…</span></div>
          <section v-if="!chat.messages.length" class="welcome">
            <div class="welcome-icon">✦</div><h1>你好，我是校园智能助手</h1><p>选择自动模式识别问题并调用对应服务，或手动选择普通对话、校园资料和校园服务。多事项会分别处理；业务预览需要逐项确认。</p>
            <div class="suggestions"><button @click="useSuggestion('我叫小明，是计算机专业的学生，请记住。')">介绍一下自己 <span>›</span></button><button @click="useSuggestion('帮我制定一份本周的学习计划')">制定学习计划 <span>›</span></button><button @click="useSuggestion('我刚才告诉你我叫什么？')">试试会话记忆 <span>›</span></button></div>
          </section>
          <article v-for="item in chat.messages" :key="item.id" class="message-row" :class="item.role"><div class="message-avatar">{{ item.role === 'user' ? '我' : '智' }}</div><div class="message-bubble"><AcademicStatus v-if="item.metadata?.answer_mode==='auto' && item.metadata.schema_version===5" :metadata="item.metadata" :calls="item.tool_calls??[]" :message-status="item.status" /><PlannerLoopStatus v-if="item.metadata?.answer_mode==='auto' && item.metadata.schema_version===4" :metadata="item.metadata" :calls="item.tool_calls??[]" :message-status="item.status" /><MultiAgentStatus v-if="item.metadata?.answer_mode==='auto' && item.metadata.schema_version===3" :metadata="item.metadata" :calls="item.tool_calls??[]" :message-status="item.status" /><AgentStatus v-if="item.metadata?.answer_mode==='auto' && item.metadata.schema_version===2" :metadata="item.metadata" :message-status="item.status" /><ToolCalls v-if="item.tool_calls?.length && ![3,4,5].includes(item.metadata?.schema_version??0)" :calls="item.tool_calls" /><MemoryActivity v-if="item.memory_activity?.length" :activities="item.memory_activity" /><p>{{ item.content }}<span v-if="item.status === 'streaming' || item.status === 'pending'" class="cursor"></span></p><KnowledgeSources v-if="knowledgeMetadata(item.metadata)" :metadata="knowledgeMetadata(item.metadata)!" :completed="item.status === 'completed'" /><small v-if="item.status === 'failed'" class="error-text">生成失败，可重新发送问题</small><small v-else-if="item.status === 'interrupted'">生成已停止，保留已保存的内容</small><small v-else-if="item.status === 'unknown'">状态待确认，请刷新</small><small v-else-if="item.status === 'pending'">{{ chat.answerMode === 'knowledge' && !item.metadata ? '正在检索资料…' : '等待生成…' }}</small></div></article>
          <BusinessPanel v-if="showBusiness && chat.conversationId" :conversation-id="chat.conversationId" :refresh-key="businessRefresh" compact />
        </div>
        <div class="composer-wrap"><div style="margin-bottom:8px"><label for="answer-mode">问答方式 </label><select id="answer-mode" v-model="chat.answerMode" :disabled="chat.loading"><option value="chat">普通对话</option><option value="knowledge">校园资料</option><option value="tools">校园服务</option><option value="auto">自动</option></select><small v-if="chat.answerMode === 'tools'" style="margin-left:12px">模拟服务：可查询场馆、空闲时间和本人账单</small></div><el-alert v-if="chat.error" :title="chat.error" type="error" :closable="false" show-icon /><div class="composer"><el-input v-model="draft" type="textarea" :maxlength="8000" :autosize="{ minRows: 1, maxRows: 5 }" placeholder="输入问题，继续当前对话…" @keydown.enter.exact.prevent="send" /><el-button v-if="chat.loading" type="warning" @click="chat.stop">停止生成</el-button><el-button v-else type="primary" :disabled="!chat.canSend || !draft.trim()" @click="send">发送 ↗</el-button></div><div class="composer-hint">AI 生成内容仅供参考，请核对重要信息 · Enter 发送，Shift + Enter 换行</div></div>
      </main>
      <main v-else class="chat-panel"><BusinessPanel :key="section" :kind="section" /></main>
      <aside class="context-panel"><MemoryPanel :conversation-id="chat.conversationId" :refresh-key="businessRefresh" /><div class="context-heading"><span>聊天助手</span><el-tag size="small">开发版</el-tag></div><div class="context-card"><h3>当前能力</h3><p>支持流式回答、会话历史和长对话摘要。新对话独立记忆。</p><div class="ability"><span>💬</span><div><strong>通用问答</strong><small>连续交流与学习建议</small></div></div><div class="ability"><span>◷</span><div><strong>会话记忆</strong><small>近期对话与较早内容摘要</small></div></div><div class="ability"><span>⌕</span><div><strong>校园资料</strong><small>查询已收录资料，展开来源核对原文</small></div></div></div><div class="context-card muted"><h3>隐私与安全</h3><p>当前使用演示用户，尚未接入正式登录。重要信息请自行核实，避免输入敏感个人资料。</p></div></aside>
    </div>
  </div>
</template>
