<template><LocalAgentChat v-if="localAgent" /><LegacyChat v-else /></template>
<script setup>
import LocalAgentChat from '../../components/LocalAgentChat.vue'
import LegacyChat from './LegacyChat.vue'
const localAgent = import.meta.env.VITE_AGENT_LOCAL === 'true'
</script>
