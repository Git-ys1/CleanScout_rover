<template>
  <view class="workspace">
    <view class="workspace-rail">
      <view class="workspace-brand"><view class="brand-mark">C</view><view><text class="brand-name">CleanScout</text><text class="brand-caption">机器人工作台</text></view></view>
      <text class="rail-caption">工作空间</text>
      <view class="workspace-links">
        <button v-for="item in links" :key="item.key" :class="['workspace-link', { active: current === item.key }]" @tap="open(item)"><text class="link-symbol">{{ item.symbol }}</text>{{ item.label }}<text v-if="current === item.key" class="active-dot">●</text></button>
      </view>
      <button class="mobile-account" aria-label="我的账号" @tap="open({ url: '/pages/profile/index', tab: true })">我的</button>
      <view class="rail-bottom"><text class="rail-caption">CleanScout · V 线</text><button class="workspace-account" @tap="open({ url: '/pages/profile/index', tab: true })"><view class="account-monogram">{{ (auth.userInfo?.username || 'U').slice(0, 1).toUpperCase() }}</view><view><text>{{ auth.userInfo?.username || '未登录' }}</text><text class="account-role">{{ auth.role === 'admin' ? '管理员' : '普通用户' }}</text></view><text>›</text></button></view>
    </view>
    <view class="workspace-main"><slot /></view>
  </view>
</template>
<script setup>
import { computed, onMounted } from 'vue'
import { onShow } from '@dcloudio/uni-app'
import { useAuthStore } from '../stores/auth.js'
const props = defineProps({ current: String })
const auth = useAuthStore()
const links = computed(() => [
  { key: 'index', label: '设备概况', symbol: '▦', url: '/pages/index/index', tab: true },
  { key: 'navigation', label: '导航工作台', symbol: '⌖', url: '/pages/navigation/index' },
  { key: 'chat', label: '智能助手', symbol: '◌', url: '/pages/chat/index', tab: true },
  { key: 'patrol', label: '巡检记录', symbol: '≡', url: '/pages/patrol/index', tab: true },
  ...(auth.role === 'admin' ? [{ key: 'admin', label: '账号管理', symbol: '♙', url: '/pages/admin/index' }] : []),
])
function open(item) { item.tab ? uni.switchTab({ url: item.url }) : uni.navigateTo({ url: item.url }) }
function hideNativeTabs() {
  // #ifdef H5
  if (['index', 'chat', 'profile'].includes(props.current)) uni.hideTabBar({ animation: false })
  // #endif
}
onMounted(hideNativeTabs); onShow(hideNativeTabs)
</script>
<style scoped>
.workspace{display:flex;height:calc(100vh - var(--window-top,0px));height:calc(100dvh - var(--window-top,0px));min-height:0;background:#f6f8fa;color:#203439;font-family:Inter,"Microsoft YaHei",sans-serif;font-size:14px}
.workspace-rail{width:218px;flex:0 0 218px;background:#fff;border-right:1px solid #e6ebee;padding:28px 16px 16px;box-sizing:border-box;display:flex;flex-direction:column;overflow:auto;gap:24px}
.workspace-brand{display:flex;align-items:center;gap:11px;padding:0 8px}.brand-mark{width:34px;height:34px;background:#16685d;color:white;border-radius:11px;text-align:center;line-height:34px;font-size:24px;font-weight:700}.brand-name{display:block;font-size:19px;font-weight:700;letter-spacing:-.6px}.brand-caption{display:block;margin-top:3px;font-size:10px;color:#84928e;letter-spacing:2px}
.rail-caption{font-size:11px;color:#8b9997;letter-spacing:1px;padding:0 12px}.workspace-links{display:flex;flex-direction:column;gap:6px;margin-top:-12px}.workspace-link{display:flex;align-items:center;gap:12px;background:transparent;border:0;border-radius:8px;margin:0;padding:0 13px;font-size:13px;font-weight:500;line-height:44px;text-align:left;color:#62716f;flex-shrink:0}.workspace-link:after,.workspace-account:after{border:0}.workspace-link:hover{background:#f4f7f6}.workspace-link.active{background:#eaf4ef;color:#196650;font-weight:600}.link-symbol{font-size:22px;width:22px;line-height:1}.active-dot{margin-left:auto;font-size:7px}.rail-bottom{margin-top:auto;display:flex;flex-direction:column;gap:14px;padding-top:24px}.workspace-account{display:flex;align-items:center;gap:10px;border:1px solid #e6ebee;background:white;border-radius:9px;padding:11px 9px;margin:0;text-align:left;font-size:12px;line-height:18px;color:#253f3b}.workspace-account>text:last-child{margin-left:auto;color:#8f9c99}.account-monogram{border-radius:50%;background:#edf3f0;width:32px;height:32px;line-height:32px;text-align:center;font-weight:600}.account-role{display:block;font-size:10px;color:#83938c}.workspace-main{flex:1;min-width:0;min-height:0;overflow:auto}
.workspace :deep(.h5-tabbar-fallback){display:none}
@media(max-width:900px){.workspace{flex-direction:column}.workspace-rail{width:100%;flex:0 0 auto;flex-direction:row;align-items:center;gap:12px;padding:10px 12px;border-right:0;border-bottom:1px solid #e6ebee;overflow:auto}.workspace-brand{padding:0}.brand-name{font-size:16px}.brand-caption,.workspace-rail>.rail-caption,.rail-bottom,.link-symbol,.active-dot{display:none}.workspace-links{flex-direction:row;gap:3px;margin:0}.workspace-link{font-size:12px;line-height:36px;padding:0 10px;white-space:nowrap}.brand-mark{width:28px;height:28px;line-height:28px;font-size:20px}.workspace-main{width:100%}}
@media(max-width:480px){.workspace-brand{display:none}.workspace-links{width:100%;justify-content:space-between}.workspace-link{padding:0 7px}}
.mobile-account{display:none}
@media(max-width:900px){.mobile-account{display:block;flex-shrink:0;margin:0;padding:0 9px;background:#edf4f0;color:#356853;border-radius:7px;font-size:12px;line-height:36px}.mobile-account:after{border:0}.workspace-links{min-width:0;overflow:auto;justify-content:flex-start;flex:1}}
</style>
