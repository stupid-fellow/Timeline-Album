import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import type { Moment } from '../../types'

enableAutoUnmount(afterEach)

const leafletState = vi.hoisted(() => ({
  polylines: [] as Array<{ latlngs: [number, number][] }>,
  markers: [] as Array<{ latlng: [number, number]; handlers: Record<string, () => void> }>,
  mapHandlers: {} as Record<string, (ev: any) => void>,
  flyTo: vi.fn(),
  fitBounds: vi.fn(),
  remove: vi.fn(),
  invalidateSize: vi.fn(),
}))

vi.mock('leaflet/dist/leaflet.css', () => ({}))
vi.mock('leaflet', () => {
  const mapObj = {
    setView: vi.fn().mockReturnThis(),
    flyTo: leafletState.flyTo,
    fitBounds: leafletState.fitBounds,
    remove: leafletState.remove,
    invalidateSize: leafletState.invalidateSize,
    on: vi.fn((event: string, fn: (ev: any) => void) => {
      leafletState.mapHandlers[event] = fn
      return mapObj
    }),
    off: vi.fn(),
  }
  const layerGroupObj = {
    addTo: vi.fn().mockReturnThis(),
    clearLayers: vi.fn(() => {
      leafletState.polylines.length = 0
      leafletState.markers.length = 0
    }),
  }
  const mockL = {
    map: vi.fn(() => mapObj),
    tileLayer: vi.fn(() => ({ addTo: vi.fn() })),
    layerGroup: vi.fn(() => layerGroupObj),
    polyline: vi.fn((latlngs: [number, number][]) => {
      leafletState.polylines.push({ latlngs })
      return { addTo: vi.fn().mockReturnThis() }
    }),
    divIcon: vi.fn((opts: any) => opts),
    marker: vi.fn((latlng: [number, number]) => {
      const entry = { latlng, handlers: {} as Record<string, () => void> }
      leafletState.markers.push(entry)
      const markerObj: any = {
        addTo: vi.fn().mockReturnThis(),
        bindTooltip: vi.fn().mockReturnThis(),
        on: vi.fn((ev: string, fn: () => void) => {
          entry.handlers[ev] = fn
          return markerObj
        }),
      }
      return markerObj
    }),
    latLngBounds: vi.fn((pts: [number, number][]) => ({ pts })),
  }
  return { default: mockL, ...mockL }
})

import MomentRouteMap from '../../components/MomentRouteMap.vue'

const sampleMoments: Moment[] = [
  {
    id: 2,
    happened_at: '2026-08-20T10:00:00Z',
    location_name: '杭州 · 西湖',
    address: '杭州市西湖区',
    city: '杭州市',
    province: '浙江省',
    latitude: 30.259,
    longitude: 120.148,
    note: '第二站',
    created_at: '2026-08-20T10:00:00Z',
    updated_at: '2026-08-20T10:00:00Z',
    photos: [],
  },
  {
    id: 3,
    happened_at: '2026-06-01T08:00:00Z',
    location_name: '家里阳台',
    address: '',
    city: '',
    province: '',
    latitude: null,
    longitude: null,
    note: '无坐标节点',
    created_at: '2026-06-01T08:00:00Z',
    updated_at: '2026-06-01T08:00:00Z',
    photos: [],
  },
  {
    id: 1,
    happened_at: '2025-11-01T09:00:00Z',
    location_name: '成都 · 宽窄巷子',
    address: '成都市青羊区',
    city: '成都市',
    province: '四川省',
    latitude: 30.663,
    longitude: 104.053,
    note: '第一站',
    created_at: '2025-11-01T09:00:00Z',
    updated_at: '2025-11-01T09:00:00Z',
    photos: [],
  },
]

describe('MomentRouteMap', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    leafletState.polylines.length = 0
    leafletState.markers.length = 0
    for (const k of Object.keys(leafletState.mapHandlers)) delete leafletState.mapHandlers[k]
  })

  it('draws a chronological polyline excluding coordinate-less moments and emits select-moment on marker click', async () => {
    const wrapper = mount(MomentRouteMap, {
      props: { moments: sampleMoments, activeMomentId: null },
    })
    await nextTick()

    expect(leafletState.markers).toHaveLength(2)
    expect(leafletState.polylines).toHaveLength(1)
    // 按时间升序：2025 成都 (id=1) -> 2026 杭州 (id=2)
    expect(leafletState.polylines[0].latlngs).toEqual([
      [30.663, 104.053],
      [30.259, 120.148],
    ])

    leafletState.markers[1].handlers.click()
    expect(wrapper.emitted('select-moment')?.[0]).toEqual([2])
  })

  it('steps chronologically along the route during playback and stops when paused', async () => {
    vi.useFakeTimers()
    const wrapper = mount(MomentRouteMap, {
      props: { moments: sampleMoments, activeMomentId: null },
    })
    await nextTick()

    const playBtn = wrapper.get('[data-testid="route-playback-btn"]')
    await playBtn.trigger('click')
    expect(wrapper.emitted('select-moment')?.[0]).toEqual([1])

    await vi.advanceTimersByTimeAsync(1800)
    expect(wrapper.emitted('select-moment')?.[1]).toEqual([2])

    await playBtn.trigger('click')
    vi.useRealTimers()
  })

  it('emits pick-coords when clicking map in pickerMode', async () => {
    const wrapper = mount(MomentRouteMap, {
      props: { moments: [], activeMomentId: null, pickerMode: true, pickedCoords: null },
    })
    await nextTick()

    leafletState.mapHandlers.click?.({ latlng: { lat: 31.2304, lng: 121.4737 } })
    expect(wrapper.emitted('pick-coords')?.[0]).toEqual([{ latitude: 31.2304, longitude: 121.4737 }])
  })
})
