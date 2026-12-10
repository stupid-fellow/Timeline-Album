<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import type { Moment } from '../types'

const props = withDefaults(
  defineProps<{
    moments: Moment[]
    activeMomentId: number | null
    pickerMode?: boolean
    pickedCoords?: { latitude: number; longitude: number } | null
  }>(),
  {
    pickerMode: false,
    pickedCoords: null,
  },
)

const emit = defineEmits<{
  'select-moment': [id: number]
  'pick-coords': [coords: { latitude: number; longitude: number }]
}>()

const mapEl = ref<HTMLElement | null>(null)
let mapInstance: L.Map | null = null
let overlayGroup: L.LayerGroup | null = null
let playbackTimer: ReturnType<typeof setInterval> | null = null

const isPlaying = ref(false)
const playbackIndex = ref(0)

// 按时间升序整理所有带坐标的节点：连成一根从过去到现在的时间足迹线
const geoMoments = computed(() =>
  props.moments
    .filter((m) => typeof m.latitude === 'number' && typeof m.longitude === 'number')
    .slice()
    .sort((a, b) => {
      const diff = new Date(a.happened_at).getTime() - new Date(b.happened_at).getTime()
      return diff !== 0 ? diff : a.id - b.id
    }),
)

function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[ch] || ch))
}

function formatShortDate(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

function stopPlayback() {
  isPlaying.value = false
  if (playbackTimer) {
    clearInterval(playbackTimer)
    playbackTimer = null
  }
}

function togglePlayback() {
  if (isPlaying.value) {
    stopPlayback()
    return
  }
  const nodes = geoMoments.value
  if (nodes.length === 0) return

  isPlaying.value = true
  playbackIndex.value = 0
  const emitStep = (idx: number) => {
    const node = geoMoments.value[idx]
    if (!node) {
      stopPlayback()
      return
    }
    emit('select-moment', node.id)
    if (mapInstance && node.latitude != null && node.longitude != null) {
      mapInstance.flyTo([node.latitude, node.longitude], Math.max(10, 6), { duration: 0.7 })
    }
  }

  emitStep(0)
  if (nodes.length === 1) {
    stopPlayback()
    return
  }

  playbackTimer = setInterval(() => {
    playbackIndex.value += 1
    if (playbackIndex.value >= geoMoments.value.length) {
      stopPlayback()
      return
    }
    emitStep(playbackIndex.value)
  }, 1800)
}

function renderOverlays(shouldFitBounds = false) {
  if (!mapInstance || !overlayGroup) return
  overlayGroup.clearLayers()

  if (props.pickerMode) {
    if (props.pickedCoords) {
      const icon = L.divIcon({
        className: 'moment-pin-wrapper',
        html: '<span class="moment-pin moment-pin--active">●</span>',
        iconSize: [28, 28],
        iconAnchor: [14, 14],
      })
      L.marker([props.pickedCoords.latitude, props.pickedCoords.longitude], { icon }).addTo(overlayGroup)
      if (shouldFitBounds) {
        mapInstance.setView([props.pickedCoords.latitude, props.pickedCoords.longitude], 12)
      }
    }
    return
  }

  const nodes = geoMoments.value
  if (nodes.length === 0) return

  const latlngs: [number, number][] = nodes.map((m) => [m.latitude as number, m.longitude as number])

  if (latlngs.length >= 2) {
    L.polyline(latlngs, {
      color: '#8f6a20',
      weight: 3,
      opacity: 0.85,
      dashArray: '7 6',
      lineJoin: 'round',
    }).addTo(overlayGroup)
  }

  nodes.forEach((m, idx) => {
    const isActive = m.id === props.activeMomentId
    const isEnd = idx === nodes.length - 1
    const pinClass = [
      'moment-pin',
      isActive ? 'moment-pin--active' : '',
      isEnd ? 'moment-pin--latest' : '',
    ]
      .filter(Boolean)
      .join(' ')

    const icon = L.divIcon({
      className: 'moment-pin-wrapper',
      html: `<span class="${pinClass}">${idx + 1}</span>`,
      iconSize: [26, 26],
      iconAnchor: [13, 13],
    })

    const marker = L.marker([m.latitude as number, m.longitude as number], { icon })
    const label = escapeHtml(m.location_name || m.city || '已标记地点')
    marker.bindTooltip(
      `<strong>${label}</strong><br/><span style="opacity:.75">${formatShortDate(m.happened_at)} · ${m.photos.length} 项媒体</span>`,
      { direction: 'top', offset: [0, -10] },
    )
    marker.on('click', () => {
      emit('select-moment', m.id)
    })
    marker.addTo(overlayGroup!)
  })

  if (shouldFitBounds) {
    if (latlngs.length === 1) {
      mapInstance.setView(latlngs[0], 11)
    } else {
      mapInstance.fitBounds(L.latLngBounds(latlngs), { padding: [36, 36], maxZoom: 12 })
    }
  }
}

function fitAll() {
  renderOverlays(true)
}

onMounted(() => {
  if (!mapEl.value) return
  const initialCenter: [number, number] = props.pickedCoords
    ? [props.pickedCoords.latitude, props.pickedCoords.longitude]
    : [35.0, 105.0]
  const initialZoom = props.pickedCoords ? 12 : 4

  mapInstance = L.map(mapEl.value, {
    center: initialCenter,
    zoom: initialZoom,
    zoomControl: true,
    attributionControl: true,
  })

  L.tileLayer('https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png', {
    attribution: '&copy; OpenStreetMap &copy; CARTO',
    maxZoom: 19,
  }).addTo(mapInstance)

  overlayGroup = L.layerGroup().addTo(mapInstance)

  if (props.pickerMode) {
    mapInstance.on('click', (ev: L.LeafletMouseEvent) => {
      const latitude = Number(ev.latlng.lat.toFixed(6))
      const longitude = Number(ev.latlng.lng.toFixed(6))
      emit('pick-coords', { latitude, longitude })
    })
  }

  renderOverlays(true)
})

watch(
  () => [props.moments, props.pickedCoords],
  () => {
    stopPlayback()
    renderOverlays(true)
  },
  { deep: true },
)

watch(
  () => props.activeMomentId,
  (id) => {
    renderOverlays(false)
    if (!id || !mapInstance) return
    const target = geoMoments.value.find((m) => m.id === id)
    if (target && target.latitude != null && target.longitude != null) {
      mapInstance.flyTo([target.latitude, target.longitude], 11, { duration: 0.6 })
    }
  },
)

onUnmounted(() => {
  stopPlayback()
  if (mapInstance) {
    mapInstance.remove()
    mapInstance = null
  }
  overlayGroup = null
})

defineExpose({
  invalidateSize: () => mapInstance?.invalidateSize(),
  fitAll,
})
</script>

<template>
  <div class="route-map-shell" :class="{ 'route-map-shell--picker': pickerMode }">
    <div v-if="!pickerMode" class="route-map-toolbar">
      <div class="route-map-summary">
        <span class="route-dot" aria-hidden="true"></span>
        <span>{{ geoMoments.length }} 个坐标节点已串联</span>
      </div>
      <div class="route-map-actions">
        <button
          v-if="geoMoments.length > 0"
          type="button"
          class="map-tool-btn"
          data-testid="route-playback-btn"
          @click="togglePlayback"
        >
          {{ isPlaying ? `暂停 (${playbackIndex + 1}/${geoMoments.length})` : '沿线回放' }}
        </button>
        <button
          v-if="geoMoments.length > 0"
          type="button"
          class="map-tool-btn map-tool-btn--ghost"
          @click="fitAll"
        >
          全景
        </button>
      </div>
    </div>

    <div v-else class="route-map-picker-hint">
      点击地图任意位置标记地点坐标
      <span v-if="pickedCoords">（{{ pickedCoords.latitude.toFixed(4) }}, {{ pickedCoords.longitude.toFixed(4) }}）</span>
    </div>

    <div ref="mapEl" class="route-map-canvas" aria-label="时空轨迹地图"></div>

    <div v-if="!pickerMode && geoMoments.length === 0" class="route-map-empty">
      暂无带定位坐标的时间节点，上传含 GPS 照片或在编辑时点选位置即可自动连线。
    </div>
  </div>
</template>

<style scoped>
.route-map-shell {
  position: relative;
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100%;
  min-height: 360px;
  border-radius: var(--radius-md);
  overflow: hidden;
  background: var(--color-surface-muted);
  border: 1px solid var(--color-border);
}

.route-map-shell--picker {
  min-height: 240px;
  height: 260px;
}

.route-map-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-sm);
  padding: 10px 14px;
  background: var(--color-surface);
  border-bottom: 1px solid var(--color-border);
  font-size: var(--text-xs);
  color: var(--color-ink-secondary);
}

.route-map-summary {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: var(--fw-medium);
}

.route-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--color-route);
}

.route-map-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.map-tool-btn {
  border: 1px solid var(--color-primary);
  background: var(--color-primary);
  color: var(--color-on-primary);
  border-radius: 999px;
  padding: 4px 12px;
  font-size: var(--text-xs);
  cursor: pointer;
  transition: opacity var(--dur-fast);
}

.map-tool-btn:hover {
  opacity: 0.9;
}

.map-tool-btn--ghost {
  background: transparent;
  color: var(--color-ink);
  border-color: var(--color-border-strong);
}

.route-map-picker-hint {
  padding: 8px 12px;
  font-size: var(--text-xs);
  color: var(--color-ink-secondary);
  background: var(--color-surface);
  border-bottom: 1px solid var(--color-border);
}

.route-map-canvas {
  flex: 1;
  width: 100%;
  min-height: 200px;
  z-index: 1;
}

.route-map-empty {
  position: absolute;
  left: 16px;
  right: 16px;
  bottom: 16px;
  z-index: 400;
  padding: 10px 14px;
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--color-surface) 92%, transparent);
  color: var(--color-ink-secondary);
  font-size: var(--text-xs);
  box-shadow: var(--shadow-soft);
}

:deep(.moment-pin-wrapper) {
  background: transparent;
  border: none;
}

:deep(.moment-pin) {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  background: var(--color-primary);
  color: var(--color-on-primary);
  font-size: 11px;
  font-weight: 600;
  border: 2px solid #fff;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.28);
  transition: transform 0.15s ease;
}

:deep(.moment-pin--latest) {
  background: var(--color-route-end);
}

:deep(.moment-pin--active) {
  background: var(--color-accent);
  color: var(--color-on-accent);
  transform: scale(1.28);
  box-shadow: 0 0 0 4px rgba(143, 106, 32, 0.3);
}

:global(html.dark) .route-map-canvas :deep(.leaflet-tile-pane) {
  filter: brightness(0.78) contrast(1.08) saturate(0.85);
}
</style>
