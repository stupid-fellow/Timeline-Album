<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { ArrowLeft, ArrowRight, Close, Download, FullScreen, RefreshRight } from '@element-plus/icons-vue'
import AuthenticatedImage from './AuthenticatedImage.vue'
import { downloadAuthenticatedFile, prefetchAuthenticatedImage } from '../utils/authenticatedImage'

interface ViewerMediaItem {
  id: number
  original_url: string
  preview_url?: string | null
  thumbnail_url: string
  file_name: string
  file_size?: number
  media_type?: 'image' | 'video'
  stream_url?: string | null
  taken_at?: string | null
}

const props = defineProps<{
  photos: ViewerMediaItem[]
  index: number
  visible: boolean
}>()

const emit = defineEmits<{
  close: []
  'update:index': [value: number]
}>()

const currentMedia = computed(() => props.photos[props.index])
const isCurrentVideo = computed(() => currentMedia.value?.media_type === 'video')
const canPrev = computed(() => props.index > 0)
const canNext = computed(() => props.index < props.photos.length - 1)
const viewerRef = ref<HTMLElement | null>(null)
const videoRef = ref<HTMLVideoElement | null>(null)
const closeButtonRef = ref<{ $el?: HTMLElement } | HTMLElement | null>(null)
let previouslyFocusedElement: HTMLElement | null = null

const viewingOriginal = ref(false)
const imageState = ref<'loading' | 'ready' | 'error'>('ready')
const retryNonce = ref(0)
const downloading = ref(false)
let prefetchController: AbortController | null = null

const hasDistinctPreview = computed(() =>
  Boolean(!isCurrentVideo.value && currentMedia.value?.preview_url && currentMedia.value.preview_url !== currentMedia.value.original_url),
)

const activeImageSrc = computed(() => {
  const media = currentMedia.value
  if (!media || isCurrentVideo.value) return undefined
  const baseUrl = viewingOriginal.value || !media.preview_url ? media.original_url : media.preview_url
  if (!retryNonce.value) return baseUrl
  const sep = baseUrl.includes('?') ? '&' : '?'
  return `${baseUrl}${sep}r=${retryNonce.value}`
})

function formatFileSize(bytes?: number): string {
  if (!bytes || bytes <= 0) return ''
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function stopPrefetch() {
  prefetchController?.abort()
  prefetchController = null
}

function prefetchNeighbors() {
  stopPrefetch()
  if (!props.visible) return
  const candidates = [props.photos[props.index + 1], props.photos[props.index - 1]]
    .filter((item): item is ViewerMediaItem => Boolean(item && item.media_type !== 'video' && item.preview_url))
    .map((item) => item.preview_url as string)
  if (candidates.length === 0) return
  prefetchController = new AbortController()
  const signal = prefetchController.signal
  for (const url of candidates) {
    void prefetchAuthenticatedImage(url, signal)
  }
}

function handleViewOriginal() {
  if (!currentMedia.value || viewingOriginal.value) return
  viewingOriginal.value = true
  retryNonce.value = 0
}

function handleRetryImage() {
  retryNonce.value += 1
}

async function handleDownloadOriginal() {
  const media = currentMedia.value
  if (!media || downloading.value) return
  downloading.value = true
  try {
    await downloadAuthenticatedFile(media.original_url, media.file_name || `media-${media.id}`)
  } catch {
    ElMessage.error('下载原图失败，请稍后重试')
  } finally {
    downloading.value = false
  }
}

function pauseVideo() {
  if (videoRef.value && typeof videoRef.value.pause === 'function') {
    videoRef.value.pause()
  }
}

function prev() {
  if (canPrev.value) {
    pauseVideo()
    emit('update:index', props.index - 1)
  }
}
function next() {
  if (canNext.value) {
    pauseVideo()
    emit('update:index', props.index + 1)
  }
}

function trapTabFocus(e: KeyboardEvent) {
  const controls = Array.from(
    viewerRef.value?.querySelectorAll<HTMLElement>('.viewer-close, .viewer-prev, .viewer-next') ?? [],
  ).filter(control => !control.matches(':disabled, [aria-disabled="true"]'))

  e.preventDefault()
  if (controls.length === 0) return

  const currentIndex = controls.indexOf(document.activeElement as HTMLElement)
  if (currentIndex === -1) {
    controls[e.shiftKey ? controls.length - 1 : 0].focus()
    return
  }

  const offset = e.shiftKey ? -1 : 1
  controls[(currentIndex + offset + controls.length) % controls.length].focus()
}

function handleKeydown(e: KeyboardEvent) {
  if (!props.visible) return
  if (e.key === 'Tab') {
    trapTabFocus(e)
    return
  }
  if (e.key === 'Escape') {
    pauseVideo()
    emit('close')
  }
  if (e.key === 'ArrowLeft' && props.index > 0) prev()
  if (e.key === 'ArrowRight' && props.index < props.photos.length - 1) next()
}

const SWIPE_HORIZONTAL_THRESHOLD = 50
const SWIPE_DOWN_THRESHOLD = 80
const SWIPE_VERTICAL_RATIO = 1.5
let trackedTouchId: number | null = null
let touchStartX = 0
let touchStartY = 0

function handleTouchStart(e: TouchEvent) {
  if (trackedTouchId !== null) return
  const touch = e.changedTouches[0]
  if (!touch) return
  trackedTouchId = touch.identifier
  touchStartX = touch.clientX
  touchStartY = touch.clientY
}

function handleTouchEnd(e: TouchEvent) {
  let touch: Touch | undefined
  for (let i = 0; i < e.changedTouches.length; i++) {
    if (e.changedTouches[i].identifier === trackedTouchId) {
      touch = e.changedTouches[i]
      break
    }
  }
  trackedTouchId = null
  if (!touch || !props.visible || e.touches.length > 0) return

  const dx = touch.clientX - touchStartX
  const dy = touch.clientY - touchStartY

  if (dy > SWIPE_DOWN_THRESHOLD && Math.abs(dy) > Math.abs(dx) * SWIPE_VERTICAL_RATIO) {
    pauseVideo()
    emit('close')
    return
  }

  if (Math.abs(dx) < SWIPE_HORIZONTAL_THRESHOLD || Math.abs(dx) <= Math.abs(dy)) return
  if (dx < 0) {
    next()
  } else {
    prev()
  }
}

function focusCloseButton() {
  nextTick(() => {
    const target = closeButtonRef.value
    const element = target instanceof HTMLElement ? target : target?.$el
    element?.focus()
  })
}

function rememberFocusAndOpen() {
  previouslyFocusedElement = document.activeElement instanceof HTMLElement
    ? document.activeElement
    : null
  focusCloseButton()
}

function restoreFocus() {
  if (previouslyFocusedElement?.isConnected) previouslyFocusedElement.focus()
  previouslyFocusedElement = null
}

let savedBodyOverflow: string | null = null

function lockBodyScroll() {
  savedBodyOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
}

function restoreBodyScroll() {
  if (savedBodyOverflow !== null) {
    document.body.style.overflow = savedBodyOverflow
    savedBodyOverflow = null
  }
}

function formatTakenAt(raw?: string | null): string {
  if (!raw) return ''
  const d = new Date(raw)
  if (Number.isNaN(d.getTime())) return raw
  return d.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

watch(() => props.index, () => {
  pauseVideo()
  viewingOriginal.value = false
  retryNonce.value = 0
  prefetchNeighbors()
})

watch(() => props.visible, (visible, wasVisible) => {
  if (visible && !wasVisible) {
    viewingOriginal.value = false
    retryNonce.value = 0
    rememberFocusAndOpen()
    lockBodyScroll()
    prefetchNeighbors()
  }
  if (!visible && wasVisible) {
    stopPrefetch()
    pauseVideo()
    restoreFocus()
    restoreBodyScroll()
  }
})

onMounted(() => {
  document.addEventListener('keydown', handleKeydown)
  if (props.visible) {
    rememberFocusAndOpen()
    lockBodyScroll()
    prefetchNeighbors()
  }
})
onUnmounted(() => {
  stopPrefetch()
  pauseVideo()
  document.removeEventListener('keydown', handleKeydown)
  restoreFocus()
  restoreBodyScroll()
})
</script>

<template>
  <div
    v-if="visible"
    ref="viewerRef"
    class="photo-viewer"
    role="dialog"
    aria-modal="true"
    aria-label="照片查看器"
    @click.self="emit('close')"
    @touchstart.passive="handleTouchStart"
    @touchend.passive="handleTouchEnd"
  >
    <el-button ref="closeButtonRef" class="viewer-close" circle aria-label="关闭照片查看器" @click="emit('close')">
      <el-icon><Close /></el-icon>
    </el-button>
    <el-button class="viewer-prev" circle aria-label="上一张照片" @click="prev" :disabled="!canPrev">
      <el-icon><ArrowLeft /></el-icon>
    </el-button>
    <div class="viewer-content">
      <video
        v-if="isCurrentVideo && currentMedia"
        ref="videoRef"
        class="viewer-video"
        :src="currentMedia.stream_url || currentMedia.original_url"
        controls
        playsinline
        preload="metadata"
      ></video>
      <div v-else class="viewer-stage">
        <AuthenticatedImage
          :src="activeImageSrc"
          :alt="currentMedia?.file_name || `照片 ${index + 1}`"
          class="viewer-img"
          :class="{ 'viewer-img--hidden': imageState === 'loading' || imageState === 'error' }"
          @state-change="imageState = $event"
        />
        <div v-if="imageState === 'loading'" class="viewer-status-overlay" role="status" aria-live="polite">
          <span class="viewer-spinner" aria-hidden="true"></span>
          <span>{{ viewingOriginal ? '正在加载原图...' : '正在加载高清图...' }}</span>
        </div>
        <div v-else-if="imageState === 'error'" class="viewer-status-overlay viewer-status-overlay--error">
          <span>图片加载失败</span>
          <button type="button" class="viewer-action-btn" data-testid="viewer-retry-btn" @click="handleRetryImage">
            <el-icon><RefreshRight /></el-icon>
            <span>重新加载</span>
          </button>
        </div>
      </div>

      <div v-if="currentMedia" class="viewer-footer">
        <div v-if="currentMedia.file_name || currentMedia.taken_at" class="viewer-caption">
          <span>{{ currentMedia.file_name }}</span>
          <span v-if="currentMedia.taken_at"> · {{ formatTakenAt(currentMedia.taken_at) }}</span>
          <span>（{{ index + 1 }} / {{ photos.length }}）</span>
        </div>
        <div class="viewer-toolbar">
          <button
            v-if="hasDistinctPreview && !viewingOriginal"
            type="button"
            class="viewer-action-btn"
            data-testid="viewer-original-btn"
            @click="handleViewOriginal"
          >
            <el-icon><FullScreen /></el-icon>
            <span>查看原图<template v-if="formatFileSize(currentMedia.file_size)">（{{ formatFileSize(currentMedia.file_size) }}）</template></span>
          </button>
          <span v-else-if="hasDistinctPreview && viewingOriginal" class="viewer-origin-tag">
            已显示原图
          </span>
          <button
            type="button"
            class="viewer-action-btn viewer-action-btn--primary"
            data-testid="viewer-download-btn"
            :disabled="downloading"
            @click="handleDownloadOriginal"
          >
            <el-icon><Download /></el-icon>
            <span>{{ downloading ? '下载中...' : (isCurrentVideo ? '下载原视频' : '下载原图') }}</span>
          </button>
        </div>
      </div>
    </div>
    <el-button class="viewer-next" circle aria-label="下一张照片" @click="next" :disabled="!canNext">
      <el-icon><ArrowRight /></el-icon>
    </el-button>
  </div>
</template>

<style scoped>
.photo-viewer {
  position: fixed;
  inset: 0;
  z-index: 2000;
  background: rgba(12, 12, 11, 0.92);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px 64px;
}

.viewer-content {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  max-width: 90vw;
  max-height: 88vh;
  gap: 12px;
}

.viewer-stage {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  min-width: min(320px, 80vw);
  min-height: 220px;
}

.viewer-content :deep(img),
.viewer-video {
  max-width: 86vw;
  max-height: 76vh;
  object-fit: contain;
  border-radius: var(--radius-sm);
  background: #000;
  transition: opacity 0.2s ease;
}

.viewer-content :deep(.viewer-img--hidden) {
  opacity: 0;
}

.viewer-status-overlay {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: rgba(244, 242, 236, 0.88);
  font-size: 13px;
  pointer-events: none;
}

.viewer-status-overlay--error {
  pointer-events: auto;
}

.viewer-spinner {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  border: 2.5px solid rgba(244, 242, 236, 0.22);
  border-top-color: rgba(244, 242, 236, 0.92);
  animation: viewerSpin 0.8s linear infinite;
}

@keyframes viewerSpin {
  to { transform: rotate(360deg); }
}

.viewer-footer {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  max-width: 86vw;
}

.viewer-caption {
  color: rgba(244, 242, 236, 0.84);
  font-size: var(--text-xs);
  text-align: center;
  max-width: 80vw;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.viewer-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 10px;
}

.viewer-action-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 14px;
  border-radius: 999px;
  border: 1px solid rgba(255, 255, 255, 0.24);
  background: rgba(255, 255, 255, 0.1);
  color: #f4f2ec;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  backdrop-filter: blur(8px);
  transition: background-color 0.15s, border-color 0.15s, opacity 0.15s;
}

.viewer-action-btn:hover:not(:disabled) {
  background: rgba(255, 255, 255, 0.2);
  border-color: rgba(255, 255, 255, 0.42);
}

.viewer-action-btn--primary {
  background: rgba(45, 90, 61, 0.88);
  border-color: rgba(134, 203, 159, 0.45);
}

.viewer-action-btn--primary:hover:not(:disabled) {
  background: rgba(45, 90, 61, 1);
}

.viewer-action-btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.viewer-origin-tag {
  padding: 5px 12px;
  border-radius: 999px;
  background: rgba(45, 90, 61, 0.35);
  border: 1px solid rgba(134, 203, 159, 0.35);
  color: #d7f3e0;
  font-size: 12px;
}

.viewer-close {
  position: fixed;
  top: 20px;
  right: 20px;
  z-index: 2001;
}

.viewer-prev {
  position: fixed;
  left: 16px;
  top: 50%;
  transform: translateY(-50%);
  z-index: 2001;
}

.viewer-next {
  position: fixed;
  right: 16px;
  top: 50%;
  transform: translateY(-50%);
  z-index: 2001;
}
</style>
