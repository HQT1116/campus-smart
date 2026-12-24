<script setup lang="ts">
import type {MetadataV5,AcademicMetadata} from '../services/academic'
import AcademicSources from './AcademicSources.vue'
import ToolCalls from './ToolCalls.vue'
import KnowledgeSources from './KnowledgeSources.vue'
import type {ToolActivity,KnowledgeMetadata} from '../services/api'
defineProps<{metadata:MetadataV5;calls:ToolActivity[];messageStatus:string}>()
const titles:Record<string,string>={general_agent:'通用问答',knowledge_agent:'校园资料',venue_agent:'场馆服务',billing_agent:'账单服务',academic_agent:'学术论文'}
const states:Record<string,string>={pending:'等待处理',queued:'等待处理',running:'处理中',completed:'已完成',failed:'失败',interrupted:'已停止',skipped:'已提示'}
function papers(m:MetadataV5,id:string):AcademicMetadata|null {
  if(m.execution_kind!=='planner_loop')return null
  const sources=m.state.evidence.filter(e=>e.task_id===id&&e.kind==='paper'&&e.paper).map(e=>e.paper!)
  return sources.length?{schema_version:1,basis:'abstract',sources,cited_source_ids:[]}:null
}
function knowledge(m:MetadataV5,id:string):KnowledgeMetadata|null {
  if(m.execution_kind!=='planner_loop')return null
  const sources=m.state.evidence.filter(e=>e.task_id===id&&e.kind==='knowledge'&&e.source).map(e=>({...e.source!,source_id:e.evidence_id.toUpperCase()}))
  return sources.length?{schema_version:1,answer_mode:'knowledge',answer_status:'pending',knowledge_base_revision:0,sources,cited_source_ids:[]}:null
}
</script>
<template>
  <section aria-label="自动服务状态" class="academic-status">
    <template v-if="metadata.execution_kind==='single'">
      <p role="status">{{ metadata.state.agent_id?titles[metadata.state.agent_id]:'正在识别' }} · {{ states[metadata.state.execution.status] }}</p>
      <ToolCalls :calls="calls" />
      <AcademicSources v-if="metadata.state.academic" :metadata="metadata.state.academic" />
      <KnowledgeSources v-if="metadata.state.knowledge" :metadata="metadata.state.knowledge" :completed="messageStatus==='completed'" />
    </template>
    <template v-else-if="metadata.execution_kind==='independent_parallel'">
      <article v-for="task in metadata.state.orchestration.tasks" :key="task.task_id">
        <strong>{{ titles[task.agent_id] }} · {{ states[task.status] }}</strong>
        <p v-if="task.error" role="alert">{{ task.error.message }}</p>
        <details v-if="task.content"><summary>查看事项答复</summary><p>{{ task.content }}</p></details>
        <ToolCalls :calls="calls.filter(c=>c.task_id===task.task_id)" />
        <AcademicSources v-if="task.academic" :metadata="task.academic" />
        <KnowledgeSources v-if="task.knowledge" :metadata="task.knowledge" :completed="task.status==='completed'" />
      </article>
    </template>
    <template v-else>
      <article v-for="task in metadata.state.tasks" :key="task.assignment.task_id">
        <strong>第 {{ task.assignment.round_no }} 批 · {{ titles[task.assignment.agent_id] }} · {{ states[task.status] }}</strong>
        <p>{{ task.assignment.objective }}</p>
        <p v-if="task.report?.error" role="alert">{{ task.report.error.message }}</p>
        <details v-if="task.report?.answer"><summary>查看事项答复</summary><p>{{ task.report.answer }}</p></details>
        <ToolCalls :calls="calls.filter(c=>c.task_id===task.assignment.task_id)" />
        <AcademicSources v-if="papers(metadata,task.assignment.task_id)" :metadata="papers(metadata,task.assignment.task_id)!" />
        <KnowledgeSources v-if="knowledge(metadata,task.assignment.task_id)" :metadata="knowledge(metadata,task.assignment.task_id)!" :completed="task.status==='completed'" />
      </article>
    </template>
  </section>
</template>
<style scoped>
.academic-status{font-size:13px;color:#536476}article{border:1px solid #dce5ee;border-radius:8px;padding:10px;margin:8px 0}details p{white-space:pre-wrap}summary{cursor:pointer}p[role=alert]{color:#b03232}
</style>
