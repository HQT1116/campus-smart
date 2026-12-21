<script setup lang="ts">
import type {MemoryActivity} from '../services/memory'
defineProps<{activities:MemoryActivity[]}>()
const statuses:Record<string,string>={running:'进行中',succeeded:'已完成',empty:'未找到相关记忆',deferred:'已延后',failed:'暂时不可用',interrupted:'已停止'}
</script>
<template><details v-if="activities.length"><summary>记忆活动</summary><p v-for="activity in activities" :key="activity.activity_id">{{activity.operation==='profile'?'整理用户画像':activity.operation==='retrieve'?'检索记忆':activity.operation==='search'?'查找历史':activity.operation==='read_source'?'查看历史原文':activity.operation==='query_history'?'查询对话记录':'整理较早对话'}} · {{statuses[activity.status]}} · {{activity.result_count}} 条</p></details></template>
