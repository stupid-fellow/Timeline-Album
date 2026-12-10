<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Delete, Edit, FolderAdd, Location, MapLocation, Plus, Search, VideoPlay } from '@element-plus/icons-vue'
import { deleteMoment, getMoments } from '../api/moments'
import { getConfig } from '../api/config'
import AuthenticatedImage from '../components/AuthenticatedImage.vue'
import BatchUploadModal from '../components/BatchUploadModal.vue'
import EmptyState from '../components/EmptyState.vue'
import MomentRouteMap from '../components/MomentRouteMap.vue'
import MomentUploadModal from '../components/MomentUploadModal.vue'
import PhotoViewer from '../components/PhotoViewer.vue'
import SkeletonList from '../components/SkeletonList.vue'
import type { Moment, Photo, RecentLocation } from '../types'

interface MonthGroup {
  key: string
  label: string
  moments: Moment[]
  mediaCount: number
}

const router = useRouter()
const moments = ref<Moment[]>([])
const years = ref<number[]>([])
const recentLocations = ref<RecentLocation[]>([])
const loading = ref(true)
const loadError = ref(false)

const searchQuery = ref('')
const selectedYear = ref<number | null>(null)
const mediaFilter = ref<'all' | 'image' | 'video'>('all')
const showMapPanel = ref(typeof window !== 'undefined' ? window.innerWidth >= 1024 : true)
const activeMomentId = ref<number | null>(null)

const amapConfigured = ref(false)
const maxImageSize = ref(0)
const maxVideoSize = ref(0)

const uploadModalVisible = ref(false)
const batchModalVisible = ref(false)
const editingMoment = ref<Moment | null>(null)

const viewerVisible = ref(false)
const viewerMedia = ref<Photo[]>([])
const viewerIndex = ref(0)

const totalMediaCount = computed(() =>
  moments.value.reduce((acc, m) => acc + m.photos.length, 0),
)

const monthGroups = computed<MonthGroup[]>(() => {
  const map = new Map<string, MonthGroup>()
  for (const m of moments.value) {
    const d = new Date(m.happened_at)
    const y = Number.isNaN(d.getTime()) ? 0 : d.getFullYear()
    const mo = Number.isNaN(d.getTime()) ? 0 : d.getMonth() + 1
    const key = `${y}-${String(mo).padStart(2, '0')}`
    const label = y ? `${y}年${String(mo).padStart(2, '0')}月` : '未知时间'
    if (!map.has(key)) {
      map.set(key, { key, label, moments: [], mediaCount: 0 })
    }
    const g = map.get(key)!
    g.moments.push(m)
    g.mediaCount += m.photos.length
  }
  return Array.from(map.values())
})

function formatNodeTime(iso: string): { date: string; time: string; weekday: string } {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return { date: iso, time: '', weekday: '' }
  const weekdays = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']
  const pad = (n: number) => String(n).padStart(2, '0')
  return {
    date: `${pad(d.getMonth() + 1)}月${pad(d.getDate())}日`,
    time: `${pad(d.getHours())}:${pad(d.getMinutes())}`,
    weekday: weekdays[d.getDay()],
  }
}

function formatDuration(sec?: number | null): string {
  if (sec == null || !Number.isFinite(sec)) return '视频'
  const total = Math.max(0, Math.round(sec))
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
}

async function loadMoments() {
  loading.value = true
  loadError.value = false
  try {
    const { data } = await getMoments({
      q: searchQuery.value,
      year: selectedYear.value,
      media_type: mediaFilter.value,
    })
    moments.value = data.items
    years.value = data.years
    recentLocations.value = data.recent_locations
  } catch {
    loadError.value = true
  } finally {
    loading.value = false
  }
}

async function loadConfig() {
  try {
    const cfg = await getConfig()
    amapConfigured.value = Boolean(cfg.amap_configured || cfg.amap_key)
    if (typeof cfg.max_image_size === 'number') maxImageSize.value = cfg.max_image_size
    if (typeof cfg.max_video_size === 'number') maxVideoSize.value = cfg.max_video_size
  } catch {
    // 保持默认值
  }
}

onMounted(() => {
  void loadConfig()
  void loadMoments()
})

function selectYear(y: number | null) {
  selectedYear.value = y
  void loadMoments()
}

function selectMediaFilter(mode: 'all' | 'image' | 'video') {
  mediaFilter.value = mode
  void loadMoments()
}

function openCreateModal() {
  editingMoment.value = null
  uploadModalVisible.value = true
}

function openEditModal(m: Moment) {
  if (m.source === 'trip_location' && m.trip_id) {
    router.push(`/trips/${m.trip_id}/edit`)
    return
  }
  editingMoment.value = m
  uploadModalVisible.value = true
}

function goToTripDetail(tripId: number) {
  router.push(`/trips/${tripId}`)
}

async function handleDelete(m: Moment) {
  try {
    await ElMessageBox.confirm(
      `确定删除「${m.location_name || formatNodeTime(m.happened_at).date}」这条记录及其下 ${m.photos.length} 项媒体吗？`,
      '删除时光节点',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
    await deleteMoment(m.id)
    ElMessage.success('已删除')
    if (activeMomentId.value === m.id) activeMomentId.value = null
    await loadMoments()
  } catch {
    // 用户取消或报错
  }
}

function focusOnMap(m: Moment) {
  activeMomentId.value = m.id
  if (!showMapPanel.value) showMapPanel.value = true
}

function focusMomentFromMap(id: number) {
  activeMomentId.value = id
  nextTick(() => {
    const el = document.querySelector<HTMLElement>(`[data-moment-id="${id}"]`)
    if (el && typeof el.scrollIntoView === 'function') {
      el.scrollIntoView({ behavior: 'smooth', block: 'center' })
    }
  })
}

function openViewer(photos: Photo[], index: number) {
  viewerMedia.value = photos
  viewerIndex.value = index
  viewerVisible.value = true
}
</script>

<template>
  <div class="moments-page" :class="{ 'moments-page--split': showMapPanel }">
    <div class="moments-main">
      <header class="hero-bar">
        <div>
          <p class="hero-kicker">个人日常档案</p>
          <h1 class="hero-title">时光主轴</h1>
          <p class="hero-sub">
            共 {{ moments.length }} 个时间节点 · {{ totalMediaCount }} 项照片与视频，按时间串联走过的每一处地点
          </p>
        </div>
        <div class="hero-actions">
          <button
            type="button"
            class="toggle-map-btn"
            :class="{ active: showMapPanel }"
            @click="showMapPanel = !showMapPanel"
          >
            <el-icon><MapLocation /></el-icon>
            <span>{{ showMapPanel ? '收起轨迹地图' : '展开轨迹地图' }}</span>
          </button>
          <button type="button" class="batch-import-btn" data-testid="batch-upload-open-btn" @click="batchModalVisible = true">
            <el-icon><FolderAdd /></el-icon>
            <span>批量智能导入</span>
          </button>
          <button type="button" class="upload-cta" @click="openCreateModal">
            <el-icon><Plus /></el-icon>
            <span>上传记录</span>
          </button>
        </div>
      </header>

      <!-- 筛选条 -->
      <section class="filter-bar" aria-label="筛选时光记录">
        <form class="search-box" @submit.prevent="loadMoments">
          <el-icon class="search-ico"><Search /></el-icon>
          <input
            v-model="searchQuery"
            type="search"
            class="search-field"
            placeholder="搜索地点、城市或备注..."
            @keyup.enter="loadMoments"
          />
        </form>

        <div class="pill-row">
          <button type="button" class="filter-pill" :class="{ active: selectedYear === null }" @click="selectYear(null)">
            全部年份
          </button>
          <button
            v-for="y in years"
            :key="y"
            type="button"
            class="filter-pill"
            :class="{ active: selectedYear === y }"
            @click="selectYear(y)"
          >
            {{ y }}
          </button>
          <span class="pill-sep" aria-hidden="true"></span>
          <button type="button" class="filter-pill" :class="{ active: mediaFilter === 'all' }" @click="selectMediaFilter('all')">全部</button>
          <button type="button" class="filter-pill" :class="{ active: mediaFilter === 'image' }" @click="selectMediaFilter('image')">仅照片</button>
          <button type="button" class="filter-pill" :class="{ active: mediaFilter === 'video' }" @click="selectMediaFilter('video')">仅视频</button>
        </div>
      </section>

      <SkeletonList v-if="loading" variant="rows" :count="4" />

      <section v-else-if="loadError" class="error-panel" role="alert">
        <p>时光主轴加载失败，请检查网络连接。</p>
        <button type="button" class="upload-cta" @click="loadMoments">重新加载</button>
      </section>

      <EmptyState
        v-else-if="moments.length === 0"
        icon="calendar"
        title="时间轴上还没有记录"
        description="上传第一组照片或视频，系统会自动把时间、地点与画面串在这根线上"
        actionText="上传第一条记录"
        @action="openCreateModal"
      />

      <!-- 竖向时间主轴 -->
      <div v-else class="spine-container">
        <section v-for="group in monthGroups" :key="group.key" class="month-section">
          <div class="month-heading">
            <h2 class="month-label">{{ group.label }}</h2>
            <span class="month-meta">{{ group.moments.length }} 条记录 · {{ group.mediaCount }} 项媒体</span>
          </div>

          <div class="spine-list">
            <article
              v-for="m in group.moments"
              :key="m.id"
              :data-moment-id="m.id"
              class="moment-row"
              :class="{ 'moment-row--active': activeMomentId === m.id }"
            >
              <div class="spine-rail" aria-hidden="true">
                <span class="spine-dot" :class="{ 'spine-dot--geo': m.latitude != null }"></span>
                <span class="spine-line"></span>
              </div>

              <div class="moment-card">
                <div class="moment-top">
                  <div class="moment-time-loc">
                    <div class="time-stamp">
                      <span class="time-date">{{ formatNodeTime(m.happened_at).date }}</span>
                      <span class="time-clock">{{ formatNodeTime(m.happened_at).time }}</span>
                      <span class="time-week">{{ formatNodeTime(m.happened_at).weekday }}</span>
                    </div>

                    <button
                      v-if="m.location_name || m.address"
                      type="button"
                      class="location-pill"
                      :class="{ 'location-pill--geo': m.latitude != null }"
                      :data-testid="`location-pill-${m.id}`"
                      :title="m.address || m.location_name"
                      @click="m.latitude != null ? focusOnMap(m) : undefined"
                    >
                      <el-icon><Location /></el-icon>
                      <span>{{ m.location_name || m.address }}</span>
                    </button>

                    <button
                      v-if="m.source === 'trip_location' && m.trip_id"
                      type="button"
                      class="trip-source-badge"
                      :data-testid="`trip-badge-${m.trip_id}`"
                      @click="goToTripDetail(m.trip_id)"
                    >
                      旅行 · {{ m.trip_title || '查看详情' }}
                    </button>
                  </div>

                  <div class="moment-ops">
                    <button type="button" class="op-btn" aria-label="编辑节点" @click="openEditModal(m)">
                      <el-icon><Edit /></el-icon>
                    </button>
                    <button
                      v-if="m.source !== 'trip_location'"
                      type="button"
                      class="op-btn op-btn--danger"
                      aria-label="删除节点"
                      @click="handleDelete(m)"
                    >
                      <el-icon><Delete /></el-icon>
                    </button>
                  </div>
                </div>

                <p v-if="m.address && m.address !== m.location_name" class="moment-address">{{ m.address }}</p>

                <!-- 照片与视频自适应网格 -->
                <div
                  v-if="m.photos.length > 0"
                  class="media-grid"
                  :class="{
                    'media-grid--one': m.photos.length === 1,
                    'media-grid--two': m.photos.length === 2,
                  }"
                >
                  <button
                    v-for="(item, idx) in m.photos"
                    :key="item.id"
                    type="button"
                    class="media-tile"
                    @click="openViewer(m.photos, idx)"
                  >
                    <template v-if="item.media_type === 'video'">
                      <AuthenticatedImage
                        v-if="item.has_thumbnail && item.thumbnail_url"
                        :src="item.thumbnail_url"
                        :alt="item.file_name"
                      />
                      <div v-else class="video-placeholder">
                        <el-icon class="video-play-ico"><VideoPlay /></el-icon>
                        <span class="video-file-label">{{ item.file_name }}</span>
                      </div>
                      <span class="video-badge">
                        <el-icon><VideoPlay /></el-icon>
                        <span>{{ formatDuration(item.duration) }}</span>
                      </span>
                    </template>
                    <AuthenticatedImage
                      v-else
                      :src="item.thumbnail_url || item.original_url"
                      :alt="item.file_name"
                    />
                  </button>
                </div>

                <p v-if="m.note" class="moment-note">{{ m.note }}</p>
              </div>
            </article>
          </div>
        </section>
      </div>
    </div>

    <!-- 联动时空轨迹地图分屏面板 -->
    <aside v-if="showMapPanel" class="moments-map-aside" aria-label="时空轨迹连线地图">
      <div class="map-sticky-frame">
        <MomentRouteMap
          :moments="moments"
          :active-moment-id="activeMomentId"
          @select-moment="focusMomentFromMap"
        />
      </div>
    </aside>

    <MomentUploadModal
      :visible="uploadModalVisible"
      :editing-moment="editingMoment"
      :recent-locations="recentLocations"
      :amap-configured="amapConfigured"
      :max-image-size="maxImageSize"
      :max-video-size="maxVideoSize"
      @close="uploadModalVisible = false"
      @saved="loadMoments"
    />

    <BatchUploadModal
      :visible="batchModalVisible"
      @close="batchModalVisible = false"
      @saved="loadMoments"
    />

    <PhotoViewer
      :photos="viewerMedia"
      :index="viewerIndex"
      :visible="viewerVisible"
      @close="viewerVisible = false"
      @update:index="viewerIndex = $event"
    />
  </div>
</template>

<style scoped>
.moments-page {
  width: 100%;
  max-width: 2200px;
  margin: 0 auto;
  padding: var(--space-md) clamp(16px, 2vw, 36px) var(--space-2xl);
  display: grid;
  grid-template-columns: 1fr;
  gap: clamp(16px, 1.8vw, 28px);
}

.moments-page--split {
  grid-template-columns: minmax(0, 1.35fr) minmax(380px, 0.9fr);
}

@media (max-width: 1023px) {
  .moments-page--split {
    grid-template-columns: 1fr;
  }
  .moments-map-aside {
    order: -1;
  }
  .map-sticky-frame {
    position: static !important;
    height: 360px !important;
  }
}

.hero-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--space-md);
  padding-bottom: var(--space-md);
  border-bottom: 1px solid var(--color-border);
}

.hero-kicker {
  font-size: var(--text-xs);
  font-weight: var(--fw-semibold);
  letter-spacing: 0.2em;
  color: var(--color-accent);
}

.hero-title {
  margin-top: 4px;
  font-family: var(--font-serif);
  font-size: var(--text-xl);
  line-height: var(--lh-xl);
}

.hero-sub {
  margin-top: 4px;
  font-size: var(--text-sm);
  color: var(--color-ink-secondary);
}

.hero-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.toggle-map-btn,
.batch-import-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 9px 14px;
  border: 1px solid var(--color-border-strong);
  border-radius: 999px;
  background: var(--color-surface);
  color: var(--color-ink);
  font-size: var(--text-sm);
  font-weight: var(--fw-medium);
  white-space: nowrap;
  cursor: pointer;
  transition: border-color var(--dur-fast) var(--ease-out), color var(--dur-fast) var(--ease-out), background-color var(--dur-fast) var(--ease-out);
}

.toggle-map-btn:hover,
.batch-import-btn:hover {
  border-color: var(--color-primary);
  color: var(--color-primary);
  background: var(--color-primary-soft);
}

.toggle-map-btn.active {
  border-color: var(--color-primary);
  color: var(--color-primary);
  background: var(--color-primary-soft);
}

.upload-cta {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 9px 18px;
  border: none;
  border-radius: 999px;
  background: var(--color-primary);
  color: var(--color-on-primary);
  font-size: var(--text-sm);
  font-weight: var(--fw-medium);
  cursor: pointer;
  box-shadow: var(--shadow-primary);
}

.upload-cta:hover {
  background: var(--color-primary-hover);
}

.filter-bar {
  margin-top: 12px;
  margin-bottom: 18px;
  display: flex;
  flex-direction: row;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 14px;
}

.search-box {
  position: relative;
  flex: 1 1 240px;
  max-width: 360px;
}

.search-ico {
  position: absolute;
  left: 12px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--color-ink-muted);
}

.search-field {
  width: 100%;
  padding: 9px 12px 9px 36px;
  border: 1px solid var(--color-border);
  border-radius: 999px;
  background: var(--color-surface);
  color: var(--color-ink);
  font-size: var(--text-sm);
}

.pill-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.filter-pill {
  padding: 5px 12px;
  border: 1px solid var(--color-border);
  border-radius: 999px;
  background: var(--color-surface);
  color: var(--color-ink-secondary);
  font-size: var(--text-xs);
  cursor: pointer;
}

.filter-pill.active {
  background: var(--color-primary);
  border-color: var(--color-primary);
  color: var(--color-on-primary);
}

.pill-sep {
  width: 1px;
  height: 16px;
  background: var(--color-border-strong);
}

.month-section {
  margin-bottom: var(--space-lg);
}

.month-heading {
  position: sticky;
  top: 0;
  z-index: 6;
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  padding: 10px 4px;
  margin: 0 -4px 12px;
  background: var(--color-canvas);
  border-bottom: 1px solid var(--color-border);
}

.month-label {
  font-family: var(--font-serif);
  font-size: var(--text-lg);
}

.month-meta {
  font-size: var(--text-xs);
  color: var(--color-ink-muted);
}

.spine-list {
  display: flex;
  flex-direction: column;
}

.moment-row {
  display: grid;
  grid-template-columns: 28px 1fr;
  gap: 14px;
  padding-bottom: 20px;
}

.spine-rail {
  display: flex;
  flex-direction: column;
  align-items: center;
}

.spine-dot {
  margin-top: 18px;
  width: 12px;
  height: 12px;
  border-radius: 50%;
  background: var(--color-border-strong);
  border: 2px solid var(--color-canvas);
  box-shadow: 0 0 0 2px var(--color-border-strong);
  flex-shrink: 0;
}

.spine-dot--geo {
  background: var(--color-accent);
  box-shadow: 0 0 0 2px var(--color-accent-soft);
}

.moment-row--active .spine-dot {
  background: var(--color-primary);
  box-shadow: 0 0 0 4px var(--color-primary-soft);
}

.spine-line {
  width: 2px;
  flex: 1;
  margin-top: 6px;
  background: linear-gradient(to bottom, var(--color-border-strong), var(--color-border));
}

.moment-card {
  background: var(--color-surface);
  border-radius: var(--radius-md);
  padding: 16px 18px;
  box-shadow: var(--shadow-soft);
  border: 1px solid var(--color-border);
  transition: border-color var(--dur-base), box-shadow var(--dur-base);
}

.moment-row--active .moment-card {
  border-color: var(--color-primary);
  box-shadow: 0 0 0 3px var(--color-primary-soft);
}

.moment-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.moment-time-loc {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.time-stamp {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
}

.time-date {
  font-weight: var(--fw-semibold);
  font-size: var(--text-base);
}

.time-clock,
.time-week {
  font-size: var(--text-xs);
  color: var(--color-ink-muted);
}

.location-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 10px;
  border-radius: 999px;
  border: 1px solid var(--color-border);
  background: var(--color-surface-muted);
  color: var(--color-ink-secondary);
  font-size: var(--text-xs);
  cursor: default;
}

.location-pill--geo {
  border-color: color-mix(in srgb, var(--color-accent) 40%, transparent);
  background: var(--color-accent-soft);
  color: var(--color-accent);
  cursor: pointer;
}

.location-pill--geo:hover {
  opacity: 0.88;
}

.trip-source-badge {
  padding: 3px 10px;
  border-radius: 999px;
  border: 1px solid color-mix(in srgb, var(--color-primary) 35%, transparent);
  background: var(--color-primary-soft);
  color: var(--color-primary);
  font-size: var(--text-xs);
  cursor: pointer;
}

.trip-source-badge:hover {
  opacity: 0.88;
}

.moment-ops {
  display: flex;
  gap: 4px;
}

.op-btn {
  border: none;
  background: transparent;
  color: var(--color-ink-muted);
  width: 30px;
  height: 30px;
  border-radius: 6px;
  display: grid;
  place-items: center;
  cursor: pointer;
}

.op-btn:hover {
  background: var(--color-surface-muted);
  color: var(--color-ink);
}

.op-btn--danger:hover {
  background: var(--color-danger-soft);
  color: var(--color-danger);
}

.moment-address {
  margin-top: 6px;
  font-size: var(--text-xs);
  color: var(--color-ink-muted);
}

.media-grid {
  margin-top: 12px;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
  gap: 8px;
}

.media-grid--one {
  grid-template-columns: minmax(0, 460px);
}

.media-grid--two {
  grid-template-columns: repeat(2, minmax(0, 340px));
}

@media (max-width: 640px) {
  .media-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .media-grid--one {
    grid-template-columns: 1fr;
  }
  .media-grid--two {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.media-tile {
  position: relative;
  border: none;
  padding: 0;
  aspect-ratio: 4 / 3;
  border-radius: var(--radius-sm);
  overflow: hidden;
  background: var(--color-surface-muted);
  cursor: pointer;
}

.media-tile :deep(img) {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
  transition: transform var(--dur-base);
}

.media-tile:hover :deep(img) {
  transform: scale(1.03);
}

.video-placeholder {
  width: 100%;
  height: 100%;
  background: #181918;
  color: #f4f2ec;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 12px;
}

.video-play-ico {
  font-size: 30px;
}

.video-file-label {
  font-size: 11px;
  max-width: 90%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  opacity: 0.8;
}

.video-badge {
  position: absolute;
  right: 8px;
  bottom: 8px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border-radius: 999px;
  background: rgba(12, 12, 11, 0.72);
  color: #f4f2ec;
  font-size: 11px;
}

.moment-note {
  margin-top: 10px;
  font-size: var(--text-sm);
  color: var(--color-ink);
  white-space: pre-wrap;
  line-height: 1.65;
}

.map-sticky-frame {
  position: sticky;
  top: 16px;
  height: calc(100vh - 64px - 32px);
}

.error-panel {
  padding: var(--space-2xl);
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
}
</style>
