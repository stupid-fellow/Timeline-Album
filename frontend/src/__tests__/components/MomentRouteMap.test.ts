import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import type { Moment } from '../../types'
import { gcj02ToWgs84, wgs84ToGcj02 } from '../../utils/coords'

enableAutoUnmount(afterEach)

const leafletState = vi.hoisted(() => ({
  tileUrls: [] as string[],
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
    tileLayer: vi.fn((url: string) => {
      leafletState.tileUrls.push(url)
      return { addTo: vi.fn().mockReturnThis(), remove: vi.fn() }
    }),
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
    leafletState.tileUrls.length = 0
    leafletState.polylines.length = 0
    leafletState.markers.length = 0
    for (const k of Object.keys(leafletState.mapHandlers)) delete leafletState.mapHandlers[k]
  })

  it('uses global keyless ArcGIS World Street tiles (WGS-84) by default for overseas & China travel, and converts to GCJ-02 when switching to Amap', async () => {
    const overseasAndChina: Moment[] = [
      ...sampleMoments,
      {
        id: 4,
        happened_at: '2026-11-28T09:00:00Z',
        location_name: '意大利 · 托斯卡纳',
        address: 'Toscana, Italia',
        city: 'Firenze',
        province: 'Toscana',
        latitude: 43.7711,
        longitude: 11.2486,
        note: '海外行程',
        created_at: '2026-11-28T09:00:00Z',
        updated_at: '2026-11-28T09:00:00Z',
        photos: [],
      },
    ]
    const wrapper = mount(MomentRouteMap, {
      props: { moments: overseasAndChina, activeMomentId: null },
    })
    await nextTick()

    expect(leafletState.tileUrls[0]).toContain('server.arcgisonline.com')
    expect(leafletState.tileUrls[0]).toContain('World_Street_Map')
    expect(leafletState.tileUrls[0]).not.toContain('cartocdn.com')
    expect(leafletState.markers).toHaveLength(3)
    expect(leafletState.polylines).toHaveLength(1)

    // 默认全球底图直接使用标准 WGS-84 坐标，国内与海外坐标均无偏移
    expect(leafletState.polylines[0].latlngs).toEqual([
      [30.663, 104.053],
      [30.259, 120.148],
      [43.7711, 11.2486],
    ])

    // 点击标点触发节点定位
    leafletState.markers[1].handlers.click()
    expect(wrapper.emitted('select-moment')?.[0]).toEqual([2])

    // 切换到国内高德底图时，国内点自动转为 GCJ-02，海外点保持不变
    await wrapper.get('[data-testid="tile-switch-amap"]').trigger('click')
    expect(leafletState.tileUrls[leafletState.tileUrls.length - 1]).toContain('autonavi.com')
    const p1 = wgs84ToGcj02(30.663, 104.053)
    expect(leafletState.polylines[0].latlngs[0][0]).toBeCloseTo(p1.latitude, 5)
    expect(leafletState.polylines[0].latlngs[2]).toEqual([43.7711, 11.2486])

    // 切换到 OSM 底图后恢复标准 WGS-84 坐标
    await wrapper.get('[data-testid="tile-switch-osm"]').trigger('click')
    expect(leafletState.tileUrls[leafletState.tileUrls.length - 1]).toContain('openstreetmap.org')
    expect(leafletState.polylines[0].latlngs).toEqual([
      [30.663, 104.053],
      [30.259, 120.148],
      [43.7711, 11.2486],
    ])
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

  it('picks WGS-84 directly on global tiles and converts GCJ-02 back to WGS-84 after switching to Amap in pickerMode', async () => {
    const wrapper = mount(MomentRouteMap, {
      props: { moments: [], activeMomentId: null, pickerMode: true, pickedCoords: null },
    })
    await nextTick()

    leafletState.mapHandlers.click?.({ latlng: { lat: 43.7711, lng: 11.2486 } })
    expect(wrapper.emitted('pick-coords')?.[0]).toEqual([{ latitude: 43.7711, longitude: 11.2486 }])

    await wrapper.get('[data-testid="tile-switch-amap"]').trigger('click')
    leafletState.mapHandlers.click?.({ latlng: { lat: 31.2304, lng: 121.4737 } })
    const expected = gcj02ToWgs84(31.2304, 121.4737)
    expect(wrapper.emitted('pick-coords')?.[1]).toEqual([expected])
  })
})
