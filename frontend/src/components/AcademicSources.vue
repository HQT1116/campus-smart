<script setup lang="ts">
import type {AcademicMetadata} from '../services/academic'
defineProps<{metadata:AcademicMetadata}>()
</script>
<template>
  <section v-if="metadata.sources.length" class="academic-sources" aria-label="论文摘要来源">
    <strong>论文来源 · 依据摘要</strong>
    <article v-for="source in metadata.sources" :key="source.source_id">
      <a :href="source.abs_url" target="_blank" rel="noopener noreferrer">[{{ source.source_id }}] {{ source.title }}</a>
      <small>{{ source.authors.join('、') }} · arXiv v{{ source.version }} · 首次提交 {{ source.published_at.slice(0,10) }}</small>
      <p>{{ source.excerpt }}</p><small v-if="!source.abstract_complete">本次仅获得摘要片段。</small>
    </article>
  </section>
</template>
<style scoped>
.academic-sources{margin-top:12px;border-top:1px solid #dce5ee;padding-top:10px;font-size:13px}article{padding:8px 0}a{color:#1769aa}small{display:block;color:#607080;margin-top:4px}p{margin:6px 0;overflow-wrap:anywhere}
</style>
