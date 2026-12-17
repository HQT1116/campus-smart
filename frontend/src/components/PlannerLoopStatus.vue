<script setup lang="ts">
import type {PlannerMetadata} from '../services/plannerLoop'
import {plannerKnowledge,goalText} from '../services/plannerLoop'
import type {ToolActivity} from '../services/api'
import KnowledgeSources from './KnowledgeSources.vue'
import ToolCalls from './ToolCalls.vue'
defineProps<{metadata:PlannerMetadata;calls:ToolActivity[];messageStatus:string}>()
const titles:Record<string,string>={general_agent:'通用问答',knowledge_agent:'校园资料',venue_agent:'场馆服务',billing_agent:'账单服务'}
const states:Record<string,string>={pending:'等待处理',running:'处理中',completed:'处理完成',failed:'处理失败',interrupted:'已停止'}
const actions:Record<string,string>={tool:'调用服务',retrieve:'检索资料',finish:'核验结果'}
</script>
<template>
  <section class="planner-status" aria-label="多轮事项处理状态" aria-live="polite">
    <p v-if="!metadata.rounds.length && !metadata.termination" role="status">正在规划各个事项…</p>
    <p v-if="messageStatus==='interrupted'">处理已停止，已完成的结果和预览保留如下。</p>
    <p v-if="metadata.final_answer?.composition_status==='deterministic_fallback'">已保留各事项结果，请核对以下答复。</p>
    <p v-if="metadata.tasks.some(t=>t.status==='failed')">部分事项未完成，请查看对应错误；其他结果保留。</p>
    <div v-for="batch in metadata.rounds" :key="batch.round_no">
      <strong>第 {{ batch.round_no }} 批处理</strong>
      <article v-for="task in metadata.tasks.filter(t=>t.assignment.round_no===batch.round_no)" :key="task.assignment.task_id" class="task-card">
        <strong>{{ titles[task.assignment.agent_id] }}</strong><span> · {{ states[task.status] }}</span>
        <p>{{ task.assignment.objective }}</p>
        <ol v-if="task.steps.length" class="steps"><li v-for="step in task.steps" :key="step.step_no">步骤 {{ step.step_no }}：{{ actions[step.action_kind] }} · {{ step.status==='running'?'进行中':step.status==='succeeded'?'完成':step.status==='interrupted'?'已停止':'未完成' }}</li></ol>
        <p v-if="task.report?.error" role="alert">{{ task.report.error.message }}</p>
        <p v-if="task.report?.preview_ids.length">已保存业务预览，请在下方业务面板逐项核对并确认。</p>
        <p v-for="(item,index) in task.report?.unresolved_items??[]" :key="index">{{ item.message }}<span v-if="item.missing_fields.length">：{{ item.missing_fields.join('、') }}</span></p>
        <details v-if="task.report?.answer"><summary>查看本事项结果</summary><p class="answer">{{ task.report.answer }}</p></details>
        <ToolCalls :calls="calls.filter(c=>c.task_id===task.assignment.task_id)" />
        <KnowledgeSources v-if="plannerKnowledge(metadata,task)" :metadata="plannerKnowledge(metadata,task)!" :completed="task.status==='completed'" />
      </article>
    </div>
    <ul v-if="metadata.termination" class="goal-status"><li v-for="goal in metadata.goals" :key="goal.goal_id">{{ goal.spec?.objective??titles[goal.intent+'_agent'] }}：{{ goalText[goal.assessment.status] }}</li></ul>
  </section>
</template>
<style scoped>
.planner-status{font-size:13px;color:#536476;margin-bottom:12px}.task-card{padding:12px;border:1px solid #dce5ee;border-radius:8px;margin:8px 0;background:#f7fafc}.steps{padding-left:22px;line-height:1.8}.answer{white-space:pre-wrap;overflow-wrap:anywhere}summary{cursor:pointer;margin:10px 0}p[role=alert]{color:#b03232}.goal-status{line-height:1.8;padding-left:20px}
</style>
