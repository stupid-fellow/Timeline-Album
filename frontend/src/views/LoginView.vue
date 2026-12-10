<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { getSetupStatus } from '../api/auth'
import { ElMessage } from 'element-plus'
import TypewriterText from '../components/TypewriterText.vue'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

const checkingStatus = ref(true)
const needsSetup = ref(false)

onMounted(async () => {
  try {
    const { data } = await getSetupStatus()
    needsSetup.value = Boolean(data.needs_setup)
    if (needsSetup.value) {
      document.title = '初次安装 · 时光相册'
      if (route.path !== '/setup') {
        void router.replace('/setup')
      }
    } else if (route.path === '/setup') {
      void router.replace('/login')
    }
  } catch {
    needsSetup.value = false
  } finally {
    checkingStatus.value = false
  }
})

// 登录页彩蛋：果园路坐标。点击在高德地图中打开同名图钉
// （uri.amap.com marker 协议，GCJ-02 坐标；移动端 callnative=1 可唤起 App）
const HOME_MARKER = {
  lng: 118.273211,
  lat: 32.098298,
  name: '果园路',
}
const HOME_AMAP_URL =
  `https://uri.amap.com/marker?position=${HOME_MARKER.lng},${HOME_MARKER.lat}` +
  `&name=${encodeURIComponent(HOME_MARKER.name)}&src=footprint&coordinate=gaofen&callnative=1`

const loginForm = ref({ username: '', password: '' })
const setupForm = ref({ username: '', password: '', confirmPassword: '' })
const loading = ref(false)

async function handleLogin() {
  if (!loginForm.value.username || !loginForm.value.password) {
    ElMessage.warning('请填写用户名和密码')
    return
  }
  loading.value = true
  try {
    await auth.login(loginForm.value.username, loginForm.value.password)
  } catch {
    // error handled by interceptor
  } finally {
    loading.value = false
  }
}

async function handleSetup() {
  const username = setupForm.value.username.trim()
  const password = setupForm.value.password
  if (!username || !password) {
    ElMessage.warning('请填写用户名和密码')
    return
  }
  if (username.length < 3 || username.length > 50) {
    ElMessage.warning('用户名长度需在 3–50 个字符之间')
    return
  }
  if (password.length < 6) {
    ElMessage.warning('密码长度至少 6 位')
    return
  }
  if (password !== setupForm.value.confirmPassword) {
    ElMessage.warning('两次输入的密码不一致')
    return
  }
  loading.value = true
  try {
    await auth.setup(username, password)
    ElMessage.success('账户初始化完成，欢迎使用时光相册')
  } catch {
    // error handled by interceptor
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="login-page">
    <!-- 品牌区承载页面 h1，不能整体 aria-hidden；装饰件各自 aria-hidden -->
    <div class="login-map-field">
      <svg class="field-contour" viewBox="0 0 600 900" preserveAspectRatio="xMidYMid slice">
        <path d="M-20 720 C 120 660, 200 760, 340 700 S 560 620, 660 680" />
        <path d="M-20 640 C 100 590, 220 670, 360 610 S 560 540, 660 590" />
        <path d="M-20 560 C 90 520, 240 590, 380 530 S 560 460, 660 500" />
        <path d="M-20 480 C 80 450, 260 510, 400 450 S 570 380, 660 410" />
        <path d="M-20 400 C 70 380, 280 430, 420 380 S 580 310, 660 330" />
        <path d="M-20 320 C 60 310, 300 350, 440 310 S 590 250, 660 260" />
        <path d="M-20 240 C 50 240, 320 270, 460 240 S 600 190, 660 200" />
      </svg>
      <span class="field-route" aria-hidden="true"></span>
      <span class="field-marker" aria-hidden="true"></span>
      <a
        class="field-coordinate"
        :href="HOME_AMAP_URL"
        target="_blank"
        rel="noopener noreferrer"
        title="在高德地图中查看：全椒县 · 果园路"
      >32.0983 N · 118.2732 E</a>

      <div class="brand-block">
        <p class="brand-kicker">私人时光档案</p>
        <h1 class="brand-title">
          <TypewriterText text="时光相册" />
        </h1>
        <p class="brand-subtitle">登录后以时间为主轴回看你的照片、视频与足迹</p>
      </div>
    </div>

    <main class="login-shell">
      <section class="login-panel" :aria-label="needsSetup ? '初次安装账户初始化' : '私人账户登录'">
        <div v-if="checkingStatus" class="status-checking" aria-live="polite">正在检查系统状态...</div>

        <!-- 初次安装：一次性设置管理员账户与密码 -->
        <template v-else-if="needsSetup">
          <div class="panel-heading">
            <span class="setup-pill">初次安装引导</span>
            <h2 class="panel-title">设置管理员账户</h2>
            <p class="panel-desc">
              欢迎首次启动时光相册。请设置专属用户名与登录密码，完成后将自动关闭账户创建入口，仅限本人登录。
            </p>
          </div>

          <form
            id="setup-panel"
            class="login-form"
            data-testid="setup-form"
            @submit.prevent="handleSetup"
          >
            <div class="form-group">
              <label class="form-label" for="setup-username">用户名</label>
              <input
                id="setup-username"
                v-model="setupForm.username"
                name="username"
                type="text"
                class="form-input"
                placeholder="3–50 位字母、数字或下划线"
                autocomplete="username"
              />
            </div>
            <div class="form-group">
              <label class="form-label" for="setup-password">登录密码</label>
              <input
                id="setup-password"
                v-model="setupForm.password"
                name="password"
                type="password"
                class="form-input"
                placeholder="至少 6 位"
                autocomplete="new-password"
              />
            </div>
            <div class="form-group">
              <label class="form-label" for="setup-password-confirm">确认密码</label>
              <input
                id="setup-password-confirm"
                v-model="setupForm.confirmPassword"
                name="password-confirm"
                type="password"
                class="form-input"
                placeholder="再次输入密码"
                autocomplete="new-password"
              />
            </div>
            <button type="submit" class="submit-btn" :disabled="loading">
              <span v-if="loading" class="btn-loading" aria-hidden="true"></span>
              <span v-if="loading" class="visually-hidden">正在初始化账户</span>
              <span v-else>完成设置并进入相册</span>
            </button>
          </form>
        </template>

        <!-- 常规启动：仅提供登录（已取消公开注册） -->
        <template v-else>
          <div class="panel-heading">
            <h2 class="panel-title">登录</h2>
            <p class="panel-desc">请使用你的私人时光相册账号登录。</p>
          </div>

          <form
            id="login-panel"
            class="login-form"
            data-testid="login-form"
            @submit.prevent="handleLogin"
          >
            <div class="form-group">
              <label class="form-label" for="login-username">用户名</label>
              <input
                id="login-username"
                v-model="loginForm.username"
                name="username"
                type="text"
                class="form-input"
                placeholder="请输入用户名"
                autocomplete="username"
              />
            </div>
            <div class="form-group">
              <label class="form-label" for="login-password">密码</label>
              <input
                id="login-password"
                v-model="loginForm.password"
                name="password"
                type="password"
                class="form-input"
                placeholder="请输入密码"
                autocomplete="current-password"
              />
            </div>
            <button type="submit" class="submit-btn" :disabled="loading">
              <span v-if="loading" class="btn-loading" aria-hidden="true"></span>
              <span v-if="loading" class="visually-hidden">正在登录</span>
              <span v-else>登录</span>
            </button>
          </form>
        </template>
      </section>
    </main>
  </div>
</template>

<style scoped>
.login-page {
  min-height: 100dvh;
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 520px);
  background: var(--color-canvas);
}

/* ========== 左侧品牌区：等高线地图纹样 ========== */
.login-map-field {
  position: relative;
  overflow: hidden;
  background:
    radial-gradient(90% 80% at 30% 20%, color-mix(in srgb, var(--color-primary) 10%, transparent) 0%, transparent 60%),
    color-mix(in srgb, var(--color-primary-soft) 40%, var(--color-canvas));
}

.field-contour {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
}

.field-contour path {
  fill: none;
  stroke: color-mix(in srgb, var(--color-primary) 24%, transparent);
  stroke-width: 1.6;
}

.field-route {
  position: absolute;
  left: 12%;
  top: 18%;
  width: 1px;
  height: 46%;
  background: linear-gradient(to bottom, transparent, color-mix(in srgb, var(--color-primary) 40%, transparent) 15% 85%, transparent);
}

.field-marker {
  position: absolute;
  left: 12%;
  top: 18%;
  width: 11px;
  height: 11px;
  transform: translate(-50%, -50%) rotate(45deg);
  background: var(--color-accent);
  box-shadow: 0 0 0 4px color-mix(in srgb, var(--color-accent) 22%, transparent);
}

.field-coordinate {
  position: absolute;
  left: calc(12% + 20px);
  top: 18%;
  transform: translateY(-50%);
  font-size: var(--text-xs);
  letter-spacing: 0.14em;
  color: var(--color-ink-muted);
  text-decoration: none;
  transition: color var(--dur-fast) var(--ease-out);
}

.field-coordinate:hover {
  color: var(--color-accent);
}

.brand-block {
  position: absolute;
  left: clamp(32px, 12vw, 22%);
  top: 50%;
  transform: translateY(-46%);
}

.brand-kicker {
  font-size: var(--text-xs);
  font-weight: var(--fw-semibold);
  letter-spacing: 0.22em;
  color: var(--color-accent);
  margin-bottom: var(--space-md);
}

.brand-title {
  font-family: var(--font-serif);
  font-size: var(--text-3xl);
  line-height: var(--lh-3xl);
  font-weight: var(--fw-bold);
  letter-spacing: 0.06em;
  color: var(--color-ink);
}

.brand-subtitle {
  margin-top: var(--space-md);
  font-size: var(--text-base);
  color: var(--color-ink-secondary);
}

/* ========== 右侧表单区 ========== */
.login-shell {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--space-2xl) var(--space-xl);
  background: var(--color-canvas);
}

.login-panel {
  width: min(100%, 400px);
  padding: var(--space-xl);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-lg);
  background: var(--color-surface);
  box-shadow: var(--shadow-card);
}

.login-tabs {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 4px;
  padding: 4px;
  margin-bottom: var(--space-xl);
  border-radius: 999px;
  background: var(--color-surface-muted);
}

.tab-btn {
  height: 40px;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--color-ink-muted);
  font-size: var(--text-base);
  font-weight: var(--fw-medium);
  cursor: pointer;
  transition: color var(--dur-base) var(--ease-out), background-color var(--dur-base) var(--ease-out), box-shadow var(--dur-base) var(--ease-out);
}

.tab-btn:hover {
  color: var(--color-ink);
}

.tab-btn.active {
  background: var(--color-surface);
  color: var(--color-primary);
  font-weight: var(--fw-semibold);
  box-shadow: var(--shadow-soft);
}

.login-form {
  display: flex;
  flex-direction: column;
  gap: var(--space-lg);
}

.form-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.form-label {
  font-size: var(--text-sm);
  font-weight: var(--fw-medium);
  color: var(--color-ink-secondary);
}

/* .form-input 的字段面/双环/自动填充在 main.css 全局定义，这里只管布局 */

.submit-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 48px;
  margin-top: var(--space-sm);
  border: 0;
  border-radius: 999px;
  background: var(--color-primary);
  color: var(--color-on-primary);
  font-size: var(--text-md);
  font-weight: var(--fw-semibold);
  letter-spacing: 0.2em;
  cursor: pointer;
  transition: background-color var(--dur-base) var(--ease-out), box-shadow var(--dur-base) var(--ease-out), transform var(--dur-fast) var(--ease-out);
}

.submit-btn:hover:not(:disabled) {
  background: var(--color-primary-hover);
  box-shadow: var(--shadow-primary);
  transform: translateY(-1px);
}

.submit-btn:disabled {
  opacity: 0.6;
  cursor: wait;
}

.btn-loading {
  width: 16px;
  height: 16px;
  border: 2px solid color-mix(in srgb, var(--color-on-primary) 40%, transparent);
  border-top-color: var(--color-on-primary);
  border-radius: 999px;
  animation: btnSpin var(--dur-spin) linear infinite;
}

@keyframes btnSpin {
  to { transform: rotate(360deg); }
}


/* ========== 响应式：≤900px 品牌区从整屏左栏变为顶部品牌带，表单卡片上叠 ========== */
@media (max-width: 900px) {
  .login-page {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto 1fr;
  }

  .login-map-field {
    display: flex;
    align-items: flex-end;
    min-height: clamp(232px, 36dvh, 340px);
    /* 底部留白给卡片上叠；顶部容纳「标记 + 坐标」角标 */
    padding: calc(52px + env(safe-area-inset-top)) var(--space-lg) 84px;
  }

  /* PC 的竖向路线在窄屏放不下，只保留「标记 + 坐标」作为品牌带角标 */
  .field-route {
    display: none;
  }

  .field-marker {
    left: var(--space-lg);
    top: calc(28px + env(safe-area-inset-top));
  }

  .field-coordinate {
    left: calc(var(--space-lg) + 14px);
    top: calc(28px + env(safe-area-inset-top));
    padding: 10px 0; /* 触控高度撑到 38px，视觉位置不变 */
    letter-spacing: 0.12em;
  }

  .brand-block {
    position: static;
    transform: none;
  }

  .brand-kicker {
    margin-bottom: var(--space-sm);
  }

  .brand-title {
    font-size: var(--text-2xl);
    line-height: var(--lh-2xl);
    letter-spacing: 0.04em;
  }

  .brand-subtitle {
    margin-top: var(--space-sm);
    font-size: var(--text-sm);
  }

  .login-shell {
    position: relative;
    z-index: 1; /* 卡片压在品牌带之上 */
    min-height: 0;
    align-items: flex-start;
    margin-top: -52px;
    padding: 0 var(--space-md) calc(var(--space-xl) + env(safe-area-inset-bottom));
    background: transparent; /* 自带底色会盖住被上叠的那段品牌带 */
  }

  .login-panel {
    padding: var(--space-lg);
    border-radius: var(--radius-md);
    box-shadow: var(--shadow-card);
  }

  .form-input {
    height: 48px;
  }
}

.status-checking {
  padding: var(--space-xl) 0;
  text-align: center;
  font-size: var(--text-sm);
  color: var(--color-ink-muted);
}

.panel-heading {
  margin-bottom: var(--space-lg);
}

.setup-pill {
  display: inline-block;
  margin-bottom: var(--space-sm);
  padding: 4px 12px;
  border-radius: 999px;
  background: var(--color-primary-soft);
  color: var(--color-primary);
  font-size: var(--text-xs);
  font-weight: var(--fw-semibold);
  letter-spacing: 0.08em;
}

.panel-title {
  margin: 0;
  font-family: var(--font-serif);
  font-size: var(--text-xl);
  color: var(--color-ink);
}

.panel-desc {
  margin: var(--space-xs) 0 0;
  font-size: var(--text-sm);
  line-height: 1.6;
  color: var(--color-ink-secondary);
}
</style>
