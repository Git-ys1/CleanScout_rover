<template>
  <WorkbenchShell current="admin">
  <view class="admin-page v-page">
    <view class="header-card">
      <text class="header-kicker">后台管理</text>
      <text class="header-title">账号与系统管理</text>
      <text class="header-desc">管理账号、系统开关与设备接入状态。</text>
    </view>

    <view class="overview-grid">
      <view class="overview-card v-card">
        <text class="overview-value">{{ users.length }}</text>
        <text class="overview-label">用户</text>
      </view>
      <view class="overview-card v-card">
        <StatusBadge :value="systemConfig.appEnabled ? 'enabled' : 'disabled'" />
        <text class="overview-label">软件状态</text>
      </view>
      <view class="overview-card v-card">
        <StatusBadge :value="rosStatus.edgeRelayConnected ? 'online' : 'offline'" />
        <text class="overview-label">边缘中继</text>
      </view>
    </view>

    <view class="section-switcher">
      <button
        v-for="section in sections"
        :key="section.value"
        class="section-button v-pressable"
        :class="{ active: activeSection === section.value }"
        @tap="adminStore.setActiveSection(section.value)"
      >
        {{ section.label }}
      </button>
    </view>

    <view v-if="activeSection === 'users'" class="panel-card v-card user-panel">
      <view class="user-panel-heading"><view><text class="panel-title">用户与访问权限</text><text class="panel-description">管理成员账号、角色和登录状态。</text></view><button class="primary-button" @tap="openEditor()">＋ 创建用户</button></view>
      <view class="user-search"><input v-model="search" class="field search-field" placeholder="搜索用户名" /><text>{{ filteredUsers.length }} 个账号</text><button class="inline-button" :disabled="loadingStates.users" @tap="reloadUsers">刷新列表</button></view>
      <text v-if="notice" class="admin-notice" role="status">{{ notice }}</text>
      <text v-if="pageError" class="admin-error" role="alert">{{ pageError }}</text>
      <view class="user-table-head"><text>账号</text><text>角色</text><text>状态</text><text>操作</text></view>
      <view class="user-table-row" v-for="user in pagedUsers" :key="user.id" :data-username="user.username">
        <view class="user-identity"><view class="user-avatar">{{ user.username.slice(0, 1).toUpperCase() }}</view><view><text class="user-name">{{ user.username }}<text v-if="user.id === auth.userInfo?.id" class="self-tag">你</text></text><text class="user-time">{{ formatDate(user.createdAt).slice(0,10) }}</text></view></view>
        <text :class="['role-pill', user.role]">{{ user.role === 'admin' ? '管理员' : '普通用户' }}</text>
        <text :class="['state-label', { muted: !user.isEnabled }]">● {{ user.isEnabled ? '已启用' : '已停用' }}</text>
        <view class="row-actions"><button class="inline-button" @tap="openEditor(user)">编辑</button><button class="inline-button" :disabled="user.id === auth.userInfo?.id || loadingStates.mutateUser" @tap="toggleUserEnabled(user)">{{ user.isEnabled ? '停用' : '启用' }}</button><button class="inline-button danger" :disabled="user.id === auth.userInfo?.id || loadingStates.mutateUser" @tap="openDelete(user)">删除</button></view>
      </view>
      <view v-if="!filteredUsers.length" class="users-empty">{{ loadingStates.users ? '正在加载账号…' : '没有匹配的账号' }}</view>
      <view class="user-pagination"><text>第 {{ page }} / {{ pageCount }} 页</text><button class="inline-button" :disabled="page <= 1" @tap="page--">上一页</button><button class="inline-button" :disabled="page >= pageCount" @tap="page++">下一页</button></view>
    </view>

    <view v-if="activeSection === 'system'" class="panel-card v-card">
      <text class="panel-title">系统开关</text>
      <label class="switch-row">
        <text class="switch-label">允许新用户注册</text>
        <switch :checked="systemConfig.registrationEnabled" color="#205375" @change="handleRegistrationChange" />
      </label>
      <label class="switch-row">
        <text class="switch-label">软件总开关</text>
        <switch :checked="systemConfig.appEnabled" color="#205375" @change="handleAppEnabledChange" />
      </label>
      <label class="switch-row">
        <text class="switch-label">OpenClaw 接入软开关</text>
        <switch :checked="systemConfig.openclawEnabled" color="#205375" @change="handleOpenClawToggle" />
      </label>
      <textarea
        v-model="systemConfig.maintenanceMessage"
        class="maintenance-input"
        maxlength="120"
        placeholder="维护提示语，普通用户在维护模式下会看到这里的文本"
      />
      <button class="primary-button v-pressable" :loading="loadingStates.saveSystemConfig" @tap="saveSystemConfig">
        保存系统配置
      </button>
    </view>

    <view v-if="activeSection === 'gateway'" class="panel-card v-card">
      <text class="panel-title">接入状态</text>

      <view class="sub-panel">
        <text class="sub-panel-title">OpenClaw 接入状态</text>
        <view class="status-grid">
          <view class="status-item">
            <text class="status-label">当前链路</text>
            <StatusBadge :value="openclawStatus.activeTransport" />
          </view>
          <view class="status-item">
            <text class="status-label">链路状态</text>
            <StatusBadge :value="openclawStatus.status" />
          </view>
          <view class="status-item">
            <text class="status-label">接口模式</text>
            <StatusBadge :value="openclawStatus.apiMode" />
          </view>
          <view class="status-item">
            <text class="status-label">目标模型</text>
            <text class="status-value compact">{{ openclawStatus.model }}</text>
          </view>
          <view class="status-item wide">
            <text class="status-label">最近探测</text>
            <text class="status-value compact">{{ formatDate(openclawStatus.lastProbeAt) }}</text>
          </view>
          <view class="status-item wide">
            <text class="status-label">状态说明</text>
            <text class="status-value compact">{{ openclawStatus.message }}</text>
          </view>
        </view>
      </view>

      <view class="sub-panel">
        <text class="sub-panel-title">ROS 接入状态</text>
        <view class="status-grid">
          <view class="status-item">
            <text class="status-label">当前链路</text>
            <StatusBadge :value="rosStatus.transport" />
          </view>
          <view class="status-item">
            <text class="status-label">连接状态</text>
            <StatusBadge :value="rosStatus.connected ? 'connected' : 'disconnected'" />
          </view>
          <view class="status-item">
            <text class="status-label">边缘在线</text>
            <StatusBadge :value="rosStatus.edgeRelayConnected ? 'online' : 'offline'" />
          </view>
          <view class="status-item">
            <text class="status-label">设备 ID</text>
            <text class="status-value compact">{{ rosStatus.edgeDeviceId || '--' }}</text>
          </view>
          <view class="status-item">
            <text class="status-label">最近心跳</text>
            <text class="status-value compact">{{ formatDate(rosStatus.lastHeartbeatAt) }}</text>
          </view>
          <view class="status-item">
            <text class="status-label">最近遥测</text>
            <text class="status-value compact">{{ formatDate(rosStatus.lastTelemetryAt) }}</text>
          </view>
          <view class="status-item">
            <text class="status-label">odom</text>
            <StatusBadge :value="telemetrySummary.odomAvailable ? 'available' : 'missing'" />
          </view>
          <view class="status-item">
            <text class="status-label">imu</text>
            <StatusBadge :value="telemetrySummary.imuAvailable ? 'available' : 'missing'" />
          </view>
          <view class="status-item">
            <text class="status-label">scan</text>
            <StatusBadge :value="telemetrySummary.scanAvailable ? 'available' : 'missing'" />
          </view>
          <view class="status-item">
            <text class="status-label">最近错误</text>
            <text class="status-value compact">{{ rosStatus.lastRelayError || rosStatus.lastError || '--' }}</text>
          </view>
        </view>
      </view>

      <button
        class="primary-button v-pressable"
        :loading="loadingStates.openclawStatus || rosLoadingStates.status || rosLoadingStates.telemetry"
        @tap="refreshGatewayStatus"
      >
        刷新接入状态
      </button>
    </view>
  </view>
    <view v-if="editor" class="account-modal-backdrop" @tap.self="closeEditor">
      <view class="account-modal" role="dialog" :aria-label="editor.kind === 'delete' ? '删除用户' : editor.user ? '编辑用户' : '创建用户'">
        <view class="modal-heading"><text>{{ editor.kind === 'delete' ? '删除用户' : editor.user ? '编辑用户' : '创建用户' }}</text><button @tap="closeEditor" :disabled="saving" aria-label="关闭">×</button></view>
        <template v-if="editor.kind === 'delete'"><text class="modal-description">删除 {{ editor.user.username }} 后，其账号及聊天记录将无法恢复。请输入账号名确认。</text><input v-model="deleteConfirm" class="field" placeholder="输入要删除的用户名" /></template>
        <template v-else>
          <text class="form-label">账号名称</text><input v-model="newUserForm.username" class="field" placeholder="2–40 位用户名" :disabled="!!editor.user" />
          <text class="form-label">{{ editor.user ? '重置密码（留空则保留）' : '初始密码' }}</text><input v-model="newUserForm.password" class="field" password placeholder="至少 6 位密码" />
          <text v-if="editor.user" class="modal-description">修改密码或权限后，旧登录会话失效。</text>
          <text class="form-label">账号角色</text><view class="role-options"><button v-for="role in ['user','admin']" :key="role" :class="{ selected: newUserForm.role === role }" :disabled="editor.user?.id === auth.userInfo?.id" @tap="newUserForm.role = role">{{ role === 'admin' ? '管理员' : '普通用户' }}</button></view>
          <text class="modal-description">{{ newUserForm.role === 'admin' ? '管理员可管理账号、系统开关及已授权的设备功能。' : '普通用户使用查看与聊天功能，无账号管理权限。' }}</text>
          <label class="switch-row"><text>允许登录</text><switch :checked="newUserForm.isEnabled" :disabled="editor.user?.id === auth.userInfo?.id" color="#267457" @change="handleCreateEnabledChange" /></label>
        </template>
        <text v-if="formError" class="admin-error" role="alert">{{ formError }}</text>
        <view class="modal-actions"><button class="inline-button" @tap="closeEditor" :disabled="saving">取消</button><button :class="['primary-button', { 'delete-button': editor.kind === 'delete' }]" :loading="saving" :disabled="saving || (editor.kind === 'delete' && deleteConfirm !== editor.user.username)" @tap="saveEditor">{{ editor.kind === 'delete' ? '确认删除' : '保存账号' }}</button></view>
      </view>
    </view>
  </WorkbenchShell>
</template>

<script setup>
import WorkbenchShell from '../../components/WorkbenchShell.vue'
import { reactive, ref, computed, watch } from 'vue'
import { useAuthStore } from '../../stores/auth.js'
import { storeToRefs } from 'pinia'
import { onShow } from '@dcloudio/uni-app'
import StatusBadge from '../../components/StatusBadge.vue'
import { useAdminStore } from '../../stores/admin.js'
import { useAppStore } from '../../stores/app.js'
import { useRosStore } from '../../stores/ros.js'
import { ensureAdmin } from '../../utils/auth-guard.js'
import { requestUpdateAdminUser } from '../../api/admin.js'

const auth = useAuthStore()
const search = ref(''), page = ref(1), editor = ref(null), formError = ref(''), pageError = ref(''), notice = ref(''), saving = ref(false), deleteConfirm = ref('')
function openEditor(user = null) { editor.value = { user, kind: 'edit' }; formError.value = ''; Object.assign(newUserForm, { username: user?.username || '', password: '', role: user?.role || 'user', isEnabled: user?.isEnabled ?? true }) }
function openDelete(user) { editor.value = { user, kind: 'delete' }; deleteConfirm.value = ''; formError.value = '' }
function closeEditor() { if (saving.value) return; editor.value = null; newUserForm.password = ''; deleteConfirm.value = '' }
async function reloadUsers() { pageError.value = ''; try { await adminStore.loadUsers() } catch (error) { pageError.value = error.message } }
async function saveEditor() {
  if (saving.value || !editor.value) return
  saving.value = true; formError.value = ''
  try {
    const { user, kind } = editor.value
    if (kind === 'delete') {
      if (deleteConfirm.value !== user.username) return
      await adminStore.deleteUser(user.id); notice.value = '账号已删除'
    } else if (user) {
      const payload = { role: newUserForm.role, isEnabled: newUserForm.isEnabled }
      if (newUserForm.password) payload.password = newUserForm.password
      if (user.id === auth.userInfo?.id) {
        if (!payload.password) { editor.value = null; return }
        await requestUpdateAdminUser(user.id, { password: payload.password })
        await auth.logout(false); uni.reLaunch({ url: '/pages/auth/login' }); return
      }
      await adminStore.updateUser(user.id, payload); notice.value = '账号已更新，旧会话已失效'
    } else { await adminStore.createUser({ ...newUserForm }); notice.value = '账号已创建' }
    editor.value = null; newUserForm.password = ''; deleteConfirm.value = ''
  } catch (error) { formError.value = error.message || '保存失败' }
  finally { saving.value = false }
}
const appStore = useAppStore()
const adminStore = useAdminStore()
const rosStore = useRosStore()
const { users, systemConfig, openclawStatus, activeSection, loadingStates } = storeToRefs(adminStore)
const filteredUsers = computed(() => users.value.filter(user => user.username.toLowerCase().includes(search.value.trim().toLowerCase())))
const pageCount = computed(() => Math.max(1, Math.ceil(filteredUsers.value.length / 10)))
const pagedUsers = computed(() => filteredUsers.value.slice((page.value - 1) * 10, page.value * 10))
watch(search, () => { page.value = 1 })
watch(pageCount, value => { page.value = Math.min(page.value, value) })

const {
  status: rosStatus,
  telemetrySummary,
  loadingStates: rosLoadingStates,
} = storeToRefs(rosStore)

const sections = [
  { label: '用户管理', value: 'users' },
  { label: '系统开关', value: 'system' },
  { label: '接入状态', value: 'gateway' },
]

const newUserForm = reactive({
  username: '',
  password: '',
  role: 'user',
  isEnabled: true,
})

onShow(async () => {
  const allowed = await ensureAdmin()

  if (!allowed) {
    return
  }

  appStore.setCurrentTab('admin')

  await Promise.allSettled([
    reloadUsers(),
    adminStore.loadSystemConfig(),
    adminStore.loadOpenClawStatus(),
    rosStore.loadStatus(),
    rosStore.loadTelemetrySummary(),
  ])
})

function handleCreateEnabledChange(event) {
  newUserForm.isEnabled = Boolean(event.detail.value)
}

function handleRegistrationChange(event) {
  systemConfig.value.registrationEnabled = Boolean(event.detail.value)
}

function handleAppEnabledChange(event) {
  systemConfig.value.appEnabled = Boolean(event.detail.value)
}

function handleOpenClawToggle(event) {
  systemConfig.value.openclawEnabled = Boolean(event.detail.value)
}

async function toggleUserEnabled(user) {
  try {
    await adminStore.updateUser(user.id, {
      isEnabled: !user.isEnabled,
    })
    uni.showToast({
      title: user.isEnabled ? '用户已停用' : '用户已启用',
      icon: 'success',
    })
  } catch (error) {
    uni.showToast({
      title: error.message || '更新用户失败',
      icon: 'none',
    })
  }
}

async function saveSystemConfig() {
  try {
    await adminStore.saveSystemConfig(systemConfig.value)
    uni.showToast({
      title: '系统配置已保存',
      icon: 'success',
    })
  } catch (error) {
    uni.showToast({
      title: error.message || '保存系统配置失败',
      icon: 'none',
    })
  }
}

async function refreshGatewayStatus() {
  try {
    await Promise.allSettled([
      adminStore.loadOpenClawStatus(),
      rosStore.loadStatus(),
      rosStore.loadTelemetrySummary(),
    ])
    uni.showToast({
      title: '接入状态已刷新',
      icon: 'success',
    })
  } catch (error) {
    uni.showToast({
      title: error.message || '刷新接入状态失败',
      icon: 'none',
    })
  }
}

function formatDate(value) {
  if (!value) {
    return '--'
  }

  return String(value).replace('T', ' ').slice(0, 19)
}
</script>

<style>
.admin-page {
  min-height: 100vh;
  padding: 28rpx;
  box-sizing: border-box;
}

.header-card {
  padding: 32rpx;
  border-radius: 36rpx;
  background:
    radial-gradient(circle at 94% 8%, rgba(213, 138, 58, 0.18), transparent 26%),
    linear-gradient(135deg, #17384a, #1f5263 62%, #5f98a4);
  box-shadow: var(--v-shadow-float);
}

.header-kicker {
  display: block;
  color: rgba(255, 255, 255, 0.72);
  font-size: 22rpx;
  font-weight: 800;
  letter-spacing: 0.08em;
}

.header-title {
  display: block;
  margin-top: 10rpx;
  font-size: 44rpx;
  font-weight: 900;
  color: #ffffff;
}

.header-desc {
  display: block;
  margin-top: 14rpx;
  font-size: 24rpx;
  line-height: 1.7;
  color: rgba(255, 255, 255, 0.82);
}

.overview-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 18rpx;
  margin-top: 22rpx;
}

.overview-card {
  flex: 1;
  min-width: 190rpx;
  padding: 24rpx;
  box-sizing: border-box;
}

.overview-value {
  display: block;
  color: var(--v-text-main);
  font-size: 34rpx;
  font-weight: 900;
}

.overview-label {
  display: block;
  margin-top: 12rpx;
  color: var(--v-text-muted);
  font-size: 22rpx;
}

.section-switcher {
  position: sticky;
  top: 0;
  z-index: 10;
  display: flex;
  margin: 22rpx -6rpx 0;
  padding: 8rpx 0;
  flex-wrap: wrap;
  background: rgba(237, 243, 246, 0.86);
  backdrop-filter: blur(16rpx);
}

.section-button {
  width: calc(33.3333% - 12rpx);
  margin: 0 6rpx 12rpx;
  border-radius: 999rpx;
  background: rgba(255, 255, 255, 0.78);
  color: var(--v-text-secondary);
  font-weight: 800;
}

.section-button.active {
  background: var(--v-color-primary);
  color: #ffffff;
}

.section-button::after,
.primary-button::after,
.inline-button::after {
  border: none;
}

.panel-card {
  margin-top: 4rpx;
  padding: 28rpx;
}

.panel-title {
  display: block;
  margin-bottom: 18rpx;
  font-size: 32rpx;
  font-weight: 900;
  color: var(--v-text-main);
}

.sub-panel + .sub-panel {
  margin-top: 22rpx;
}

.sub-panel-title {
  display: block;
  margin-bottom: 14rpx;
  font-size: 28rpx;
  font-weight: 900;
  color: var(--v-color-primary);
}

.create-form {
  padding: 24rpx;
  border-radius: 24rpx;
  background: var(--v-bg-panel);
}

.field,
.picker,
.maintenance-input {
  width: 100%;
  margin-bottom: 16rpx;
  padding: 0 24rpx;
  box-sizing: border-box;
  border-radius: 22rpx;
  background: #ffffff;
  color: var(--v-text-main);
  font-size: 28rpx;
}

.field,
.picker {
  height: 88rpx;
  line-height: 88rpx;
}

.picker-value {
  line-height: 88rpx;
}

.switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 10rpx 0 22rpx;
}

.switch-label {
  font-size: 26rpx;
  color: var(--v-text-secondary);
}

.primary-button {
  border-radius: 999rpx;
  background: var(--v-color-primary);
  color: #ffffff;
  font-weight: 800;
}

.user-list {
  margin-top: 18rpx;
}

.user-card {
  margin-top: 16rpx;
  padding: 22rpx;
  border-radius: 24rpx;
  background: #ffffff;
  box-shadow: var(--v-shadow-card);
}

.user-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12rpx;
}

.user-name {
  font-size: 30rpx;
  font-weight: 900;
  color: var(--v-text-main);
}

.user-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 8rpx;
  justify-content: flex-end;
}

.user-time {
  display: block;
  margin-top: 10rpx;
  font-size: 22rpx;
  color: var(--v-text-muted);
}

.user-actions {
  display: flex;
  flex-wrap: wrap;
  margin: 16rpx -8rpx 0;
}

.inline-button {
  width: calc(33.3333% - 16rpx);
  margin: 0 8rpx 14rpx;
  border-radius: 999rpx;
  background: #eef5f7;
  color: var(--v-text-main);
  font-weight: 800;
}

.inline-button.danger {
  background: rgba(200, 93, 74, 0.14);
  color: var(--v-color-danger);
}

.maintenance-input {
  min-height: 180rpx;
  padding-top: 20rpx;
}

.status-grid {
  display: flex;
  flex-wrap: wrap;
  margin: 0 -8rpx;
}

.status-item {
  width: calc(50% - 16rpx);
  margin: 0 8rpx 16rpx;
  padding: 22rpx;
  border-radius: 22rpx;
  background: var(--v-bg-panel);
  box-sizing: border-box;
}

.status-item.wide {
  width: calc(100% - 16rpx);
}

.status-label {
  display: block;
  font-size: 22rpx;
  color: var(--v-text-muted);
}

.status-value {
  display: block;
  margin-top: 10rpx;
  font-size: 30rpx;
  font-weight: 800;
  color: var(--v-text-main);
}

.status-value.compact {
  font-size: 22rpx;
  line-height: 1.6;
}

@media screen and (max-width: 720px) {
  .section-button,
  .inline-button,
  .status-item {
    width: calc(100% - 16rpx);
  }
}

.admin-page{min-height:100%;padding:32px;background:#f6f8fa;box-sizing:border-box;max-width:1280px;margin:auto}.header-card{padding:0;background:none;box-shadow:none;margin-bottom:26px}.header-kicker{font-size:11px;color:#8a9892}.header-title{font-size:27px;font-weight:600;margin-top:10px;color:#263e35}.header-desc{font-size:13px;color:#85948b;margin-top:8px}.overview-grid{gap:14px}.overview-card{padding:18px 22px;border:1px solid #e4eae7;border-radius:10px;box-shadow:none}.overview-value{font-size:25px;font-weight:600}.overview-label{font-size:11px;color:#92a096}.section-switcher{gap:6px;margin:26px 0 18px}.section-button{font-size:13px;line-height:36px;border-radius:7px;padding:0 18px;font-weight:500;background:transparent;color:#7c8e83}.section-button.active{background:#e5f0e9;color:#2a7255}.panel-card{border:1px solid #e3e9e5;border-radius:12px;box-shadow:none;padding:24px;background:white}.panel-title{font-size:17px;font-weight:600;display:block}.panel-description{font-size:12px;display:block;margin-top:6px;color:#91a095}.user-panel-heading{display:flex;justify-content:space-between;align-items:center;gap:16px}.primary-button{margin:0;padding:0 16px;font-size:12px;line-height:36px;border-radius:7px;background:#267457;color:white;font-weight:500}.primary-button:after,.inline-button:after{border:0}.user-search{display:flex;gap:14px;align-items:center;margin:24px 0 15px;font-size:11px;color:#99a69d}.field{box-sizing:border-box;border:1px solid #dce5de;border-radius:7px;padding:10px 12px;min-height:40px;font-size:13px;background:white}.search-field{max-width:280px;flex:1}.user-search>.inline-button{margin-left:auto}.user-table-head,.user-table-row{display:grid;grid-template-columns:minmax(130px,1.5fr) minmax(70px,.8fr) minmax(65px,.7fr) minmax(150px,1fr);align-items:center;gap:14px}.user-table-head{padding:12px 14px;background:#f5f8f6;color:#91a096;font-size:11px;border-radius:6px}.user-table-row{padding:17px 14px;border-bottom:1px solid #edf1ee}.user-identity{display:flex;align-items:center;gap:12px;min-width:0}.user-avatar{width:33px;height:33px;line-height:33px;background:#eef3ef;color:#61806c;border-radius:9px;text-align:center;flex-shrink:0;font-size:13px}.user-name{font-size:13px;font-weight:600;overflow-wrap:anywhere}.user-time{display:block;font-size:10px;color:#9ca99f;margin-top:5px}.self-tag{font-size:9px;font-weight:400;background:#eef4f0;color:#4d8363;padding:2px 5px;margin-left:6px;border-radius:4px}.role-pill{font-size:11px;justify-self:start;border-radius:4px;background:#f0f3f5;color:#6e8089;padding:4px 8px}.role-pill.admin{color:#377b58;background:#eaf4ec}.state-label{font-size:11px;color:#428263}.state-label.muted{color:#9ba6a0}.row-actions{display:flex;gap:6px}.inline-button{margin:0;padding:0 8px;font-size:11px;line-height:28px;background:transparent;color:#557965;border-radius:5px}.inline-button.danger{color:#af6556}.inline-button[disabled]{opacity:.35}.user-pagination{display:flex;justify-content:flex-end;align-items:center;gap:12px;margin-top:18px;font-size:11px;color:#95a299}.users-empty{text-align:center;padding:45px;color:#94a399;font-size:13px}.admin-notice,.admin-error{display:block;font-size:12px;margin:12px 0;line-height:1.8;color:#348464}.admin-error{color:#b25241}.account-modal-backdrop{position:fixed;inset:0;background:#172f2944;backdrop-filter:blur(3px);display:flex;align-items:center;justify-content:center;z-index:1100;padding:20px;box-sizing:border-box}.account-modal{width:450px;max-width:100%;max-height:90vh;overflow:auto;box-sizing:border-box;padding:26px;background:white;border:1px solid #e3e9e5;border-radius:14px;box-shadow:0 16px 80px #163d2c22}.modal-heading{display:flex;justify-content:space-between;align-items:center;font-size:19px;font-weight:600;margin-bottom:18px}.modal-heading button{margin:0;padding:0;width:28px;background:transparent;color:#84988b;font-size:22px;line-height:28px}.modal-heading button:after{border:0}.modal-description{display:block;font-size:12px;line-height:1.8;color:#8c9e91;margin:10px 0 16px}.form-label{display:block;font-size:12px;color:#698573;margin:16px 0 8px}.role-options{display:flex;gap:10px}.role-options button{flex:1;margin:0;border:1px solid #e0e8e2;border-radius:6px;font-size:12px;line-height:36px;background:white;color:#84998b}.role-options button:after{border:0}.role-options .selected{background:#edf6f0;border-color:#8aba9a;color:#387951}.modal-actions{display:flex;gap:12px;justify-content:flex-end;margin-top:24px}.delete-button{background:#b65c4b}.primary-button[disabled]{opacity:.45}.switch-row{font-size:12px;margin-top:18px}.sub-panel-title{font-size:14px}.status-label,.status-value.compact{font-size:12px}.maintenance-input{font-size:13px;padding:14px;border:1px solid #e0e8e2;border-radius:6px}
@media(max-width:750px){.admin-page{padding:20px 12px}.panel-card{padding:16px}.header-title{font-size:24px}.overview-grid{gap:8px}.overview-card{padding:14px}.user-panel-heading{align-items:flex-start}.user-table-head{display:none}.user-table-row{grid-template-columns:minmax(120px,1fr) auto auto;gap:10px;padding:16px 0}.row-actions{grid-column:1/-1;justify-content:flex-end}.user-search{flex-wrap:wrap;gap:8px}.user-panel-heading .primary-button{padding:0 10px;white-space:nowrap}.account-modal{padding:22px}.section-button{padding:0 12px;font-size:12px}}
.section-switcher{background:transparent}.section-button{width:auto;margin:0;flex:0 0 auto}.inline-button{width:auto;flex-shrink:0}.field{height:44px;line-height:24px;margin-bottom:0}.user-search .field{margin-bottom:0}
</style>
