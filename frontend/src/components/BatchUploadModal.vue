<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  Close,
  Location,
  Picture,
  Search,
  UploadFilled,
  VideoCamera,
  WarningFilled,
} from '@element-plus/icons-vue'
import { createMoment, inspectExif, planBatchUpload, uploadMomentMedia } from '../api/moments'
import { searchPoi } from '../api/amap'
import { gcj02ToWgs84 } from '../utils/coords'
import { extractClientExif } from '../utils/exifClient'
import type { AmapPoi, BatchPlanCluster, BatchPlanItemInput } from '../types'

interface BatchFileItem {
  clientId: string
  file: File
  kind: 'image' | 'video'
  previewUrl: string | null
  takenAtIso: string | null
  localDay: string | null
  latitude: number | null
  longitude: number | null
  hasExifTime: boolean
  hasExifGps: boolean
  fileLastModifiedIso: string | null
  status: 'pending' | 'uploading' | 'done' | 'failed'
  progress: number
  error?: string
}

interface EditableCluster {
  clusterId: string
  dayKey: string
  happenedAtLocal: string
  locationName: string
  address: string
  city: string
  province: string
  latitude: number | null
  longitude: number | null
  note: string
  matchedMomentId: number | null
  matchedMomentLabel: string | null
  useMatchedMoment: boolean
  missingTime: boolean
  missingLocation: boolean
  createdMomentId: number | null
  clientIds: string[]
  poiOpen: boolean
  poiKeyword: string
  poiLoading: boolean
  poiResults: AmapPoi[]
}

const IMAGE_EXTS = new Set(['jpg', 'jpeg', 'png', 'gif', 'webp', 'heic', 'heif'])
const VIDEO_EXTS = new Set(['mp4', 'mov', 'webm', 'm4v'])

const DISTANCE_PRESETS = [
  { km: 1, label: '1 km（同景点）' },
  { km: 3, label: '3 km（同片区）' },
  { km: 20, label: '20 km（同城市）' },
]

const props = defineProps<{
  visible: boolean
}>()

const emit = defineEmits<{
  close: []
  saved: []
}>()

const fileInputRef = ref<HTMLInputElement | null>(null)
const isDragging = ref(false)
const scanning = ref(false)
const planning = ref(false)
const submitting = ref(false)
const anyUploaded = ref(false)

const distanceKm = ref<number>(3)
const matchExisting = ref<boolean>(true)

const filesById = ref<Record<string, BatchFileItem>>({})
const clusters = ref<EditableCluster[]>([])
let seqCounter = 0

function toLocalDatetimeInput(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function classifyFile(file: File): 'image' | 'video' | null {
  const ext = file.name.includes('.') ? file.name.split('.').pop()!.toLowerCase() : ''
  if (IMAGE_EXTS.has(ext) || file.type.startsWith('image/')) return 'image'
  if (VIDEO_EXTS.has(ext) || file.type.startsWith('video/')) return 'video'
  return null
}

function revokeAllPreviews() {
  for (const item of Object.values(filesById.value)) {
    if (item.previewUrl) URL.revokeObjectURL(item.previewUrl)
  }
}

function resetAll() {
  revokeAllPreviews()
  filesById.value = {}
  clusters.value = []
  scanning.value = false
  planning.value = false
  submitting.value = false
  anyUploaded.value = false
  isDragging.value = false
}

watch(
  () => props.visible,
  (vis) => {
    if (vis) resetAll()
  },
)

onUnmounted(revokeAllPreviews)

const allActiveItems = computed<BatchFileItem[]>(() => {
  const list: BatchFileItem[] = []
  for (const c of clusters.value) {
    for (const id of c.clientIds) {
      const item = filesById.value[id]
      if (item) list.push(item)
    }
  }
  return list
})

const totalActiveFiles = computed(() => allActiveItems.value.length)
const doneFilesCount = computed(() => allActiveItems.value.filter((i) => i.status === 'done').length)
const failedFilesCount = computed(() => allActiveItems.value.filter((i) => i.status === 'failed').length)

const missingBothItems = computed(() =>
  allActiveItems.value.filter((i) => i.kind === 'image' && !i.hasExifTime && !i.hasExifGps),
)
const missingLocationOnlyItems = computed(() =>
  allActiveItems.value.filter((i) => i.kind === 'image' && i.hasExifTime && !i.hasExifGps),
)
const missingTimeOnlyItems = computed(() =>
  allActiveItems.value.filter((i) => i.kind === 'image' && !i.hasExifTime && i.hasExifGps),
)
const hasMissingInfo = computed(
  () =>
    missingBothItems.value.length > 0 ||
    missingLocationOnlyItems.value.length > 0 ||
    missingTimeOnlyItems.value.length > 0,
)

function formatNamePreview(items: BatchFileItem[], maxShow = 5): string {
  const names = items.slice(0, maxShow).map((i) => i.file.name)
  const rest = items.length - names.length
  return rest > 0 ? `${names.join('、')} 等 ${items.length} 张` : names.join('、')
}

function buildClusterTitle(c: EditableCluster, idx: number): string {
  if (c.locationName.trim()) {
    return `${c.dayKey === 'unknown' ? '待确认日期' : c.dayKey} · ${c.locationName.trim()}`
  }
  if (c.dayKey === 'unknown') {
    return `分组 #${idx + 1} · 无 EXIF 信息`
  }
  return `${c.dayKey} · 待补地点`
}

function clusterNeedsAttention(c: EditableCluster): boolean {
  return c.missingTime || c.missingLocation
}

function mapPlannedClusters(planned: BatchPlanCluster[]): EditableCluster[] {
  const mapped: EditableCluster[] = planned.map((c) => {
    // 若缺少 EXIF 时间，用组内第一张文件的修改时间作默认参考值（但仍保留 missingTime=true 明确提醒）
    let dt = new Date(c.happened_at)
    if (c.missing_time) {
      const firstFile = c.client_ids.map((id) => filesById.value[id]).find((f) => f?.fileLastModifiedIso)
      if (firstFile?.fileLastModifiedIso) {
        dt = new Date(firstFile.fileLastModifiedIso)
      }
    }
    if (Number.isNaN(dt.getTime())) dt = new Date()

    return {
      clusterId: c.cluster_id,
      dayKey: c.day_key,
      happenedAtLocal: toLocalDatetimeInput(dt),
      locationName: c.location_name || '',
      address: c.address || '',
      city: c.city || '',
      province: c.province || '',
      latitude: c.latitude,
      longitude: c.longitude,
      note: '',
      matchedMomentId: c.matched_moment_id,
      matchedMomentLabel: c.matched_moment_label,
      useMatchedMoment: Boolean(c.matched_moment_id),
      missingTime: Boolean(c.missing_time),
      missingLocation: Boolean(c.missing_location),
      createdMomentId: null,
      clientIds: c.client_ids.slice(),
      poiOpen: false,
      poiKeyword: '',
      poiLoading: false,
      poiResults: [],
    }
  })

  // 缺失信息的分组统一置顶，确保用户第一时间看到并处理
  mapped.sort((a, b) => {
    const aMiss = a.missingTime ? 2 : a.missingLocation ? 1 : 0
    const bMiss = b.missingTime ? 2 : b.missingLocation ? 1 : 0
    if (aMiss !== bMiss) return bMiss - aMiss
    return 0
  })

  return mapped
}

async function runBatchPlan(notifyMissing = false) {
  const items = Object.values(filesById.value)
  if (items.length === 0) {
    clusters.value = []
    return
  }
  planning.value = true
  try {
    const payloadItems: BatchPlanItemInput[] = items.map((item) => ({
      client_id: item.clientId,
      file_name: item.file.name,
      taken_at: item.takenAtIso,
      local_day: item.localDay,
      latitude: item.latitude,
      longitude: item.longitude,
    }))
    const { data } = await planBatchUpload({
      items: payloadItems,
      distance_threshold_km: distanceKm.value,
      tz_offset_minutes: new Date().getTimezoneOffset(),
      match_existing: matchExisting.value,
    })
    clusters.value = mapPlannedClusters(data.clusters)

    if (notifyMissing && hasMissingInfo.value) {
      const parts: string[] = []
      if (missingBothItems.value.length > 0) {
        parts.push(`${missingBothItems.value.length} 张无时间与地点信息`)
      }
      if (missingLocationOnlyItems.value.length > 0) {
        parts.push(`${missingLocationOnlyItems.value.length} 张缺少地点定位`)
      }
      if (missingTimeOnlyItems.value.length > 0) {
        parts.push(`${missingTimeOnlyItems.value.length} 张缺少拍摄时间`)
      }
      ElMessage.warning(`已单独挑出 ${parts.join('、')} 的照片，请核对后再上传`)
    }
  } catch {
    ElMessage.error('自动分类失败，请稍后重试')
  } finally {
    planning.value = false
  }
}

async function addFiles(fileList: FileList | File[]) {
  const incoming = Array.from(fileList)
  if (incoming.length === 0) return

  scanning.value = true
  let added = 0
  try {
    for (const file of incoming) {
      const kind = classifyFile(file)
      if (!kind) {
        ElMessage.warning(`不支持的文件类型：${file.name}`)
        continue
      }
      const clientId = `bf-${Date.now()}-${++seqCounter}`
      const previewUrl =
        kind === 'image' && typeof URL.createObjectURL === 'function'
          ? URL.createObjectURL(file)
          : null

      let takenAtIso: string | null = null
      let localDay: string | null = null
      let latitude: number | null = null
      let longitude: number | null = null
      let hasExifTime = false
      let hasExifGps = false
      let fileLastModifiedIso =
        typeof file.lastModified === 'number' && file.lastModified > 0
          ? new Date(file.lastModified).toISOString()
          : null

      if (kind === 'image') {
        const exif = await extractClientExif(file)
        takenAtIso = exif.takenAtIso
        localDay = exif.localDay
        latitude = exif.latitude
        longitude = exif.longitude
        hasExifTime = exif.hasExifTime
        hasExifGps = exif.hasExifGps
        fileLastModifiedIso = exif.fileLastModifiedIso

        const ext = file.name.includes('.') ? file.name.split('.').pop()!.toLowerCase() : ''
        if ((ext === 'heic' || ext === 'heif') && !hasExifTime && !hasExifGps) {
          try {
            const { data: srvExif } = await inspectExif(file)
            if (srvExif.taken_at) {
              const dt = new Date(srvExif.taken_at)
              if (!Number.isNaN(dt.getTime())) {
                const pad = (n: number) => String(n).padStart(2, '0')
                takenAtIso = dt.toISOString()
                localDay = `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}`
                hasExifTime = true
              }
            }
            if (srvExif.latitude != null && srvExif.longitude != null) {
              latitude = srvExif.latitude
              longitude = srvExif.longitude
              hasExifGps = true
            }
          } catch {
            // 服务端 EXIF 回退失败时交由界面缺失提示处理
          }
        }
      } else if (fileLastModifiedIso) {
        // 视频暂以文件修改时间做日期初分组，实际上传后服务端会进一步读取视频内嵌元数据
        const d = new Date(fileLastModifiedIso)
        const pad = (n: number) => String(n).padStart(2, '0')
        takenAtIso = fileLastModifiedIso
        localDay = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
      }

      filesById.value[clientId] = {
        clientId,
        file,
        kind,
        previewUrl,
        takenAtIso,
        localDay,
        latitude,
        longitude,
        hasExifTime,
        hasExifGps,
        fileLastModifiedIso,
        status: 'pending',
        progress: 0,
      }
      added++
    }
  } finally {
    scanning.value = false
  }

  if (added > 0) {
    await runBatchPlan(true)
  }
}

function onFileChange(e: Event) {
  const input = e.target as HTMLInputElement
  if (input.files && input.files.length > 0) {
    void addFiles(input.files)
    input.value = ''
  }
}

function onDrop(e: DragEvent) {
  isDragging.value = false
  if (e.dataTransfer?.files?.length) {
    void addFiles(e.dataTransfer.files)
  }
}

function selectDistance(km: number) {
  if (distanceKm.value === km || submitting.value) return
  distanceKm.value = km
  void runBatchPlan(false)
}

function toggleMatchExisting() {
  if (submitting.value) return
  void runBatchPlan(false)
}

function removeFileFromCluster(clusterIndex: number, clientId: string) {
  const c = clusters.value[clusterIndex]
  if (!c) return
  c.clientIds = c.clientIds.filter((id) => id !== clientId)
  const item = filesById.value[clientId]
  if (item?.previewUrl) URL.revokeObjectURL(item.previewUrl)
  delete filesById.value[clientId]
  if (c.clientIds.length === 0) {
    clusters.value.splice(clusterIndex, 1)
  }
}

function removeCluster(clusterIndex: number) {
  const c = clusters.value[clusterIndex]
  if (!c) return
  for (const id of c.clientIds) {
    const item = filesById.value[id]
    if (item?.previewUrl) URL.revokeObjectURL(item.previewUrl)
    delete filesById.value[id]
  }
  clusters.value.splice(clusterIndex, 1)
}

function moveFileToCluster(fromClusterIdx: number, clientId: string, targetClusterId: string) {
  if (!targetClusterId) return
  const from = clusters.value[fromClusterIdx]
  const target = clusters.value.find((c) => c.clusterId === targetClusterId)
  if (!from || !target || from === target) return
  from.clientIds = from.clientIds.filter((id) => id !== clientId)
  target.clientIds.push(clientId)
  if (from.clientIds.length === 0) {
    clusters.value.splice(fromClusterIdx, 1)
  }
}

function mergeClusterInto(fromClusterIdx: number, targetClusterId: string) {
  if (!targetClusterId) return
  const from = clusters.value[fromClusterIdx]
  const target = clusters.value.find((c) => c.clusterId === targetClusterId)
  if (!from || !target || from === target) return
  target.clientIds.push(...from.clientIds)
  clusters.value.splice(fromClusterIdx, 1)
}

function onMoveFileSelect(fromClusterIdx: number, clientId: string, e: Event) {
  const select = e.target as HTMLSelectElement
  const targetId = select.value
  select.value = ''
  if (targetId) moveFileToCluster(fromClusterIdx, clientId, targetId)
}

function onMergeClusterSelect(fromClusterIdx: number, e: Event) {
  const select = e.target as HTMLSelectElement
  const targetId = select.value
  select.value = ''
  if (targetId) mergeClusterInto(fromClusterIdx, targetId)
}

async function runClusterPoiSearch(c: EditableCluster) {
  if (!c.poiKeyword.trim()) return
  c.poiLoading = true
  try {
    const { data } = await searchPoi(c.poiKeyword.trim())
    c.poiResults = Array.isArray(data) ? data : []
    if (c.poiResults.length === 0) {
      ElMessage.warning('未找到匹配地点，请换个关键词重试')
    }
  } catch {
    ElMessage.error('地点搜索失败，请稍后重试')
  } finally {
    c.poiLoading = false
  }
}

function applyPoiToCluster(c: EditableCluster, poi: AmapPoi) {
  const coords =
    poi.coord_system === 'wgs84'
      ? { latitude: poi.location.lat, longitude: poi.location.lng }
      : gcj02ToWgs84(poi.location.lat, poi.location.lng)
  c.locationName = poi.name
  c.address = poi.address || poi.name
  c.city = poi.cityname || ''
  c.province = poi.pname || ''
  c.latitude = coords.latitude
  c.longitude = coords.longitude
  c.missingLocation = false
  c.poiOpen = false
  c.poiResults = []
  c.poiKeyword = ''
}

function handleClose() {
  if (submitting.value) return
  if (anyUploaded.value) {
    emit('saved')
  }
  emit('close')
}

async function handleSubmit() {
  if (submitting.value || clusters.value.length === 0 || totalActiveFiles.value === 0) return
  submitting.value = true

  let failureCount = 0
  let createdNodes = 0
  let mergedNodes = 0
  let totalSkippedDuplicates = 0

  try {
    for (const c of clusters.value) {
      const pendingIds = c.clientIds.filter((id) => {
        const it = filesById.value[id]
        return it && it.status !== 'done'
      })
      if (pendingIds.length === 0) continue

      let targetMomentId: number
      if (c.matchedMomentId && c.useMatchedMoment) {
        targetMomentId = c.matchedMomentId
        mergedNodes++
      } else if (c.createdMomentId) {
        targetMomentId = c.createdMomentId
      } else {
        const dt = new Date(c.happenedAtLocal)
        const iso = Number.isNaN(dt.getTime()) ? new Date().toISOString() : dt.toISOString()
        try {
          const { data } = await createMoment({
            happened_at: iso,
            location_name: c.locationName.trim(),
            address: c.address.trim(),
            city: c.city.trim(),
            province: c.province.trim(),
            latitude: c.latitude,
            longitude: c.longitude,
            note: c.note.trim() || null,
          })
          c.createdMomentId = data.id
          targetMomentId = data.id
          createdNodes++
        } catch (err: any) {
          const detail = err?.response?.data?.detail || '创建时光节点失败'
          for (const id of pendingIds) {
            const it = filesById.value[id]
            if (it) {
              it.status = 'failed'
              it.error = typeof detail === 'string' ? detail : '创建节点失败'
            }
          }
          failureCount += pendingIds.length
          continue
        }
      }

      let skippedDuplicates = 0
      for (const id of pendingIds) {
        const item = filesById.value[id]
        if (!item) continue
        item.status = 'uploading'
        item.error = undefined
        try {
          await uploadMomentMedia(targetMomentId, item.file, {
            autoFillMoment: item.kind === 'video' && !c.locationName.trim() && c.latitude == null,
            deduplicate: true,
            onProgress: (p) => {
              item.progress = p
            },
          })
          item.status = 'done'
          item.progress = 100
          anyUploaded.value = true
        } catch (err: any) {
          if (err?.response?.status === 409) {
            item.status = 'done'
            item.progress = 100
            item.error = '已存在，已跳过'
            skippedDuplicates++
            continue
          }
          item.status = 'failed'
          const detail = err?.response?.data?.detail
          item.error = typeof detail === 'string' ? detail : '上传失败'
          failureCount++
        }
      }
      if (skippedDuplicates > 0) {
        totalSkippedDuplicates += skippedDuplicates
      }
    }

    if (failureCount > 0) {
      ElMessage.error(`有 ${failureCount} 个文件上传失败，可点击“重试失败文件”继续`)
      return
    }

    const summaryParts: string[] = []
    if (createdNodes > 0) summaryParts.push(`新建 ${createdNodes} 个时光节点`)
    if (mergedNodes > 0) summaryParts.push(`合并进 ${mergedNodes} 个已有节点`)
    if (totalSkippedDuplicates > 0) summaryParts.push(`已自动跳过 ${totalSkippedDuplicates} 项重复媒体`)
    ElMessage.success(
      summaryParts.length > 0
        ? `批量导入完成：${summaryParts.join('，')}`
        : '批量导入完成',
    )
    anyUploaded.value = false
    emit('saved')
    emit('close')
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div
    v-if="visible"
    class="modal-backdrop"
    role="dialog"
    aria-modal="true"
    aria-label="智能批量导入照片与视频"
    @click.self="handleClose"
  >
    <div class="modal-card">
      <header class="modal-header">
        <div>
          <p class="modal-kicker">智能按时间与地点归组</p>
          <h2 class="modal-title">批量导入到时光轴</h2>
        </div>
        <button type="button" class="modal-close" aria-label="关闭弹窗" :disabled="submitting" @click="handleClose">
          <el-icon><Close /></el-icon>
        </button>
      </header>

      <div class="modal-body">
        <!-- 批量拖拽选择区 -->
        <div
          class="drop-zone"
          :class="{ 'drop-zone--dragging': isDragging, 'drop-zone--compact': totalActiveFiles > 0 }"
          data-testid="batch-dropzone"
          @dragover.prevent="isDragging = true"
          @dragleave.prevent="isDragging = false"
          @drop.prevent="onDrop"
          @click="fileInputRef?.click()"
        >
          <input
            ref="fileInputRef"
            data-testid="batch-file-input"
            type="file"
            multiple
            accept="image/jpeg,image/png,image/gif,image/webp,image/heic,image/heif,.heic,.heif,video/mp4,video/quicktime,video/webm,.m4v"
            class="sr-input"
            @change="onFileChange"
          />
          <el-icon class="drop-icon"><UploadFilled /></el-icon>
          <p class="drop-title">
            {{ totalActiveFiles > 0 ? '继续添加更多照片或视频（可拖拽或点击多选）' : '一次拖入或多选几十张照片 / 视频，自动按「同天 + 邻近地点」归类' }}
          </p>
          <p class="drop-sub">
            浏览器本地秒读 EXIF 时间与 GPS，无需重复上传原图；缺少信息的照片会自动单独挑出提醒
          </p>
        </div>

        <p v-if="scanning || planning" class="status-hint">
          {{ scanning ? '正在本地读取照片 EXIF 时间与 GPS 定位...' : '正在按日期与邻近位置自动聚类并解析中文/海外地名...' }}
        </p>

        <!-- 聚类策略控制条 -->
        <div v-if="clusters.length > 0" class="plan-toolbar">
          <div class="plan-summary">
            已识别 <strong>{{ totalActiveFiles }}</strong> 个文件，自动归类为 <strong>{{ clusters.length }}</strong> 个时间轴节点
          </div>
          <div class="plan-controls">
            <div class="granularity-group" role="group" aria-label="地点合并半径">
              <button
                v-for="preset in DISTANCE_PRESETS"
                :key="preset.km"
                type="button"
                class="gran-btn"
                :class="{ active: distanceKm === preset.km }"
                :disabled="submitting || planning"
                @click="selectDistance(preset.km)"
              >
                {{ preset.label }}
              </button>
            </div>
            <label class="match-toggle">
              <input
                v-model="matchExisting"
                type="checkbox"
                :disabled="submitting || planning"
                @change="toggleMatchExisting"
              />
              <span>自动匹配同日同地已有节点</span>
            </label>
          </div>
        </div>

        <!-- 无信息 / 缺定位照片置顶提醒横幅 -->
        <div
          v-if="hasMissingInfo"
          class="missing-banner"
          role="alert"
          data-testid="missing-info-banner"
        >
          <div class="missing-banner-head">
            <el-icon class="missing-icon"><WarningFilled /></el-icon>
            <strong>发现缺少时间或地点信息的照片，已单独挑出并置顶：</strong>
          </div>
          <ul class="missing-banner-list">
            <li v-if="missingBothItems.length > 0">
              <strong>{{ missingBothItems.length }} 张无 EXIF 时间与地点</strong>（常见于微信/社交软件转发图）：
              <span class="missing-names">{{ formatNamePreview(missingBothItems) }}</span>
            </li>
            <li v-if="missingLocationOnlyItems.length > 0">
              <strong>{{ missingLocationOnlyItems.length }} 张有拍摄时间但缺少 GPS 定位</strong>：
              <span class="missing-names">{{ formatNamePreview(missingLocationOnlyItems) }}</span>
            </li>
            <li v-if="missingTimeOnlyItems.length > 0">
              <strong>{{ missingTimeOnlyItems.length }} 张有 GPS 定位但缺少拍摄时间</strong>：
              <span class="missing-names">{{ formatNamePreview(missingTimeOnlyItems) }}</span>
            </li>
          </ul>
          <p class="missing-banner-tip">
            你可以直接为下方高亮分组补充时间/搜地点，使用「移入其他分组」把照片并入同行程节点，或点击缩略图右上角 × 跳过不传。
          </p>
        </div>

        <!-- 聚类分组卡片列表 -->
        <div v-if="clusters.length > 0" class="cluster-list">
          <section
            v-for="(c, cIdx) in clusters"
            :key="c.clusterId"
            class="cluster-card"
            :class="{ 'cluster-card--missing': clusterNeedsAttention(c) }"
            :data-testid="`batch-cluster-${c.clusterId}`"
            :data-missing-info="clusterNeedsAttention(c) ? 'true' : 'false'"
          >
            <header class="cluster-head">
              <div class="cluster-title-row">
                <span class="cluster-idx">#{{ cIdx + 1 }}</span>
                <strong class="cluster-day">
                  {{ c.dayKey === 'unknown' ? '未识别日期' : c.dayKey }}
                </strong>
                <span class="cluster-count">{{ c.clientIds.length }} 项媒体</span>
                <span v-if="c.missingTime && c.missingLocation" class="badge badge--warn">无 EXIF 时间与地点</span>
                <span v-else-if="c.missingTime" class="badge badge--warn">缺少拍摄时间</span>
                <span v-else-if="c.missingLocation" class="badge badge--warn">缺少 GPS 定位</span>
                <span v-else class="badge badge--ok">已自动识别时间与地点</span>
              </div>

              <div class="cluster-head-actions">
                <select
                  v-if="clusters.length > 1"
                  class="cluster-merge-select"
                  aria-label="整组合并到其他分组"
                  :disabled="submitting"
                  @change="onMergeClusterSelect(cIdx, $event)"
                >
                  <option value="">整组合并到...</option>
                  <option
                    v-for="(other, oIdx) in clusters"
                    v-show="other.clusterId !== c.clusterId"
                    :key="other.clusterId"
                    :value="other.clusterId"
                  >
                    {{ buildClusterTitle(other, oIdx) }}
                  </option>
                </select>
                <button
                  type="button"
                  class="cluster-remove-btn"
                  :disabled="submitting"
                  @click="removeCluster(cIdx)"
                >
                  移除整组
                </button>
              </div>
            </header>

            <!-- 匹配到已有同日同地节点提示 -->
            <div v-if="c.matchedMomentId" class="matched-banner">
              <label class="matched-label">
                <input v-model="c.useMatchedMoment" type="checkbox" :disabled="submitting" />
                <span>
                  检测到同日邻近已有节点「<strong>{{ c.matchedMomentLabel }}</strong>」— 勾选则直接<strong>合并到已有节点</strong>，取消勾选则新建独立节点
                </span>
              </label>
            </div>

            <!-- 节点时间/地点编辑区（若选择合并到已有节点则仅显示说明，不覆盖原节点信息） -->
            <div v-if="!(c.matchedMomentId && c.useMatchedMoment)" class="cluster-fields">
              <div class="field-pair">
                <label class="mini-field">
                  <span>
                    时间节点
                    <em v-if="c.missingTime" class="mini-warn-tag">（未从 EXIF 识别，默认取文件时间，请核对）</em>
                  </span>
                  <input v-model="c.happenedAtLocal" type="datetime-local" class="mini-input" :disabled="submitting" />
                </label>
                <label class="mini-field">
                  <span>地点名称</span>
                  <div class="loc-input-row">
                    <input
                      v-model="c.locationName"
                      type="text"
                      class="mini-input"
                      placeholder="例如：托斯卡纳、林芝迎宾大道"
                      :disabled="submitting"
                    />
                    <button
                      type="button"
                      class="poi-toggle-btn"
                      :disabled="submitting"
                      @click="c.poiOpen = !c.poiOpen"
                    >
                      <el-icon><Search /></el-icon>
                      <span>搜地点</span>
                    </button>
                  </div>
                </label>
              </div>

              <!-- 组内快捷搜地点 -->
              <div v-if="c.poiOpen" class="cluster-poi-box">
                <div class="poi-search-row">
                  <input
                    v-model="c.poiKeyword"
                    type="text"
                    class="mini-input"
                    placeholder="输入城市、景点或海外地名关键词搜索坐标..."
                    @keyup.enter="runClusterPoiSearch(c)"
                  />
                  <button
                    type="button"
                    class="poi-run-btn"
                    :disabled="c.poiLoading || !c.poiKeyword.trim()"
                    @click="runClusterPoiSearch(c)"
                  >
                    {{ c.poiLoading ? '搜索中...' : '搜索' }}
                  </button>
                </div>
                <ul v-if="c.poiResults.length > 0" class="poi-dropdown">
                  <li v-for="(poi, pIdx) in c.poiResults" :key="`${poi.name}-${pIdx}`">
                    <button type="button" class="poi-option" @click="applyPoiToCluster(c, poi)">
                      <strong>{{ poi.name }}</strong>
                      <span>{{ poi.address || [poi.pname, poi.cityname].filter(Boolean).join(' ') }}</span>
                    </button>
                  </li>
                </ul>
              </div>

              <div class="field-pair">
                <label class="mini-field">
                  <span>
                    详细地址
                    <span v-if="c.latitude != null && c.longitude != null" class="coord-chip">
                      <el-icon><Location /></el-icon>
                      {{ c.latitude.toFixed(4) }}, {{ c.longitude.toFixed(4) }}
                    </span>
                  </span>
                  <input
                    v-model="c.address"
                    type="text"
                    class="mini-input"
                    placeholder="可留空或手动补充详细地址"
                    :disabled="submitting"
                  />
                </label>
                <label class="mini-field">
                  <span>随笔备注（可选）</span>
                  <input
                    v-model="c.note"
                    type="text"
                    class="mini-input"
                    placeholder="给这一天这一站留一句话..."
                    :disabled="submitting"
                  />
                </label>
              </div>
            </div>

            <!-- 组内媒体缩略图条 -->
            <div class="cluster-media-grid">
              <div v-for="cid in c.clientIds" :key="cid" class="media-tile">
                <template v-if="filesById[cid]">
                  <div class="media-thumb-box">
                    <img
                      v-if="filesById[cid].previewUrl"
                      :src="filesById[cid].previewUrl!"
                      :alt="filesById[cid].file.name"
                      class="media-thumb-img"
                    />
                    <div v-else class="media-thumb-fallback">
                      <el-icon v-if="filesById[cid].kind === 'video'"><VideoCamera /></el-icon>
                      <el-icon v-else><Picture /></el-icon>
                    </div>

                    <span
                      v-if="filesById[cid].kind === 'image' && !filesById[cid].hasExifTime && !filesById[cid].hasExifGps"
                      class="thumb-tag thumb-tag--warn"
                    >
                      无信息
                    </span>
                    <span
                      v-else-if="filesById[cid].kind === 'image' && !filesById[cid].hasExifGps"
                      class="thumb-tag thumb-tag--warn"
                    >
                      缺定位
                    </span>
                    <span v-else-if="filesById[cid].kind === 'video'" class="thumb-tag">视频</span>

                    <div v-if="filesById[cid].status === 'uploading'" class="thumb-progress">
                      {{ filesById[cid].progress }}%
                    </div>
                    <div v-else-if="filesById[cid].status === 'done'" class="thumb-done">✓</div>
                    <div v-else-if="filesById[cid].status === 'failed'" class="thumb-failed" :title="filesById[cid].error">
                      失败
                    </div>

                    <button
                      v-if="!submitting && filesById[cid].status !== 'done'"
                      type="button"
                      class="tile-remove"
                      aria-label="移除此文件"
                      @click="removeFileFromCluster(cIdx, cid)"
                    >
                      ×
                    </button>
                  </div>

                  <div class="media-tile-name" :title="filesById[cid].file.name">
                    {{ filesById[cid].file.name }}
                  </div>

                  <select
                    v-if="clusters.length > 1 && !submitting && filesById[cid].status !== 'done'"
                    class="tile-move-select"
                    aria-label="将此文件移入其他分组"
                    @change="onMoveFileSelect(cIdx, cid, $event)"
                  >
                    <option value="">移至分组...</option>
                    <option
                      v-for="(other, oIdx) in clusters"
                      v-show="other.clusterId !== c.clusterId"
                      :key="other.clusterId"
                      :value="other.clusterId"
                    >
                      {{ buildClusterTitle(other, oIdx) }}
                    </option>
                  </select>
                </template>
              </div>
            </div>
          </section>
        </div>
      </div>

      <footer class="modal-footer">
        <div class="footer-progress">
          <template v-if="submitting">
            正在上传：已完成 {{ doneFilesCount }} / {{ totalActiveFiles }}
          </template>
          <template v-else-if="failedFilesCount > 0">
            有 {{ failedFilesCount }} 个文件上传失败，点击右侧按钮仅重试失败项
          </template>
          <template v-else-if="clusters.length > 0">
            确认后将自动按上方 {{ clusters.length }} 个分组写入时光轴并串联地图轨迹
          </template>
        </div>
        <div class="footer-actions">
          <button type="button" class="btn-ghost" :disabled="submitting" @click="handleClose">取消</button>
          <button
            type="button"
            class="btn-primary"
            data-testid="batch-submit-btn"
            :disabled="submitting || scanning || planning || totalActiveFiles === 0"
            @click="handleSubmit"
          >
            {{
              submitting
                ? `批量上传中 (${doneFilesCount}/${totalActiveFiles})...`
                : failedFilesCount > 0
                  ? `重试失败文件 (${failedFilesCount})`
                  : `开始批量上传（${clusters.length} 组 · ${totalActiveFiles} 项）`
            }}
          </button>
        </div>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 1200;
  background: rgba(18, 22, 19, 0.56);
  backdrop-filter: blur(4px);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
}

.modal-card {
  width: min(920px, 100%);
  max-height: 90vh;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: 18px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  box-shadow: 0 24px 64px rgba(0, 0, 0, 0.24);
}

.modal-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  padding: 18px 22px 14px;
  border-bottom: 1px solid var(--color-border);
}

.modal-kicker {
  margin: 0 0 2px;
  font-size: 12px;
  color: var(--color-accent);
  font-weight: 600;
}

.modal-title {
  margin: 0;
  font-size: 20px;
  font-family: var(--font-serif);
  color: var(--color-ink);
}

.modal-close {
  border: none;
  background: transparent;
  color: var(--color-ink-muted);
  cursor: pointer;
  padding: 6px;
  border-radius: 8px;
}

.modal-body {
  padding: 16px 22px 20px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.drop-zone {
  border: 1.5px dashed var(--color-border-strong);
  border-radius: 14px;
  padding: 26px 18px;
  text-align: center;
  background: var(--color-surface-subtle);
  cursor: pointer;
  transition: border-color 0.2s, background-color 0.2s;
}

.drop-zone--compact {
  padding: 14px 16px;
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
  margin: 6px 0 4px;
  font-size: 14px;
  font-weight: 600;
  color: var(--color-ink);
}

.drop-sub {
  margin: 0;
  font-size: 12px;
  color: var(--color-ink-muted);
}

.status-hint {
  margin: 0;
  padding: 9px 12px;
  border-radius: 10px;
  background: var(--color-primary-soft);
  color: var(--color-primary);
  font-size: 13px;
}

.plan-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 14px;
  border-radius: 12px;
  background: var(--color-surface-subtle);
  border: 1px solid var(--color-border);
}

.plan-summary {
  font-size: 13px;
  color: var(--color-ink);
}

.plan-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.granularity-group {
  display: inline-flex;
  border: 1px solid var(--color-border);
  border-radius: 999px;
  overflow: hidden;
  background: var(--color-surface);
}

.gran-btn {
  border: none;
  background: transparent;
  padding: 5px 10px;
  font-size: 12px;
  color: var(--color-ink-secondary);
  cursor: pointer;
}

.gran-btn.active {
  background: var(--color-primary);
  color: #fff;
  font-weight: 600;
}

.match-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--color-ink-secondary);
  cursor: pointer;
}

.missing-banner {
  padding: 12px 14px;
  border-radius: 12px;
  border: 1px solid rgba(217, 119, 6, 0.45);
  background: rgba(254, 243, 199, 0.65);
  color: #78350f;
  font-size: 13px;
}

.missing-banner-head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
}

.missing-icon {
  color: #d97706;
  font-size: 16px;
}

.missing-banner-list {
  margin: 0 0 6px;
  padding-left: 20px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.missing-names {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
}

.missing-banner-tip {
  margin: 0;
  font-size: 12px;
  color: #92400e;
}

.cluster-list {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.cluster-card {
  border: 1px solid var(--color-border);
  border-radius: 14px;
  padding: 14px;
  background: var(--color-surface);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.cluster-card--missing {
  border-color: rgba(217, 119, 6, 0.55);
  background: rgba(255, 251, 235, 0.55);
}

.cluster-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.cluster-title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.cluster-idx {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--color-primary-soft);
  color: var(--color-primary);
  font-size: 12px;
  font-weight: 700;
}

.cluster-day {
  font-size: 14px;
  color: var(--color-ink);
}

.cluster-count {
  font-size: 12px;
  color: var(--color-ink-muted);
}

.badge {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
}

.badge--ok {
  background: rgba(45, 90, 61, 0.12);
  color: var(--color-primary);
}

.badge--warn {
  background: rgba(217, 119, 6, 0.16);
  color: #b45309;
}

.cluster-head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.cluster-merge-select,
.tile-move-select {
  border: 1px solid var(--color-border);
  border-radius: 8px;
  background: var(--color-surface);
  color: var(--color-ink-secondary);
  font-size: 12px;
  padding: 4px 8px;
  max-width: 180px;
}

.cluster-remove-btn {
  border: none;
  background: transparent;
  color: var(--color-ink-muted);
  font-size: 12px;
  cursor: pointer;
  padding: 4px 6px;
}

.cluster-remove-btn:hover {
  color: var(--color-danger);
}

.matched-banner {
  padding: 8px 12px;
  border-radius: 10px;
  background: rgba(45, 90, 61, 0.08);
  border: 1px solid rgba(45, 90, 61, 0.2);
  font-size: 12px;
  color: var(--color-ink);
}

.matched-label {
  display: flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
}

.cluster-fields {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.field-pair {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.mini-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--color-ink-secondary);
}

.mini-warn-tag {
  font-style: normal;
  color: #b45309;
  font-weight: 500;
}

.coord-chip {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  margin-left: 6px;
  color: var(--color-primary);
  font-size: 11px;
}

.mini-input {
  width: 100%;
  border: 1px solid var(--color-border);
  border-radius: 8px;
  padding: 7px 10px;
  font-size: 13px;
  background: var(--color-surface);
  color: var(--color-ink);
}

.loc-input-row {
  display: flex;
  gap: 6px;
}

.poi-toggle-btn,
.poi-run-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: 1px solid var(--color-border);
  background: var(--color-surface-subtle);
  color: var(--color-ink);
  border-radius: 8px;
  padding: 0 10px;
  font-size: 12px;
  cursor: pointer;
  white-space: nowrap;
}

.poi-run-btn {
  background: var(--color-primary);
  color: #fff;
  border-color: var(--color-primary);
}

.cluster-poi-box {
  padding: 8px;
  border-radius: 10px;
  background: var(--color-surface-subtle);
  border: 1px solid var(--color-border);
}

.poi-search-row {
  display: flex;
  gap: 6px;
}

.poi-dropdown {
  list-style: none;
  margin: 6px 0 0;
  padding: 0;
  max-height: 160px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.poi-option {
  width: 100%;
  text-align: left;
  border: none;
  background: var(--color-surface);
  border-radius: 8px;
  padding: 6px 10px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  cursor: pointer;
}

.poi-option:hover {
  background: var(--color-primary-soft);
}

.poi-option strong {
  font-size: 13px;
  color: var(--color-ink);
}

.poi-option span {
  font-size: 11px;
  color: var(--color-ink-muted);
}

.cluster-media-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(108px, 1fr));
  gap: 8px;
}

.media-tile {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.media-thumb-box {
  position: relative;
  aspect-ratio: 4 / 3;
  border-radius: 8px;
  overflow: hidden;
  background: var(--color-surface-muted);
}

.media-thumb-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.media-thumb-fallback {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #1f2937;
  color: #f8fafc;
  font-size: 20px;
}

.thumb-tag {
  position: absolute;
  left: 4px;
  bottom: 4px;
  padding: 1px 5px;
  border-radius: 4px;
  background: rgba(15, 23, 42, 0.72);
  color: #fff;
  font-size: 10px;
}

.thumb-tag--warn {
  background: rgba(217, 119, 6, 0.92);
}

.thumb-progress,
.thumb-done,
.thumb-failed {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 700;
  color: #fff;
  background: rgba(15, 23, 42, 0.52);
}

.thumb-done {
  background: rgba(22, 101, 52, 0.56);
  font-size: 18px;
}

.thumb-failed {
  background: rgba(185, 28, 28, 0.7);
}

.tile-remove {
  position: absolute;
  top: 4px;
  right: 4px;
  width: 20px;
  height: 20px;
  border-radius: 999px;
  border: none;
  background: rgba(15, 23, 42, 0.68);
  color: #fff;
  font-size: 13px;
  line-height: 1;
  cursor: pointer;
}

.media-tile-name {
  font-size: 11px;
  color: var(--color-ink-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tile-move-select {
  width: 100%;
  font-size: 11px;
  padding: 2px 4px;
}

.modal-footer {
  padding: 12px 22px;
  border-top: 1px solid var(--color-border);
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  background: var(--color-surface);
}

.footer-progress {
  font-size: 12px;
  color: var(--color-ink-muted);
}

.footer-actions {
  display: flex;
  gap: 10px;
}

.btn-ghost {
  border: 1px solid var(--color-border);
  background: var(--color-surface);
  color: var(--color-ink);
  border-radius: 999px;
  padding: 8px 18px;
  font-size: 13px;
  cursor: pointer;
}

.btn-primary {
  border: none;
  background: var(--color-primary);
  color: #fff;
  border-radius: 999px;
  padding: 8px 20px;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.btn-primary:disabled,
.btn-ghost:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

@media (max-width: 720px) {
  .field-pair {
    grid-template-columns: 1fr;
  }
}
</style>
