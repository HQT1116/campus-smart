<script setup lang="ts">
import type { ToolActivity } from '../services/api'
defineProps<{ calls:ToolActivity[] }>()
const names:Record<ToolActivity['tool_name'],string>={list_venues:'查询场馆',check_availability:'查询空闲时间',list_bills:'查询我的账单',list_reservations:'查询我的预约',preview_reservation:'准备预约预览',preview_bill:'准备账单预览',search_papers:'检索论文',get_paper:'读取论文摘要',unregistered:'未开放的工具'}
const statuses:Record<ToolActivity['status'],string>={running:'处理中…',succeeded:'已完成',failed:'失败',blocked:'已拦截',interrupted:'已中断'}
</script>

<template>
  <ul v-if="calls.length" class="tool-calls" aria-label="校园服务查询记录" aria-live="polite">
    <li v-for="call in calls" :key="call.tool_call_id">
      <strong>{{ names[call.tool_name] }}</strong> · {{ statuses[call.status] }}
      <small v-if="call.status!=='running'">（{{ call.elapsed_ms }} ms）</small>
      <span v-if="['failed','blocked','interrupted'].includes(call.status)" class="tool-error">{{ call.message }}</span>
    </li>
  </ul>
</template>

<style scoped>
.tool-calls { padding:10px 14px; margin:0 0 10px; list-style:none; border:1px solid #dce6ed; border-radius:8px; font-size:13px; color:#506578; }
.tool-calls li + li { margin-top:6px; }
.tool-error { display:block; color:#b34a38; margin-top:3px; }
</style>
