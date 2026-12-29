<script setup lang="ts">
import type { AutoMessageMetadata, AgentId } from '../services/api'
defineProps<{ metadata:AutoMessageMetadata; messageStatus:string }>()
const names:Record<AgentId,string>={general_agent:'通用助手',knowledge_agent:'校园资料',venue_agent:'场馆服务',billing_agent:'账单服务'}
const states={pending:'正在识别问题…',running:'处理中…',completed:'处理完成',failed:'处理失败',interrupted:'处理已停止',skipped:'本轮未执行服务'}
</script>
<template>
  <div class="agent-status" role="status" aria-label="自动服务状态">
    <span v-for="id in metadata.routing?.target_agents??[]" :key="id" class="agent-label">{{ names[id] }}</span>
    <small>{{ metadata.execution.status==='pending' && metadata.routing ? (metadata.routing.route_type==='single_agent'?'准备处理…':'准备提示…') : states[metadata.execution.status] }}</small>
    <small v-if="messageStatus==='failed' || messageStatus==='interrupted'">{{ metadata.execution.error_code === 'MODEL_TIMEOUT' ? '回答生成超时，已保留收到的内容' : metadata.execution.error_code?.startsWith('INTENT_') ? '问题识别未完成，请查看本轮错误详情' : metadata.execution.error_code === 'RESULT_PERSIST_FAILED' ? '保存状态待确认，请刷新查询运行状态' : '请查看本轮错误详情和已保存的内容' }}{{ metadata.preview_ids?.length ? '；已保存业务预览，请核对后再操作' : '' }}</small>
  </div>
</template>
<style scoped>
.agent-status{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:8px;color:#536476}.agent-label{background:#edf4ff;border-radius:5px;padding:2px 7px;font-size:12px}
</style>
