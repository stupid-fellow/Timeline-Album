<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Check, Close, Download, Link, RefreshRight, UploadFilled } from '@element-plus/icons-vue'
import {
  cancelWebDavSync,
  getWebDavConfig,
  getWebDavProgress,
  restoreFromWebDav,
  saveWebDavConfig,
  testWebDavConnection,
  triggerWebDavSync,
} from '../api/webdav'
import type { WebDavConfigResponse, WebDavProgressResponse } from '../types'

const INTERVAL_OPTIONS = [
  { value: 15, label: '每 15 分钟' },
  { value: 30, label: '每 30 分钟' },
  { value: 60, label: '每 1 小时' },
  { value: 360, label: '每 6 小时' },
  { value: 1440, label: '每 24 小时' },
  { value: 0, label: '关闭定时（仅变更或手动）' },
]

const loading = ref(false)
const testing = ref(false)
const saving = ref(false)
const syncing = ref(false)
const cancelling = ref(false)
const restoring = ref(false)

const enabled = ref(false)
const serverUrl = ref('')
const username = ref('')
const password = ref('')
const hasPassword = ref(false)
const remotePath = ref('/时光相册')
const autoSyncIntervalMinutes = ref(60)
const syncOnChange = ref(true)
const syncMedia = ref(true)
const syncDelete = ref(false)

const lastSyncAt = ref<string | null>(null)
const lastSyncStatus = ref<string>('idle')
const lastSyncMessage = ref<string>('')
const lastUploadedFiles = ref(0)
const lastSkippedFiles = ref(0)

const liveProgress = ref<WebDavProgressResponse | null>(null)
let pollTimer: ReturnType<typeof setInterval> | null = null
let pollingInFlight = false

const busy = computed(() => testing.value || saving.value || syncing.value || restoring.value)

const statusLabel = computed(() => {
  if (syncing.value || lastSyncStatus.value === 'running') return '同步中'
  if (lastSyncStatus.value === 'success') return '已同步'
  if (lastSyncStatus.value === 'cancelled') return '已停止'
  if (lastSyncStatus.value === 'error') return '同步异常'
  return '尚未同步'
})

const overallPercent = computed(() => {
  const p = liveProgress.value
  if (!p || p.total_files <= 0) return 0
  return Math.min(100, Math.round((p.completed_files / p.total_files) * 100))
})

const currentFilePercent = computed(() => {
  const p = liveProgress.value
  if (!p || p.current_file_size <= 0) return 0
  return Math.min(100, Math.round((p.current_file_sent / p.current_file_size) * 100))
})

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`
}

function stopProgressPolling() {
  if (pollTimer !== null) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

async function pollProgressOnce(notifyOnComplete = true) {
  if (pollingInFlight) return
  pollingInFlight = true
  try {
    const res = await getWebDavProgress()
    const data = res?.data
    if (!data) return
    liveProgress.value = data
    if (data.running) {
      syncing.value = true
      lastSyncStatus.value = 'running'
      return
    }
    const wasSyncing = syncing.value
    syncing.value = false
    cancelling.value = false
    stopProgressPolling()
    lastSyncStatus.value = data.last_sync_status || 'idle'
    lastSyncMessage.value = data.last_sync_message || ''
    lastUploadedFiles.value = data.last_sync_uploaded_files || data.uploaded_files || 0
    lastSkippedFiles.value = data.last_sync_skipped_files || data.skipped_files || 0
    if (data.last_sync_at) lastSyncAt.value = data.last_sync_at
    if (wasSyncing && notifyOnComplete && lastSyncMessage.value) {
      if (lastSyncStatus.value === 'success') {
        ElMessage.success(lastSyncMessage.value)
      } else if (lastSyncStatus.value === 'cancelled') {
        ElMessage.info(lastSyncMessage.value)
      } else if (lastSyncStatus.value === 'error') {
        ElMessage.error(lastSyncMessage.value)
      }
    }
  } catch {
    // 轮询偶发失败忽略，等待下一次轮询
  } finally {
    pollingInFlight = false
  }
}

function startProgressPolling() {
  stopProgressPolling()
  pollTimer = setInterval(() => {
    void pollProgressOnce(true)
  }, 1200)
}

function formatSyncTime(iso: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

function applyResponse(data: Partial<WebDavConfigResponse> | null | undefined) {
  if (!data || typeof data.server_url !== 'string') return
  enabled.value = Boolean(data.enabled)
  serverUrl.value = data.server_url
  username.value = data.username || ''
  hasPassword.value = Boolean(data.has_password)
  remotePath.value = data.remote_path || '/时光相册'
  autoSyncIntervalMinutes.value =
    typeof data.auto_sync_interval_minutes === 'number' ? data.auto_sync_interval_minutes : 60
  syncOnChange.value = data.sync_on_change !== false
  syncMedia.value = data.sync_media !== false
  syncDelete.value = Boolean(data.sync_delete)
  lastSyncAt.value = data.last_sync_at || null
  lastSyncStatus.value = data.last_sync_status || 'idle'
  lastSyncMessage.value = data.last_sync_message || ''
  lastUploadedFiles.value = data.last_sync_uploaded_files || 0
  lastSkippedFiles.value = data.last_sync_skipped_files || 0
}

async function loadConfig() {
  loading.value = true
  try {
    const { data } = await getWebDavConfig()
    applyResponse(data)
    try {
      const progRes = await getWebDavProgress()
      if (progRes?.data?.running) {
        liveProgress.value = progRes.data
        syncing.value = true
        lastSyncStatus.value = 'running'
        startProgressPolling()
      }
    } catch {
      // 忽略进度接口未就绪
    }
  } catch {
    // 保持默认表单状态
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  void loadConfig()
})

onUnmounted(() => {
  stopProgressPolling()
})

function fillJianguoyunPreset() {
  if (!serverUrl.value.trim()) {
    serverUrl.value = 'https://dav.jianguoyun.com/dav/'
  }
  if (!remotePath.value.trim()) {
    remotePath.value = '/时光相册'
  }
}

async function handleTest() {
  if (!serverUrl.value.trim()) {
    ElMessage.warning('请先填写 WebDAV 服务器地址')
    return
  }
  testing.value = true
  try {
    const { data } = await testWebDavConnection({
      server_url: serverUrl.value.trim(),
      username: username.value.trim(),
      password: password.value || undefined,
      remote_path: remotePath.value.trim() || '/时光相册',
    })
    if (data.ok) {
      ElMessage.success(data.message)
    } else {
      ElMessage.error(data.message)
    }
  } catch (err: any) {
    const detail = err?.response?.data?.detail
    ElMessage.error(typeof detail === 'string' ? detail : '测试连接失败，请检查地址与网络')
  } finally {
    testing.value = false
  }
}

async function handleSave() {
  if (enabled.value && !serverUrl.value.trim()) {
    ElMessage.warning('启用自动同步前请先填写 WebDAV 服务器地址')
    return
  }
  saving.value = true
  try {
    const { data } = await saveWebDavConfig({
      enabled: enabled.value,
      server_url: serverUrl.value.trim(),
      username: username.value.trim(),
      password: password.value,
      remote_path: remotePath.value.trim() || '/时光相册',
      auto_sync_interval_minutes: autoSyncIntervalMinutes.value,
      sync_on_change: syncOnChange.value,
      sync_media: syncMedia.value,
      sync_delete: syncDelete.value,
    })
    applyResponse(data)
    password.value = ''
    ElMessage.success('WebDAV 同步配置已保存')
  } catch (err: any) {
    const detail = err?.response?.data?.detail
    ElMessage.error(typeof detail === 'string' ? detail : '保存配置失败，请检查输入')
  } finally {
    saving.value = false
  }
}

async function handleSyncNow() {
  if (!serverUrl.value.trim()) {
    ElMessage.warning('请先填写并保存 WebDAV 配置')
    return
  }
  syncing.value = true
  cancelling.value = false
  lastSyncStatus.value = 'running'
  try {
    const { data } = await triggerWebDavSync({ background: true })
    if (data.status === 'running') {
      lastSyncMessage.value = data.message
      await pollProgressOnce(true)
      if (syncing.value) {
        startProgressPolling()
      }
      return
    }
    syncing.value = false
    lastSyncStatus.value = data.status
    lastSyncMessage.value = data.message
    lastUploadedFiles.value = data.uploaded_files
    lastSkippedFiles.value = data.skipped_files
    if (data.last_sync_at) lastSyncAt.value = data.last_sync_at
    if (data.status === 'success') {
      ElMessage.success(data.message)
    } else {
      ElMessage.error(data.message)
    }
  } catch (err: any) {
    syncing.value = false
    stopProgressPolling()
    const detail = err?.response?.data?.detail
    lastSyncStatus.value = 'error'
    lastSyncMessage.value = typeof detail === 'string' ? detail : '同步失败，请稍后重试'
    ElMessage.error(lastSyncMessage.value)
  }
}

async function handleCancelSync() {
  cancelling.value = true
  try {
    const { data } = await cancelWebDavSync()
    if (data?.message) {
      ElMessage.info(data.message)
    }
    await pollProgressOnce(true)
  } catch {
    ElMessage.error('发送停止同步请求失败')
    cancelling.value = false
  }
}

async function handleRestore() {
  if (!serverUrl.value.trim()) {
    ElMessage.warning('请先填写并保存 WebDAV 配置')
    return
  }
  try {
    await ElMessageBox.confirm(
      '将从 WebDAV 远端备份读取 data/album_snapshot.json 并拉取本地缺失的照片与视频文件（已有记录不会重复导入）。确定开始恢复吗？',
      '从 WebDAV 恢复相册数据',
      { type: 'warning', confirmButtonText: '开始恢复', cancelButtonText: '取消' },
    )
  } catch {
    return
  }

  restoring.value = true
  try {
    const { data } = await restoreFromWebDav()
    if (data.status === 'success') {
      ElMessage.success(data.message)
    } else {
      ElMessage.error(data.message)
    }
  } catch (err: any) {
    const detail = err?.response?.data?.detail
    ElMessage.error(typeof detail === 'string' ? detail : '从 WebDAV 恢复失败')
  } finally {
    restoring.value = false
  }
}
</script>

<template>
  <section id="sec-webdav" class="settings-section webdav-section">
    <div class="webdav-head">
      <div>
        <h3 class="section-title section-title-compact">WebDAV 自动同步</h3>
        <p class="section-intro">
          支持坚果云、Alist / OpenList、Nextcloud、群晖 NAS 等标准 WebDAV，增量同步全部时光轴数据与原图/视频。
        </p>
      </div>
      <label class="enable-switch">
        <input v-model="enabled" type="checkbox" data-testid="webdav-enabled-toggle" :disabled="busy" />
        <span>{{ enabled ? '已开启自动同步' : '未开启' }}</span>
      </label>
    </div>

    <div class="webdav-status-bar" :class="`webdav-status--${lastSyncStatus}`">
      <div class="status-top">
        <span class="status-pill">{{ statusLabel }}</span>
        <span class="status-time">上次同步：{{ formatSyncTime(lastSyncAt) }}</span>
        <span v-if="lastSyncStatus === 'success'" class="status-counts">
          本次上传 {{ lastUploadedFiles }} 项 · 增量跳过 {{ lastSkippedFiles }} 项
        </span>
      </div>
      <div v-if="syncing && liveProgress" class="live-progress-box" data-testid="webdav-live-progress">
        <div class="progress-summary-row">
          <span>
            总进度：{{ liveProgress.completed_files }} / {{ liveProgress.total_files }} 项
            （已上传 {{ liveProgress.uploaded_files }} · 跳过 {{ liveProgress.skipped_files }}<template v-if="liveProgress.failed_files > 0"> · 失败 {{ liveProgress.failed_files }}</template>）
          </span>
          <span class="progress-pct">{{ overallPercent }}%</span>
        </div>
        <div class="progress-track">
          <div class="progress-fill" :style="{ width: `${overallPercent}%` }" />
        </div>
        <div v-if="liveProgress.current_file" class="progress-current">
          <div class="progress-current-row">
            <span class="progress-filename" :title="liveProgress.current_file">
              {{ liveProgress.phase === 'finalizing' ? '正在写入数据快照：' : '当前文件：' }}{{ liveProgress.current_file }}
            </span>
            <span v-if="liveProgress.phase === 'waiting_remote'" class="progress-speed progress-speed--wait">
              已发送 100%（{{ formatBytes(liveProgress.current_file_size) }}），等待远端 WebDAV 确认落盘...
            </span>
            <span v-else-if="liveProgress.current_file_size > 0" class="progress-speed">
              {{ formatBytes(liveProgress.current_file_sent) }} / {{ formatBytes(liveProgress.current_file_size) }}
              （{{ currentFilePercent }}%<template v-if="liveProgress.speed_bps > 0"> · {{ formatBytes(liveProgress.speed_bps) }}/s</template>）
            </span>
          </div>
          <div v-if="liveProgress.current_file_size > 0" class="progress-track progress-track--thin">
            <div class="progress-fill progress-fill--file" :style="{ width: `${currentFilePercent}%` }" />
          </div>
        </div>
      </div>
      <p v-else-if="lastSyncMessage" class="status-msg">{{ lastSyncMessage }}</p>
      <p v-else class="status-msg status-msg--muted">
        远端目录结构：<code>{{ remotePath || '/时光相册' }}/photos/日期_地点/原图与视频</code>、<code>thumbnails/</code>（缩略图）与 <code>data/album_snapshot.json</code>（数据）
      </p>
    </div>

    <div class="webdav-form">
      <div class="form-row-2">
        <div class="form-group">
          <div class="label-row">
            <label class="form-label" for="webdav-url">WebDAV 服务器地址</label>
            <button type="button" class="preset-link" @click="fillJianguoyunPreset">填入坚果云模板</button>
          </div>
          <input
            id="webdav-url"
            v-model="serverUrl"
            type="url"
            class="form-input"
            placeholder="例如：https://dav.jianguoyun.com/dav/ 或 http://nas:5244/dav/"
            :disabled="busy"
          />
        </div>
        <div class="form-group">
          <label class="form-label" for="webdav-remote">远端同步目录</label>
          <input
            id="webdav-remote"
            v-model="remotePath"
            type="text"
            class="form-input"
            placeholder="坚果云如 /时光相册；Alist 如 /网盘名/时光相册"
            :disabled="busy"
          />
          <span class="field-hint">
            Alist / OpenList 请填在已挂载存储路径下（例如 <code>/本地存储/时光相册</code>），勿直接填在 <code>/dav/</code> 虚拟根目录
          </span>
        </div>
      </div>

      <div class="form-row-2">
        <div class="form-group">
          <label class="form-label" for="webdav-user">用户名</label>
          <input
            id="webdav-user"
            v-model="username"
            type="text"
            class="form-input"
            autocomplete="username"
            placeholder="WebDAV 登录账号"
            :disabled="busy"
          />
        </div>
        <div class="form-group">
          <label class="form-label" for="webdav-pass">应用密码 / 密码</label>
          <input
            id="webdav-pass"
            v-model="password"
            type="password"
            class="form-input"
            autocomplete="new-password"
            :placeholder="hasPassword ? '已加密保存，留空则保持原密码不变' : '填写 WebDAV 应用专用密码'"
            :disabled="busy"
          />
        </div>
      </div>

      <div class="form-row-2">
        <div class="form-group">
          <label class="form-label" for="webdav-interval">定时自动同步频率</label>
          <select id="webdav-interval" v-model.number="autoSyncIntervalMinutes" class="form-input" :disabled="busy">
            <option v-for="opt in INTERVAL_OPTIONS" :key="opt.value" :value="opt.value">
              {{ opt.label }}
            </option>
          </select>
        </div>
        <div class="form-group checkboxes-col">
          <label class="check-row">
            <input v-model="syncOnChange" type="checkbox" :disabled="busy" />
            <span>上传照片或修改记录后约 10 秒自动增量同步</span>
          </label>
          <label class="check-row">
            <input v-model="syncMedia" type="checkbox" :disabled="busy" />
            <span>同步照片原图、缩略图与视频文件（流式增量）</span>
          </label>
          <label class="check-row check-row--muted">
            <input v-model="syncDelete" type="checkbox" :disabled="busy" />
            <span>本地删除照片时同步清理远端旧文件（默认关闭防误删）</span>
          </label>
        </div>
      </div>

      <div class="webdav-actions">
        <button
          type="button"
          class="wd-btn wd-btn--outline"
          data-testid="webdav-test-btn"
          :disabled="busy || loading"
          @click="handleTest"
        >
          <el-icon><Link /></el-icon>
          <span>{{ testing ? '测试中...' : '测试连接' }}</span>
        </button>

        <button
          type="button"
          class="wd-btn wd-btn--primary"
          data-testid="webdav-save-btn"
          :disabled="busy || loading"
          @click="handleSave"
        >
          <el-icon><Check /></el-icon>
          <span>{{ saving ? '保存中...' : '保存配置' }}</span>
        </button>

        <button
          type="button"
          class="wd-btn wd-btn--accent"
          data-testid="webdav-sync-btn"
          :disabled="busy || loading"
          @click="handleSyncNow"
        >
          <el-icon><UploadFilled v-if="!syncing" /><RefreshRight v-else /></el-icon>
          <span>{{ syncing ? '同步中...' : '立即同步' }}</span>
        </button>

        <button
          v-if="syncing"
          type="button"
          class="wd-btn wd-btn--danger"
          data-testid="webdav-cancel-btn"
          :disabled="cancelling"
          @click="handleCancelSync"
        >
          <el-icon><Close /></el-icon>
          <span>{{ cancelling ? '正在停止...' : '停止同步' }}</span>
        </button>

        <button
          type="button"
          class="wd-btn wd-btn--ghost"
          data-testid="webdav-restore-btn"
          :disabled="busy || loading"
          @click="handleRestore"
        >
          <el-icon><Download /></el-icon>
          <span>{{ restoring ? '恢复中...' : '从 WebDAV 恢复' }}</span>
        </button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.webdav-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.section-title-compact {
  margin-bottom: 4px;
}

.section-intro {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--color-ink-secondary);
}

.enable-switch {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px 12px;
  border-radius: 999px;
  border: 1px solid var(--color-border-strong);
  background: var(--color-surface-subtle);
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--color-ink);
  cursor: pointer;
}

.webdav-status-bar {
  padding: 12px 14px;
  border-radius: var(--radius-md);
  border: 1px solid var(--color-border);
  background: var(--color-surface-subtle);
  margin-bottom: 16px;
}

.webdav-status--success {
  border-color: rgba(45, 90, 61, 0.35);
  background: rgba(45, 90, 61, 0.06);
}

.webdav-status--error {
  border-color: rgba(185, 28, 28, 0.35);
  background: rgba(254, 226, 226, 0.45);
}

.status-top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  color: var(--color-ink-secondary);
}

.status-pill {
  padding: 2px 9px;
  border-radius: 999px;
  font-weight: 600;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  color: var(--color-ink);
}

.webdav-status--success .status-pill {
  background: var(--color-primary);
  border-color: var(--color-primary);
  color: #fff;
}

.webdav-status--error .status-pill {
  background: var(--color-danger);
  border-color: var(--color-danger);
  color: #fff;
}

.status-msg {
  margin: 6px 0 0;
  font-size: 13px;
  color: var(--color-ink);
  word-break: break-word;
}

.status-msg--muted {
  color: var(--color-ink-muted);
  font-size: 12px;
}

.live-progress-box {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.progress-summary-row,
.progress-current-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: var(--color-ink);
}

.progress-pct {
  font-weight: 600;
  color: var(--color-primary);
}

.progress-track {
  width: 100%;
  height: 7px;
  border-radius: 999px;
  background: rgba(45, 90, 61, 0.12);
  overflow: hidden;
}

.progress-track--thin {
  height: 5px;
  margin-top: 4px;
}

.progress-fill {
  height: 100%;
  border-radius: 999px;
  background: var(--color-primary);
  transition: width 0.25s ease;
}

.progress-fill--file {
  background: #2f7d55;
}

.progress-current {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.progress-filename {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  color: var(--color-ink-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 100%;
}

.progress-speed {
  font-size: 12px;
  color: var(--color-ink-secondary);
  white-space: nowrap;
}

.progress-speed--wait {
  color: #b45309;
  font-weight: 500;
}

.webdav-form {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.form-row-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.form-group {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.form-label {
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--color-ink-secondary);
}

.field-hint {
  font-size: 11px;
  line-height: 1.5;
  color: var(--color-ink-muted);
}

.preset-link {
  border: none;
  background: transparent;
  color: var(--color-primary);
  font-size: 12px;
  cursor: pointer;
  padding: 0;
}

.form-input {
  width: 100%;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  padding: 9px 12px;
  font-size: var(--text-sm);
  background: var(--color-surface);
  color: var(--color-ink);
}

.checkboxes-col {
  justify-content: center;
  gap: 8px;
}

.check-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--color-ink);
  cursor: pointer;
}

.check-row--muted {
  color: var(--color-ink-secondary);
  font-size: 12px;
}

.webdav-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  padding-top: 4px;
}

.wd-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 9px 16px;
  border-radius: 999px;
  font-size: var(--text-sm);
  font-weight: 500;
  cursor: pointer;
  border: 1px solid var(--color-border-strong);
  background: var(--color-surface);
  color: var(--color-ink);
  transition: opacity 0.15s, border-color 0.15s, background-color 0.15s;
}

.wd-btn--primary {
  background: var(--color-primary);
  border-color: var(--color-primary);
  color: var(--color-on-primary);
}

.wd-btn--accent {
  border-color: var(--color-primary);
  color: var(--color-primary);
  background: var(--color-primary-soft);
}

.wd-btn--danger {
  border-color: rgba(185, 28, 28, 0.5);
  color: var(--color-danger);
  background: rgba(254, 226, 226, 0.45);
}

.wd-btn--ghost {
  color: var(--color-ink-secondary);
}

.wd-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

@media (max-width: 720px) {
  .form-row-2 {
    grid-template-columns: 1fr;
  }
}
</style>
