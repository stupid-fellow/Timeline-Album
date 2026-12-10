<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { ArrowLeft, ArrowRight, Close } from '@element-plus/icons-vue'
import AuthenticatedImage from './AuthenticatedImage.vue'

interface ViewerMediaItem {
  id: number
  original_url: string
  thumbnail_url: string
  file_name: string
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
})

watch(() => props.visible, (visible, wasVisible) => {
  if (visible && !wasVisible) {
    rememberFocusAndOpen()
    lockBodyScroll()
  }
  if (!visible && wasVisible) {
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
  }
})
onUnmounted(() => {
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
      <AuthenticatedImage
        v-else
        :src="currentMedia?.original_url"
        :alt="currentMedia?.file_name || `照片 ${index + 1}`"
      />
      <div v-if="currentMedia && (currentMedia.file_name || currentMedia.taken_at)" class="viewer-caption">
        <span>{{ currentMedia.file_name }}</span>
        <span v-if="currentMedia.taken_at"> · {{ formatTakenAt(currentMedia.taken_at) }}</span>
        <span>（{{ index + 1 }} / {{ photos.length }}）</span>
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

.viewer-content :deep(img),
.viewer-video {
  max-width: 86vw;
  max-height: 80vh;
  object-fit: contain;
  border-radius: var(--radius-sm);
  background: #000;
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
