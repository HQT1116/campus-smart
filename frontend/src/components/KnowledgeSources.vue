<script setup lang="ts">
import { ref } from 'vue'
import { getKnowledgeChunk, type KnowledgeMetadata, type KnowledgeChunk } from '../services/api'
defineProps<{ metadata:KnowledgeMetadata; completed:boolean }>()
const bodies=ref<Record<string,KnowledgeChunk>>({}), errors=ref<Record<string,string>>({}), busy=ref<Record<string,boolean>>({})
async function load(id:string) {
  if(bodies.value[id] || busy.value[id]) return
  busy.value[id]=true; delete errors.value[id]
  try { bodies.value[id]=await getKnowledgeChunk(id) }
  catch(error) { errors.value[id]=error instanceof Error?error.message:'暂时无法读取资料' }
  finally { busy.value[id]=false }
}
function safeUrl(value:string|null) {
  if(!value) return undefined
  try {const url=new URL(value); return ['http:','https:'].includes(url.protocol)&&!url.username&&!url.password?url.href:undefined} catch{return undefined}
}
</script>
<template>
  <section v-if="metadata.sources.length" class="knowledge-sources" aria-label="回答参考资料">
    <strong>{{ completed?'参考资料':'参考资料 · 回答待确认' }}</strong>
    <details v-for="source in metadata.sources" :key="source.source_id">
      <summary @click="load(source.chunk_id)">[{{ source.source_id }}] {{ source.title }} · 第 {{ source.version }} 版 <small v-if="completed && metadata.cited_source_ids.includes(source.source_id)">已引用</small></summary>
      <p>{{ source.heading_path.join(' / ') }}<span v-if="source.page_start"> · PDF 第 {{ source.page_start }} 页</span><span v-else-if="source.line_start"> · 第 {{ source.line_start }}–{{ source.line_end }} 行</span></p>
      <p>{{ source.excerpt }}</p>
      <p v-if="busy[source.chunk_id]">正在读取原文…</p>
      <p v-if="errors[source.chunk_id]" role="alert">{{ errors[source.chunk_id] }} <button @click="load(source.chunk_id)">重试</button></p>
      <p v-if="bodies[source.chunk_id]?.version_status==='retired'">这是历史版本，当前资料已更新，请重新提问以查询最新规则。</p>
      <pre v-if="bodies[source.chunk_id]">{{ bodies[source.chunk_id].content }}</pre>
      <a v-if="safeUrl(source.source_url)" :href="safeUrl(source.source_url)" target="_blank" rel="noopener noreferrer">打开公开来源</a>
    </details>
  </section>
</template>
<style scoped>
.knowledge-sources{margin-top:12px;padding:12px;border:1px solid #dce5ee;border-radius:10px;font-size:13px;background:#f7fafc}.knowledge-sources details{margin-top:8px}.knowledge-sources summary{cursor:pointer;line-height:1.7}.knowledge-sources p{margin:6px 0}.knowledge-sources pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit}.knowledge-sources small{color:#218369}
</style>
