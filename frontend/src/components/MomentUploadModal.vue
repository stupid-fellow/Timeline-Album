<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Close, Location, Picture, Search, UploadFilled, VideoCamera } from '@element-plus/icons-vue'
import {
  createMoment,
  deleteMomentMedia,
  inspectExif,
  reverseGeocode,
  updateMoment,
  uploadMomentMedia,
} from '../api/moments'
import { searchPoi } from '../api/amap'
import { gcj02ToWgs84 } from '../utils/coords'
import MomentRouteMap from './MomentRouteMap.vue'
import AuthenticatedImage from './AuthenticatedImage.vue'
import type { AmapPoi, Moment, Photo, RecentLocation } from '../types'

interface PendingMediaItem {
  key: string
  file: File
  kind: 'image' | 'video'
  previewUrl: string | null
  progress: number
  status: 'pending' | 'uploading' | 'done' | 'failed'
  error?: string
}

const IMAGE_EXTS = new Set(['jpg', 'jpeg', 'png', 'gif', 'webp', 'heic', 'heif'])
const VIDEO_EXTS = new Set(['mp4', 'mov', 'webm', 'm4v'])

const props = withDefaults(
  defineProps<{
    visible: boolean
    editingMoment?: Moment | null
    recentLocations: RecentLocation[]
    amapConfigured: boolean
    maxImageSize?: number
    maxVideoSize?: number
  }>(),
  {
    editingMoment: null,
    maxImageSize: 0,
    maxVideoSize: 0,
  },
)

const emit = defineEmits<{
  close: []
  saved: []
}>()

const fileInputRef = ref<HTMLInputElement | null>(null)
const isDragging = ref(false)
const submitting = ref(false)
const inspectingExif = ref(false)
const exifHint = ref('')
const createdMomentId = ref<number | null>(null)
const existingModified = ref(false)
const exifAlreadyApplied = ref(false)
const userTouchedLocation = ref(false)

const happenedAtLocal = ref('')
const locationName = ref('')
const address = ref('')
const city = ref('')
const province = ref('')
const latitude = ref<number | null>(null)
const longitude = ref<number | null>(null)
const note = ref('')

const pendingFiles = ref<PendingMediaItem[]>([])
const existingPhotos = ref<Photo[]>([])
const showMapPicker = ref(false)

const poiKeyword = ref('')
const poiResults = ref<AmapPoi[]>([])
const poiLoading = ref(false)

const isEditing = computed(() => Boolean(props.editingMoment))
const hasFailedUploads = computed(() => pendingFiles.value.some((f) => f.status === 'failed'))
const hasOnlyVideos = computed(
  () =>
    pendingFiles.value.length > 0 &&
    pendingFiles.value.every((f) => f.kind === 'video') &&
    existingPhotos.value.length === 0,
)
const pickedCoords = computed(() =>
  latitude.value != null && longitude.value != null
    ? { latitude: latitude.value, longitude: longitude.value }
    : null,
)

function toLocalDatetimeInput(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function formatFileSize(bytes: number): string {
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}

function revokeAllPreviews() {
  for (const item of pendingFiles.value) {
    if (item.previewUrl) URL.revokeObjectURL(item.previewUrl)
  }
}

function resetForm() {
  revokeAllPreviews()
  pendingFiles.value = []
  createdMomentId.value = null
  existingModified.value = false
  exifAlreadyApplied.value = false
  userTouchedLocation.value = false
  exifHint.value = ''
  showMapPicker.value = false
  poiKeyword.value = ''
  poiResults.value = []

  if (props.editingMoment) {
    const m = props.editingMoment
    const dt = new Date(m.happened_at)
    happenedAtLocal.value = Number.isNaN(dt.getTime()) ? toLocalDatetimeInput(new Date()) : toLocalDatetimeInput(dt)
    locationName.value = m.location_name || ''
    address.value = m.address || ''
    city.value = m.city || ''
    province.value = m.province || ''
    latitude.value = m.latitude
    longitude.value = m.longitude
    note.value = m.note || ''
    existingPhotos.value = m.photos.slice()
  } else {
    happenedAtLocal.value = toLocalDatetimeInput(new Date())
    locationName.value = ''
    address.value = ''
    city.value = ''
    province.value = ''
    latitude.value = null
    longitude.value = null
    note.value = ''
    existingPhotos.value = []
  }
}

watch(
  () => [props.visible, props.editingMoment],
  ([vis]) => {
    if (vis) resetForm()
  },
  { immediate: true },
)

onUnmounted(revokeAllPreviews)

function classifyFile(file: File): 'image' | 'video' | null {
  const ext = file.name.includes('.') ? file.name.split('.').pop()!.toLowerCase() : ''
  if (IMAGE_EXTS.has(ext) || file.type.startsWith('image/')) return 'image'
  if (VIDEO_EXTS.has(ext) || file.type.startsWith('video/')) return 'video'
  return null
}

async function handleSelectedFiles(fileList: FileList | File[]) {
  const incoming = Array.from(fileList)
  let firstNewImage: File | null = null

  for (const file of incoming) {
    const kind = classifyFile(file)
    if (!kind) {
      ElMessage.warning(`不支持的文件类型：${file.name}`)
      continue
    }
    const maxBytes = kind === 'video' ? props.maxVideoSize : props.maxImageSize
    if (maxBytes > 0 && file.size > maxBytes) {
      ElMessage.warning(`${file.name} 超过大小上限（${formatFileSize(maxBytes)}）`)
      continue
    }
    // 仅为小图片创建本地预览 URL，绝不对 2GB 视频创建内存预览
    const previewUrl = kind === 'image' && typeof URL.createObjectURL === 'function'
      ? URL.createObjectURL(file)
      : null
    pendingFiles.value.push({
      key: `${file.name}-${file.size}-${Date.now()}-${Math.random()}`,
      file,
      kind,
      previewUrl,
      progress: 0,
      status: 'pending',
    })
    if (kind === 'image' && !firstNewImage) {
      firstNewImage = file
    }
  }

  // 仅对图片执行轻量 EXIF 预检；视频绝不调用 inspectExif（避免 2GB 重复上传）
  if (!isEditing.value && !exifAlreadyApplied.value && firstNewImage) {
    inspectingExif.value = true
    try {
      const { data } = await inspectExif(firstNewImage)
      exifAlreadyApplied.value = true
      const filled: string[] = []
      if (data.taken_at) {
        const dt = new Date(data.taken_at)
        if (!Number.isNaN(dt.getTime())) {
          happenedAtLocal.value = toLocalDatetimeInput(dt)
          filled.push('拍摄时间')
        }
      }
      if (!userTouchedLocation.value && data.latitude != null && data.longitude != null) {
        latitude.value = data.latitude
        longitude.value = data.longitude
        if (data.geocode) {
          locationName.value = data.geocode.location_name
          address.value = data.geocode.address
          city.value = data.geocode.city
          province.value = data.geocode.province
          filled.push('地点')
        } else {
          filled.push('坐标')
        }
      }
      if (filled.length > 0) {
        exifHint.value = `已从照片 EXIF 自动识别：${filled.join('、')}（可随时手动修改）`
      } else {
        exifHint.value = '所选照片未包含 EXIF 拍摄时间或 GPS 定位（微信/社交软件转发图通常会被抹除），可在下方搜地点或在地图上点选。'
      }
    } catch {
      // EXIF 识别失败不阻断上传
    } finally {
      inspectingExif.value = false
    }
  } else if (!isEditing.value && hasOnlyVideos.value && !exifHint.value) {
    exifHint.value = '大视频将直传落盘并在服务端自动补充内嵌拍摄时间与定位，不会重复上传。'
  }
}

function onFileChange(e: Event) {
  const input = e.target as HTMLInputElement
  if (input.files && input.files.length > 0) {
    void handleSelectedFiles(input.files)
    input.value = ''
  }
}

function onDrop(e: DragEvent) {
  isDragging.value = false
  if (e.dataTransfer?.files?.length) {
    void handleSelectedFiles(e.dataTransfer.files)
  }
}

function removePendingFile(index: number) {
  const [removed] = pendingFiles.value.splice(index, 1)
  if (removed?.previewUrl) URL.revokeObjectURL(removed.previewUrl)
}

async function removeExistingPhoto(photo: Photo) {
  if (!props.editingMoment) return
  try {
    await deleteMomentMedia(props.editingMoment.id, photo.id)
    existingPhotos.value = existingPhotos.value.filter((p) => p.id !== photo.id)
    existingModified.value = true
    ElMessage.success('已删除该媒体')
  } catch {
    ElMessage.error('删除媒体失败')
  }
}

function handleClose() {
  if (submitting.value) return
  if (existingModified.value || createdMomentId.value !== null) {
    emit('saved')
  }
  emit('close')
}

function applyRecentLocation(loc: RecentLocation) {
  userTouchedLocation.value = true
  locationName.value = loc.location_name
  address.value = loc.address
  city.value = loc.city
  province.value = loc.province
  latitude.value = loc.latitude
  longitude.value = loc.longitude
}

async function runPoiSearch() {
  if (!poiKeyword.value.trim()) return
  poiLoading.value = true
  try {
    const { data } = await searchPoi(poiKeyword.value.trim())
    poiResults.value = data
  } catch {
    ElMessage.error('地点搜索失败，请检查高德配置或手动填写')
  } finally {
    poiLoading.value = false
  }
}

function pickPoi(poi: AmapPoi) {
  userTouchedLocation.value = true
  const coords =
    poi.coord_system === 'wgs84' || !props.amapConfigured
      ? { latitude: Number(poi.location.lat.toFixed(6)), longitude: Number(poi.location.lng.toFixed(6)) }
      : gcj02ToWgs84(poi.location.lat, poi.location.lng)
  locationName.value = poi.name
  address.value = poi.address || poi.name
  city.value = poi.cityname || ''
  province.value = poi.pname || ''
  latitude.value = coords.latitude
  longitude.value = coords.longitude
  poiResults.value = []
  poiKeyword.value = ''
}

async function onMapPick(coords: { latitude: number; longitude: number }) {
  userTouchedLocation.value = true
  latitude.value = coords.latitude
  longitude.value = coords.longitude
  try {
    const { data } = await reverseGeocode(coords.latitude, coords.longitude)
    if (data && latitude.value === coords.latitude && longitude.value === coords.longitude) {
      locationName.value = data.location_name
      address.value = data.address
      city.value = data.city
      province.value = data.province
    }
  } catch {
    // 反查失败时保留已点选的坐标，允许手填地点名
  }
}

function clearCoords() {
  userTouchedLocation.value = true
  latitude.value = null
  longitude.value = null
}

async function handleSubmit() {
  if (submitting.value) return
  if (
    pendingFiles.value.length === 0 &&
    existingPhotos.value.length === 0 &&
    !locationName.value.trim() &&
    !note.value.trim()
  ) {
    ElMessage.warning('请至少选择照片/视频，或填写地点与备注')
    return
  }

  submitting.value = true
  try {
    const dt = happenedAtLocal.value ? new Date(happenedAtLocal.value) : new Date()
    const isoTime = Number.isNaN(dt.getTime()) ? new Date().toISOString() : dt.toISOString()
    let targetMomentId = isEditing.value ? props.editingMoment!.id : createdMomentId.value

    if (isEditing.value && targetMomentId != null) {
      await updateMoment(targetMomentId, {
        happened_at: isoTime,
        location_name: locationName.value.trim(),
        address: address.value.trim(),
        city: city.value.trim(),
        province: province.value.trim(),
        latitude: latitude.value,
        longitude: longitude.value,
        clear_coordinates: latitude.value == null && longitude.value == null,
        note: note.value.trim() || null,
      })
    } else if (targetMomentId == null) {
      const { data } = await createMoment({
        happened_at: isoTime,
        location_name: locationName.value.trim(),
        address: address.value.trim(),
        city: city.value.trim(),
        province: province.value.trim(),
        latitude: latitude.value,
        longitude: longitude.value,
        note: note.value.trim() || null,
      })
      targetMomentId = data.id
      createdMomentId.value = data.id
    }

    const toUpload = pendingFiles.value.filter((f) => f.status === 'pending' || f.status === 'failed')
    let failedCount = 0
    for (let i = 0; i < toUpload.length; i++) {
      const item = toUpload[i]
      item.status = 'uploading'
      item.error = undefined
      item.progress = 0
      const shouldAutoFill =
        !isEditing.value &&
        item.kind === 'video' &&
        !userTouchedLocation.value &&
        latitude.value == null &&
        !locationName.value.trim()
      try {
        await uploadMomentMedia(targetMomentId, item.file, {
          autoFillMoment: shouldAutoFill,
          onProgress: (p) => {
            item.progress = p
          },
        })
        item.status = 'done'
        item.progress = 100
      } catch (err: any) {
        item.status = 'failed'
        item.error = err?.response?.data?.detail || '上传失败，可点击下方重试'
        failedCount += 1
      }
    }

    if (failedCount > 0) {
      ElMessage.error(`有 ${failedCount} 个文件上传失败，点击“重试失败文件”继续`)
      return
    }

    ElMessage.success(isEditing.value ? '已更新时光节点' : '已发布到时光主轴')
    emit('saved')
    emit('close')
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.detail || '保存失败，请稍后重试')
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div v-if="visible" class="modal-backdrop" role="dialog" aria-modal="true" :aria-label="isEditing ? '编辑时光节点' : '上传记录到时光轴'" @click.self="handleClose">
    <div class="modal-card">
      <header class="modal-header">
        <div>
          <p class="modal-kicker">{{ isEditing ? '编辑节点' : '新增节点' }}</p>
          <h2 class="modal-title">{{ isEditing ? '修改时间、地点与媒体' : '上传照片 / 视频到时光主轴' }}</h2>
        </div>
        <button type="button" class="modal-close" aria-label="关闭弹窗" :disabled="submitting" @click="handleClose">
          <el-icon><Close /></el-icon>
        </button>
      </header>

      <div class="modal-body">
        <!-- 文件拖拽上传区 -->
        <div
          class="drop-zone"
          :class="{ 'drop-zone--dragging': isDragging }"
          @dragover.prevent="isDragging = true"
          @dragleave.prevent="isDragging = false"
          @drop.prevent="onDrop"
          @click="fileInputRef?.click()"
        >
          <input
            ref="fileInputRef"
            data-testid="media-file-input"
            type="file"
            multiple
            accept="image/jpeg,image/png,image/gif,image/webp,image/heic,image/heif,.heic,.heif,video/mp4,video/quicktime,video/webm,.m4v"
            class="sr-input"
            @change="onFileChange"
          />
          <el-icon class="drop-icon"><UploadFilled /></el-icon>
          <p class="drop-title">点击选择或拖拽照片、视频到这里</p>
          <p class="drop-sub">
            <template v-if="maxImageSize <= 0 && maxVideoSize <= 0">
              支持 JPG / PNG / GIF / WebP 照片与 MP4 / MOV / WebM 视频 · 不限单文件大小
            </template>
            <template v-else>
              图片{{ maxImageSize > 0 ? `单文件 ≤ ${formatFileSize(maxImageSize)}` : '不限大小' }} · 视频（MP4 / MOV / WebM）{{ maxVideoSize > 0 ? `单文件 ≤ ${formatFileSize(maxVideoSize)}` : '不限大小' }}
            </template>
          </p>
        </div>

        <p v-if="inspectingExif" class="exif-hint">正在解析照片 EXIF 时间与地点...</p>
        <p v-else-if="exifHint" class="exif-hint">{{ exifHint }}</p>

        <!-- 编辑态已有媒体 -->
        <div v-if="existingPhotos.length > 0" class="media-list-section">
          <div class="section-label">已上传媒体（{{ existingPhotos.length }}）</div>
          <div class="existing-grid">
            <div v-for="p in existingPhotos" :key="p.id" class="existing-thumb">
              <AuthenticatedImage v-if="p.has_thumbnail && p.thumbnail_url" :src="p.thumbnail_url" :alt="p.file_name" />
              <div v-else class="video-mini-badge">
                <el-icon><VideoCamera /></el-icon>
                <span>{{ p.file_name }}</span>
              </div>
              <button type="button" class="thumb-remove" aria-label="删除媒体" @click="removeExistingPhoto(p)">×</button>
            </div>
          </div>
        </div>

        <!-- 待上传文件队列 -->
        <ul v-if="pendingFiles.length > 0" class="pending-list">
          <li v-for="(item, idx) in pendingFiles" :key="item.key" class="pending-item">
            <img v-if="item.previewUrl" :src="item.previewUrl" :alt="item.file.name" class="pending-thumb" />
            <div v-else class="pending-thumb pending-thumb--icon">
              <el-icon v-if="item.kind === 'video'"><VideoCamera /></el-icon>
              <el-icon v-else><Picture /></el-icon>
            </div>
            <div class="pending-meta">
              <div class="pending-name">{{ item.file.name }}</div>
              <div class="pending-sub">
                <span>{{ item.kind === 'video' ? '视频' : '图片' }} · {{ formatFileSize(item.file.size) }}</span>
                <span v-if="item.status === 'uploading'" class="status-uploading">上传中 {{ item.progress }}%</span>
                <span v-else-if="item.status === 'done'" class="status-done">已完成</span>
                <span v-else-if="item.status === 'failed'" class="status-failed">{{ item.error || '上传失败' }}</span>
              </div>
              <div v-if="item.status === 'uploading'" class="progress-bar">
                <div class="progress-fill" :style="{ width: `${item.progress}%` }"></div>
              </div>
            </div>
            <button
              v-if="item.status !== 'done'"
              type="button"
              class="pending-remove"
              :disabled="submitting"
              @click="removePendingFile(idx)"
            >移除</button>
          </li>
        </ul>

        <!-- 时间与地点表单 -->
        <div class="form-grid">
          <label class="field">
            <span class="field-label">时间节点</span>
            <input v-model="happenedAtLocal" type="datetime-local" class="field-input" />
          </label>

          <label class="field">
            <span class="field-label">地点名称</span>
            <input
              v-model="locationName"
              data-testid="location-name-input"
              type="text"
              class="field-input"
              placeholder="例如：杭州 · 西湖断桥 / 家里阳台"
              @input="userTouchedLocation = true"
            />
          </label>
        </div>

        <label class="field">
          <span class="field-label">详细地址（可选）</span>
          <input
            v-model="address"
            type="text"
            class="field-input"
            placeholder="街道、景点或补充说明"
            @input="userTouchedLocation = true"
          />
        </label>

        <!-- 最近常用地点快捷点选 -->
        <div v-if="recentLocations.length > 0" class="quick-locations">
          <span class="quick-label">常用地点：</span>
          <button
            v-for="loc in recentLocations.slice(0, 6)"
            :key="`${loc.location_name}-${loc.address}`"
            type="button"
            class="quick-chip"
            @click="applyRecentLocation(loc)"
          >
            {{ loc.location_name }}
          </button>
        </div>

        <!-- 坐标定位行（高德搜索 + 地图点选） -->
        <div class="coords-row">
          <div class="coords-info">
            <el-icon><Location /></el-icon>
            <span v-if="latitude != null && longitude != null">
              已标记坐标：{{ latitude.toFixed(4) }}, {{ longitude.toFixed(4) }}
            </span>
            <span v-else>未标记地图坐标（仍可在纯时间轴显示）</span>
          </div>
          <div class="coords-actions">
            <button type="button" class="link-btn" @click="showMapPicker = !showMapPicker">
              {{ showMapPicker ? '收起选点地图' : '在地图上点选' }}
            </button>
            <button v-if="latitude != null" type="button" class="link-btn link-btn--danger" @click="clearCoords">
              清除坐标
            </button>
          </div>
        </div>

        <div class="poi-search-row">
          <input
            v-model="poiKeyword"
            data-testid="poi-search-input"
            type="text"
            class="field-input"
            :placeholder="amapConfigured ? '搜索高德地点关键词自动获取坐标与地址...' : '搜索地点关键词自动获取坐标与中文地址（如：杭州西湖、故宫）...'"
            @keydown.enter.prevent="runPoiSearch"
          />
          <button type="button" class="poi-btn" :disabled="poiLoading" @click="runPoiSearch">
            <el-icon><Search /></el-icon>
            <span>{{ poiLoading ? '搜索中' : '搜索地点' }}</span>
          </button>
        </div>
        <ul v-if="poiResults.length > 0" class="poi-results">
          <li v-for="(poi, i) in poiResults" :key="i">
            <button type="button" class="poi-item" @click="pickPoi(poi)">
              <strong>{{ poi.name }}</strong>
              <span>{{ poi.pname }}{{ poi.cityname }} · {{ poi.address }}</span>
            </button>
          </li>
        </ul>

        <div v-if="showMapPicker" class="picker-map-box">
          <MomentRouteMap
            :moments="[]"
            :active-moment-id="null"
            :picker-mode="true"
            :picked-coords="pickedCoords"
            @pick-coords="onMapPick"
          />
        </div>

        <label class="field">
          <span class="field-label">随笔备注（可选）</span>
          <textarea
            v-model="note"
            rows="2"
            class="field-input field-textarea"
            placeholder="记下这一刻的心情或故事..."
          ></textarea>
        </label>
      </div>

      <footer class="modal-footer">
        <button type="button" class="btn-secondary" :disabled="submitting" @click="handleClose">取消</button>
        <button
          type="button"
          class="btn-primary"
          data-testid="submit-moment-btn"
          :disabled="submitting"
          @click="handleSubmit"
        >
          {{
            submitting
              ? '上传保存中...'
              : hasFailedUploads
                ? '重试失败文件'
                : isEditing
                  ? '保存修改'
                  : '发布到时间轴'
          }}
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 1500;
  background: rgba(16, 18, 17, 0.56);
  backdrop-filter: blur(4px);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
}

.modal-card {
  width: 100%;
  max-width: 660px;
  max-height: 90vh;
  display: flex;
  flex-direction: column;
  background: var(--color-surface-raised);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-elevated);
  overflow: hidden;
}

.modal-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  padding: 20px 24px 14px;
  border-bottom: 1px solid var(--color-border);
}

.modal-kicker {
  font-size: var(--text-xs);
  color: var(--color-accent);
  font-weight: var(--fw-semibold);
  letter-spacing: 0.14em;
}

.modal-title {
  margin-top: 2px;
  font-size: var(--text-lg);
  font-family: var(--font-serif);
}

.modal-close {
  border: none;
  background: transparent;
  color: var(--color-ink-secondary);
  width: 34px;
  height: 34px;
  border-radius: 50%;
  cursor: pointer;
  display: grid;
  place-items: center;
}

.modal-close:hover {
  background: var(--color-surface-muted);
}

.modal-body {
  padding: 18px 24px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.drop-zone {
  position: relative;
  border: 1.5px dashed var(--color-border-strong);
  border-radius: var(--radius-md);
  padding: 22px 16px;
  text-align: center;
  background: var(--color-field);
  cursor: pointer;
  transition: border-color var(--dur-fast), background var(--dur-fast);
}

.drop-zone:hover,
.drop-zone--dragging {
  border-color: var(--color-primary);
  background: var(--color-primary-soft);
}

.sr-input {
  display: none;
}

.drop-icon {
  font-size: 28px;
  color: var(--color-primary);
}

.drop-title {
  margin-top: 6px;
  font-size: var(--text-sm);
  font-weight: var(--fw-medium);
}

.drop-sub {
  margin-top: 4px;
  font-size: var(--text-xs);
  color: var(--color-ink-muted);
}

.exif-hint {
  font-size: var(--text-xs);
  color: var(--color-primary);
  background: var(--color-primary-soft);
  padding: 8px 12px;
  border-radius: var(--radius-sm);
}

.existing-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(76px, 1fr));
  gap: 8px;
  margin-top: 6px;
}

.existing-thumb {
  position: relative;
  aspect-ratio: 1;
  border-radius: var(--radius-sm);
  overflow: hidden;
  background: var(--color-surface-muted);
}

.existing-thumb :deep(img) {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.video-mini-badge {
  width: 100%;
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 6px;
  font-size: 11px;
  color: var(--color-ink-secondary);
  text-align: center;
}

.thumb-remove {
  position: absolute;
  top: 4px;
  right: 4px;
  width: 20px;
  height: 20px;
  border: none;
  border-radius: 50%;
  background: rgba(0, 0, 0, 0.65);
  color: #fff;
  cursor: pointer;
}

.pending-list {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.pending-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  background: var(--color-surface-muted);
  border-radius: var(--radius-sm);
}

.pending-thumb {
  width: 44px;
  height: 44px;
  border-radius: 6px;
  object-fit: cover;
  flex-shrink: 0;
}

.pending-thumb--icon {
  display: grid;
  place-items: center;
  background: var(--color-primary-soft);
  color: var(--color-primary);
}

.pending-meta {
  flex: 1;
  min-width: 0;
}

.pending-name {
  font-size: var(--text-sm);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pending-sub {
  display: flex;
  gap: 8px;
  font-size: var(--text-xs);
  color: var(--color-ink-muted);
}

.status-uploading { color: var(--color-primary); font-weight: var(--fw-medium); }
.status-done { color: var(--color-primary); }
.status-failed { color: var(--color-danger); }

.progress-bar {
  margin-top: 4px;
  height: 4px;
  border-radius: 99px;
  background: var(--color-border-strong);
  overflow: hidden;
}

.progress-fill {
  height: 100%;
  background: var(--color-primary);
  transition: width 0.15s linear;
}

.pending-remove {
  border: none;
  background: transparent;
  color: var(--color-ink-muted);
  font-size: var(--text-xs);
  cursor: pointer;
}

.form-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

@media (max-width: 600px) {
  .form-grid {
    grid-template-columns: 1fr;
  }
}

.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-label,
.section-label {
  font-size: var(--text-xs);
  font-weight: var(--fw-semibold);
  color: var(--color-ink-secondary);
}

.field-input {
  width: 100%;
  padding: 9px 12px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  background: var(--color-field);
  color: var(--color-ink);
  font-size: var(--text-sm);
  font-family: inherit;
}

.field-input:focus {
  outline: none;
  border-color: var(--color-primary);
}

.field-textarea {
  resize: vertical;
}

.quick-locations {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.quick-label {
  font-size: var(--text-xs);
  color: var(--color-ink-muted);
}

.quick-chip {
  border: 1px solid var(--color-border);
  background: var(--color-surface);
  color: var(--color-ink-secondary);
  border-radius: 999px;
  padding: 3px 10px;
  font-size: var(--text-xs);
  cursor: pointer;
}

.quick-chip:hover {
  border-color: var(--color-primary);
  color: var(--color-primary);
}

.coords-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  background: var(--color-surface-muted);
  font-size: var(--text-xs);
}

.coords-info {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--color-ink-secondary);
}

.coords-actions {
  display: flex;
  gap: 10px;
}

.link-btn {
  border: none;
  background: transparent;
  color: var(--color-primary);
  font-size: var(--text-xs);
  font-weight: var(--fw-medium);
  cursor: pointer;
}

.link-btn--danger {
  color: var(--color-danger);
}

.poi-search-row {
  display: flex;
  gap: 8px;
}

.poi-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 0 14px;
  border: none;
  border-radius: var(--radius-sm);
  background: var(--color-primary);
  color: var(--color-on-primary);
  font-size: var(--text-xs);
  cursor: pointer;
  white-space: nowrap;
}

.poi-results {
  list-style: none;
  max-height: 150px;
  overflow-y: auto;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
}

.poi-item {
  width: 100%;
  text-align: left;
  padding: 8px 12px;
  border: none;
  border-bottom: 1px solid var(--color-border);
  background: var(--color-surface);
  color: var(--color-ink);
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: var(--text-xs);
  cursor: pointer;
}

.poi-item:hover {
  background: var(--color-surface-muted);
}

.poi-item span {
  color: var(--color-ink-muted);
}

.modal-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 14px 24px 18px;
  border-top: 1px solid var(--color-border);
}

.btn-secondary {
  padding: 9px 18px;
  border: 1px solid var(--color-border-strong);
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--color-ink);
  cursor: pointer;
}

.btn-primary {
  padding: 9px 22px;
  border: none;
  border-radius: var(--radius-sm);
  background: var(--color-primary);
  color: var(--color-on-primary);
  font-weight: var(--fw-medium);
  cursor: pointer;
}

.btn-primary:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
</style>
