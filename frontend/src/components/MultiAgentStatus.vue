<script setup lang="ts">
import type {MultiAgentMessageMetadata} from '../services/multi'
import {taskPresentation} from '../services/multi'
import type {ToolActivity} from '../services/api'
import KnowledgeSources from './KnowledgeSources.vue'
import ToolCalls from './ToolCalls.vue'
defineProps<{metadata:MultiAgentMessageMetadata;calls:ToolActivity[];messageStatus:string}>()
</script>
<template>
  <section class="multi-status" aria-label="多事项处理状态" aria-live="polite">
    <p v-if="['pending','running'].includes(metadata.orchestration.planning_status)" role="status">正在规划各个事项…</p>
    <p v-else-if="metadata.orchestration.aggregate_status==='partial_success'">部分事项已完成，请查看下方失败事项。</p>
    <p v-else-if="messageStatus==='interrupted'">处理已停止，已完成的事项保留如下。</p>
    <article v-for="task in metadata.orchestration.tasks" :key="task.task_id" class="task-card">
      <strong>{{ taskPresentation(task,calls).title }}</strong><span class="task-state">{{ taskPresentation(task,calls).state }}</span>
      <p v-if="task.error" role="alert">{{ task.error.message }}</p>
      <p v-if="task.preview_ids.length">已保存业务预览，请在下方业务面板核对并分别确认。</p>
      <details v-if="task.content"><summary>查看本事项结果</summary><p class="task-content">{{ task.content }}</p></details>
      <ToolCalls :calls="taskPresentation(task,calls).calls" />
      <KnowledgeSources v-if="task.knowledge" :metadata="task.knowledge" :completed="task.status==='completed'" />
    </article>
  </section>
</template>
<style scoped>
.multi-status{margin-bottom:12px;font-size:13px;color:#536476}.task-card{padding:12px;border:1px solid #dce5ee;border-radius:8px;margin:8px 0;background:#f7fafc}.task-state{margin-left:12px}.task-content{white-space:pre-wrap;overflow-wrap:anywhere}.task-card summary{cursor:pointer;margin:10px 0}.task-card p[role=alert]{color:#b03232}
</style>
