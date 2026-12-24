<script setup lang="ts">
import {reactive,ref,watch} from 'vue'
import {request} from '../services/api'
import {MemoryPanelState,preferenceNames,type MemoryPage,type MemoryRecord} from '../services/memory'
const props=defineProps<{refreshKey?:number;conversationId?:string}>()
const open=ref(false)
const state=reactive(new MemoryPanelState({
  list:(page,conversationId)=>request<MemoryPage>('/memories?page='+page+(conversationId?'&conversation_id='+encodeURIComponent(conversationId):'&kind=preference')),
  detail:id=>request<MemoryRecord>('/memories/'+encodeURIComponent(id)),
  edit:(key,value,version,idempotencyKey)=>request<MemoryRecord>('/memories/preferences/'+encodeURIComponent(key),{method:'PATCH',headers:{'Idempotency-Key':idempotencyKey},body:JSON.stringify({value,expected_version:version})}),
  remove:(id,version,idempotencyKey)=>request('/memories/'+encodeURIComponent(id),{method:'DELETE',headers:{'Idempotency-Key':idempotencyKey},body:JSON.stringify({expected_version:version})})
}))
watch(()=>[props.refreshKey,props.conversationId],()=>{if(open.value){state.selected=null;void state.load(1,props.conversationId)}})
function toggle(){open.value=!open.value;if(open.value)void state.load(1,props.conversationId)}
</script>
<template>
  <section class="context-card memory-panel">
    <button type="button" :aria-expanded="open" @click="toggle">我的长期记忆 {{open?'▾':'▸'}}</button>
    <div v-if="open">
      <p>当前会话显示本会话的较早经历；用户画像偏好在所有会话中共享。每累计五次对话摘要自动总结偏好，偏好可能为空，也可以在此修改或删除。</p>
      <p v-if="state.error" role="alert" class="error-text">{{state.error}}</p>
      <button :disabled="state.busy" @click="state.load(1,props.conversationId)">刷新</button>
      <p v-if="!state.busy && !state.items.length && !state.error">暂无长期记忆</p>
      <ul><li v-for="row in state.items" :key="row.id"><button :disabled="state.busy" @click="state.select(row)">{{row.kind==='preference'?(preferenceNames[row.preference_key??'']??row.preference_key??'偏好'):'较早经历'}}：{{row.value??row.text.slice(0,36)}}</button></li></ul>
      <div v-if="state.total>20"><button :disabled="state.busy||state.page===1" @click="state.load(state.page-1,props.conversationId)">上一页</button><span>{{state.page}}</span><button :disabled="state.busy||state.page*20>=state.total" @click="state.load(state.page+1,props.conversationId)">下一页</button></div>
      <article v-if="state.selected">
        <p style="white-space:pre-wrap">{{state.selected.text}}</p>
        <small>来源时间 {{state.selected.source_time}} · {{state.selected.basis==='manual'?'手动修改':state.selected.kind==='preference'?'自动总结':'对话摘要'}}</small>
        <p v-if="state.selected.source_conversation_id"><a :href="'?conversation='+encodeURIComponent(state.selected.source_conversation_id)">查看来源对话</a></p>
        <div v-if="state.selected.kind==='preference'"><label for="memory-value">偏好值</label><input id="memory-value" v-model="state.value" maxlength="80" :disabled="state.busy" /><p><small>语言 zh/en；长度 concise/normal/detailed；格式 prose/bullets/table；时段 morning/afternoon/evening；运动、场馆及其他偏好可直接填写短文本。</small></p><button :disabled="state.busy||!state.value.trim()" @click="state.save()">保存修改</button></div>
        <button :disabled="state.busy" @click="state.forget()">删除这条记忆</button>
        <p><small>删除长期记忆后将不再用于召回，原聊天历史仍保留。</small></p>
      </article>
    </div>
  </section>
</template>
<style scoped>
button{cursor:pointer;max-width:100%;text-align:left}ul{padding-left:16px}li{margin:8px 0}input{width:95%;margin:8px 0}small{line-height:1.6}article{margin-top:12px;padding-top:8px;border-top:1px solid #ddd}
</style>
