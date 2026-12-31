<template><view class="message-content"><view v-for="(block, index) in blocks" :key="index" :class="['message-block', block.type]"><text v-if="block.type === 'code'" class="code-language">{{ block.language || '代码' }}</text><text selectable>{{ block.text }}</text></view></view></template>
<script setup>
import { computed } from 'vue'
const props = defineProps({ content: { type: String, default: '' } })
// Render text nodes only. Never interpret model-generated HTML or execute embedded markup.
const blocks = computed(() => {
  const result = []; let code = false, language = '', lines = []
  const flush = () => { if (lines.length) result.push({ type: code ? 'code' : 'paragraph', text: lines.join('\n'), language }); lines = [] }
  for (const line of props.content.split('\n')) {
    if (line.startsWith('```')) { flush(); code = !code; language = code ? line.slice(3).trim() : ''; continue }
    if (!code && /^#{1,4} /.test(line)) { flush(); result.push({ type: 'heading', text: line.replace(/^#{1,4} /, '') }); continue }
    if (!code && !line.trim()) { flush(); continue }
    lines.push(line)
  }
  flush(); return result
})
</script>
<style scoped>
.message-content{font-size:14px;line-height:1.85;overflow-wrap:anywhere;white-space:pre-wrap;user-select:text}.message-block+.message-block{margin-top:12px}.heading{font-weight:650;color:#203b36;font-size:15px}.code{background:#f3f5f6;border:1px solid #e2e7e8;border-radius:8px;padding:12px 15px;font-family:Consolas,monospace;font-size:12px;overflow:auto}.code-language{display:block;color:#7a8985;font-family:inherit;font-size:10px;margin-bottom:8px}
</style>
