<template>
  <!-- #ifdef H5 -->
  <view class="choice">
    <slot />
    <select :aria-label="label" :disabled="!options.length" :value="index" @change="emit('choose', Number($event.target.value))">
      <option v-for="(item, i) in options" :key="item" :value="i">{{ item }}</option>
    </select>
  </view>
  <!-- #endif -->
  <!-- #ifndef H5 -->
  <picker :range="options" :value="index" :disabled="!options.length" @change="emit('choose', Number($event.detail.value))">
    <slot />
  </picker>
  <!-- #endif -->
</template>

<script setup>
defineProps({ label:String, options:Array, index:Number })
const emit = defineEmits(['choose'])
</script>

<style scoped>
.choice { position:relative; border-radius:6px }
.choice:focus-within { outline:2px solid #217588; outline-offset:3px }
select { position:absolute; inset:0; width:100%; height:100%; opacity:0; cursor:pointer; font-size:16px }
</style>
