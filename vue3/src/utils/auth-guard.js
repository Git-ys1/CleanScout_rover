import { useAuthStore } from '../stores/auth.js'

const LOGIN_PAGE_URL = '/pages/auth/login'
const HOME_PAGE_URL = '/pages/index/index'
const CHAT_PAGE_URL = '/pages/chat/index'
const PROFILE_PAGE_URL = '/pages/profile/index'
const PATROL_PAGE_URL = '/pages/patrol/index'
const TAB_BAR_PAGES = new Set([HOME_PAGE_URL, CHAT_PAGE_URL, PATROL_PAGE_URL, PROFILE_PAGE_URL])

function jump(url) {
  if (TAB_BAR_PAGES.has(url)) {
    uni.switchTab({ url })
    return
  }

  uni.reLaunch({ url })
}

export async function ensureLoggedIn({ redirect = true, next = '' } = {}) {
  const authStore = useAuthStore()
  const restored = await authStore.restoreSession()

  if (restored && authStore.isLoggedIn) {
    return true
  }

  if (redirect) {
    uni.showToast({
      title: '请先登录',
      icon: 'none',
    })

    setTimeout(() => {
      jump(['patrol','record'].includes(next) ? LOGIN_PAGE_URL + '?next='+next : LOGIN_PAGE_URL)
    }, 120)
  }

  return false
}

export async function ensureAdmin() {
  const isLoggedIn = await ensureLoggedIn()

  if (!isLoggedIn) {
    return false
  }

  const authStore = useAuthStore()

  if (authStore.role === 'admin') {
    return true
  }

  uni.showToast({
    title: '当前账号没有管理员权限',
    icon: 'none',
  })

  setTimeout(() => {
    jump(HOME_PAGE_URL)
  }, 120)

  return false
}

export async function redirectIfLoggedIn(next) {
  const authStore = useAuthStore()
  const restored = await authStore.restoreSession()

  if (restored && authStore.isLoggedIn) {
    goAfterLogin(next)
    return true
  }

  return false
}

export function goAfterLogin(next) {
  // #ifdef H5
  if (next === 'record') return jump('/pages/record/index')
  // #endif
  jump(next === 'patrol' ? PATROL_PAGE_URL : HOME_PAGE_URL)
}
