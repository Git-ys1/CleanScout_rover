<template>
  <view class="auth-page">
    <view class="banner-card">
      <view class="login-brand"><view class="login-mark">C</view><text>CleanScout</text></view><text class="banner-eyebrow">机器人工作台</text>
      <text class="banner-title">{{ next === 'patrol' ? '爱丽丝01 · 巡检记录' : '欢迎回来' }}</text>
      <text class="banner-desc">{{ next === 'patrol' ? '登录后即可查看测点温度、记录时间和语音交接。' : '登录工作空间，连接你的设备与任务。' }}</text>
    </view>

    <view class="form-card">
      <text class="field-label">账号</text><input v-model="form.username" class="field" placeholder="请输入用户名" />
      <text class="field-label">密码</text><input v-model="form.password" class="field" password placeholder="请输入密码" @confirm="handleLogin" />

      <button class="submit-button" :loading="submitting" :disabled="submitting" @tap="handleLogin">登录</button>

      <view class="link-row">
        <text class="link-text">还没有账号？</text>
        <text class="link-action" @tap="goRegister">去注册</text>
      </view>
    </view>
  </view>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { onLoad, onShow } from '@dcloudio/uni-app'
import { useAuthStore } from '../../stores/auth.js'
import { redirectIfLoggedIn, goAfterLogin } from '../../utils/auth-guard.js'

const authStore = useAuthStore()
const submitting = ref(false)
const form = reactive({
  username: '',
  password: '',
})

const next = ref('')
onLoad(options => { next.value = ['patrol','record'].includes(options?.next) ? options.next : '' })
onShow(async () => {
  await redirectIfLoggedIn(next.value)
})

async function handleLogin() {
  if (!form.username.trim() || !form.password.trim()) {
    uni.showToast({
      title: '请输入用户名和密码',
      icon: 'none',
    })
    return
  }

  submitting.value = true

  try {
    await authStore.login(form)
    uni.showToast({
      title: '登录成功',
      icon: 'success',
    })
    setTimeout(() => {
      goAfterLogin(next.value)
    }, 160)
  } catch (error) {
    uni.showToast({
      title: error.message || '登录失败',
      icon: 'none',
    })
  } finally {
    submitting.value = false
  }
}

function goRegister() {
  uni.navigateTo({ url: '/pages/auth/register' + (next.value ? '?next='+next.value : '') })
}
</script>

<style scoped>
.auth-page{min-height:100vh;box-sizing:border-box;display:flex;align-items:center;justify-content:center;flex-direction:column;background:#f5f8f6;padding:40px 20px;color:#294234;font-family:Inter,"Microsoft YaHei",sans-serif}.banner-card,.form-card{width:100%;max-width:380px;box-sizing:border-box}.banner-card{text-align:center;padding:0 0 28px}.login-brand{display:flex;gap:10px;align-items:center;justify-content:center;font-size:22px;font-weight:650;letter-spacing:-.7px;margin-bottom:10px}.login-mark{width:36px;height:36px;line-height:36px;border-radius:11px;background:#216c53;color:#fff;font-size:24px}.banner-eyebrow{font-size:11px;letter-spacing:3px;color:#8fa294}.banner-title{display:block;font-size:27px;font-weight:500;margin-top:35px;letter-spacing:-1px}.banner-desc{display:block;margin-top:12px;font-size:13px;color:#8b9d91;line-height:1.8}.form-card{padding:26px 30px 22px;background:#fff;border:1px solid #e1e9e3;border-radius:14px;box-shadow:0 12px 40px #244b3605}.field-label{display:block;margin-bottom:9px;font-size:12px;color:#728b7a}.field{height:44px;padding:0 12px;border:1px solid #dce5df;border-radius:7px;font-size:14px;margin-bottom:22px;background:#fff;box-sizing:border-box}.submit-button{border:0;border-radius:7px;background:#216c53;color:#fff;font-size:14px;line-height:44px;margin:8px 0 18px}.submit-button:after{border:0}.submit-button[disabled]{opacity:.6}.link-row{display:flex;justify-content:center;gap:8px;font-size:11px}.link-text{color:#98a79d}.link-action{color:#367e59;cursor:pointer}@media(max-width:480px){.form-card{padding:24px}.banner-title{margin-top:25px}.auth-page{padding:30px 20px}}
</style>
