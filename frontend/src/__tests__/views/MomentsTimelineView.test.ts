import { defineComponent } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'

enableAutoUnmount(afterEach)

const mockRouterPush = vi.hoisted(() => vi.fn())
vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal<any>()
  return {
    ...actual,
    useRouter: () => ({ push: mockRouterPush }),
  }
})

const apiMocks = vi.hoisted(() => ({
  getMoments: vi.fn(),
  inspectExif: vi.fn(),
  reverseGeocode: vi.fn(),
  createMoment: vi.fn(),
  updateMoment: vi.fn(),
  deleteMoment: vi.fn(),
  uploadMomentMedia: vi.fn(),
  deleteMomentMedia: vi.fn(),
  getConfig: vi.fn(),
}))

vi.mock('../../api/moments', () => ({
  getMoments: apiMocks.getMoments,
  inspectExif: apiMocks.inspectExif,
  reverseGeocode: apiMocks.reverseGeocode,
  createMoment: apiMocks.createMoment,
  updateMoment: apiMocks.updateMoment,
  deleteMoment: apiMocks.deleteMoment,
  uploadMomentMedia: apiMocks.uploadMomentMedia,
  deleteMomentMedia: apiMocks.deleteMomentMedia,
}))

vi.mock('../../api/config', () => ({
  getConfig: apiMocks.getConfig,
}))

vi.mock('../../api/amap', () => ({
  searchPoi: vi.fn().mockResolvedValue({ data: [] }),
}))

vi.mock('element-plus', async (importOriginal) => {
  const actual = await importOriginal<any>()
  return {
    ...actual,
    ElMessage: {
      success: vi.fn(),
      warning: vi.fn(),
      error: vi.fn(),
    },
    ElMessageBox: {
      confirm: vi.fn().mockResolvedValue('confirm'),
    },
  }
})

const MomentRouteMapStub = defineComponent({
  name: 'MomentRouteMap',
  props: ['moments', 'activeMomentId', 'pickerMode', 'pickedCoords'],
  emits: ['select-moment', 'pick-coords'],
  template: '<div class="route-map-stub" :data-active-id="activeMomentId ?? \'\'" />',
})

const AuthenticatedImageStub = defineComponent({
  name: 'AuthenticatedImage',
  props: ['src', 'alt'],
  template: '<img class="auth-img-stub" :src="src" :alt="alt" />',
})

const PhotoViewerStub = defineComponent({
  name: 'PhotoViewer',
  props: ['photos', 'index', 'visible'],
  template: '<div v-if="visible" class="photo-viewer-stub" />',
})

import MomentsTimelineView from '../../views/MomentsTimelineView.vue'
import MomentUploadModal from '../../components/MomentUploadModal.vue'

const sampleListResponse = {
  data: {
    items: [
      {
        id: 11,
        happened_at: '2026-08-20T10:30:00Z',
        location_name: '杭州 · 西湖断桥',
        address: '浙江省杭州市西湖区',
        city: '杭州市',
        province: '浙江省',
        latitude: 30.259,
        longitude: 120.148,
        note: '晚霞很美',
        created_at: '2026-08-20T10:30:00Z',
        updated_at: '2026-08-20T10:30:00Z',
        photos: [
          {
            id: 101,
            location_id: null,
            moment_id: 11,
            original_url: '/api/photos/101/original',
            thumbnail_url: '/api/photos/101/thumbnail',
            file_name: 'sunset.jpg',
            file_size: 2048,
            media_type: 'image',
            has_thumbnail: true,
            created_at: '2026-08-20T10:30:00Z',
          },
          {
            id: 102,
            location_id: null,
            moment_id: 11,
            original_url: '/api/photos/102/original',
            thumbnail_url: '',
            stream_url: '/api/photos/102/stream?token=tok',
            file_name: 'wave.mp4',
            file_size: 409600,
            media_type: 'video',
            duration: 15,
            has_thumbnail: false,
            created_at: '2026-08-20T10:30:00Z',
          },
        ],
      },
    ],
    total: 1,
    years: [2026],
    recent_locations: [
      {
        location_name: '杭州 · 西湖断桥',
        address: '浙江省杭州市西湖区',
        city: '杭州市',
        province: '浙江省',
        latitude: 30.259,
        longitude: 120.148,
      },
    ],
  },
}

describe('MomentsTimelineView & MomentUploadModal', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    apiMocks.getMoments.mockResolvedValue(sampleListResponse)
    apiMocks.getConfig.mockResolvedValue({
      amap_key: '',
      amap_security_code: '',
      amap_configured: false,
      allow_registration: true,
      max_image_size: 20 * 1024 * 1024,
      max_video_size: 2 * 1024 * 1024 * 1024,
    })
  })

  it('renders chronological timeline nodes with time, location pill, image/video media, and syncs active node with map', async () => {
    const wrapper = mount(MomentsTimelineView, {
      global: {
        stubs: {
          MomentRouteMap: MomentRouteMapStub,
          AuthenticatedImage: AuthenticatedImageStub,
          PhotoViewer: PhotoViewerStub,
          ElIcon: true,
        },
      },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('2026年08月')
    expect(wrapper.text()).toContain('杭州 · 西湖断桥')
    expect(wrapper.text()).toContain('晚霞很美')
    expect(wrapper.text()).toContain('00:15')

    await wrapper.get('[data-testid="location-pill-11"]').trigger('click')
    expect(wrapper.get('.route-map-stub').attributes('data-active-id')).toBe('11')
  })

  it('inspects EXIF for images, skips EXIF pre-upload for videos, and retries only failed uploads without duplicating moment', async () => {
    apiMocks.inspectExif.mockResolvedValue({
      data: {
        taken_at: '2026-05-01T14:20:00',
        latitude: 30.259,
        longitude: 120.148,
        geocode: {
          location_name: '西湖断桥',
          address: '浙江省杭州市西湖区',
          city: '杭州市',
          province: '浙江省',
        },
      },
    })
    apiMocks.createMoment.mockResolvedValue({ data: { id: 88 } })
    apiMocks.uploadMomentMedia
      .mockResolvedValueOnce({ data: { id: 1 } })
      .mockRejectedValueOnce(new Error('network timeout'))
      .mockResolvedValueOnce({ data: { id: 2 } })

    const wrapper = mount(MomentUploadModal, {
      props: {
        visible: true,
        editingMoment: null,
        recentLocations: [],
        amapConfigured: false,
        maxImageSize: 20 * 1024 * 1024,
        maxVideoSize: 2 * 1024 * 1024 * 1024,
      },
      global: {
        stubs: { MomentRouteMap: MomentRouteMapStub, ElIcon: true },
      },
    })

    // 1. 先选一个纯视频：不能触发 inspectExif（防止 2GB 视频重复上传）
    const videoFile = new File([new Uint8Array(64)], 'clip.mp4', { type: 'video/mp4' })
    const input = wrapper.get<HTMLInputElement>('[data-testid="media-file-input"]')
    Object.defineProperty(input.element, 'files', { value: [videoFile], configurable: true })
    await input.trigger('change')
    await flushPromises()
    expect(apiMocks.inspectExif).not.toHaveBeenCalled()

    // 2. 再选一张图片：应触发 inspectExif 并自动回填地点
    const imgFile = new File([new Uint8Array(64)], 'pic.jpg', { type: 'image/jpeg' })
    Object.defineProperty(input.element, 'files', { value: [imgFile], configurable: true })
    await input.trigger('change')
    await flushPromises()
    expect(apiMocks.inspectExif).toHaveBeenCalledOnce()
    expect((wrapper.get<HTMLInputElement>('[data-testid="location-name-input"]').element).value).toBe('西湖断桥')

    // 3. 提交：第 1 个文件成功，第 2 个失败；再次点击提交只重试失败项且不再调用 createMoment
    await wrapper.get('[data-testid="submit-moment-btn"]').trigger('click')
    await flushPromises()
    expect(apiMocks.createMoment).toHaveBeenCalledTimes(1)
    expect(apiMocks.uploadMomentMedia).toHaveBeenCalledTimes(2)
    expect(wrapper.emitted('saved')).toBeUndefined()

    await wrapper.get('[data-testid="submit-moment-btn"]').trigger('click')
    await flushPromises()
    expect(apiMocks.createMoment).toHaveBeenCalledTimes(1)
    expect(apiMocks.uploadMomentMedia).toHaveBeenCalledTimes(3)
    expect(wrapper.emitted('saved')).toHaveLength(1)
  })

  it('emits saved on cancel when existing media was deleted in edit mode', async () => {
    apiMocks.deleteMomentMedia.mockResolvedValue({ data: { message: '删除成功' } })
    const wrapper = mount(MomentUploadModal, {
      props: {
        visible: true,
        editingMoment: sampleListResponse.data.items[0] as any,
        recentLocations: [],
        amapConfigured: false,
        maxImageSize: 20 * 1024 * 1024,
        maxVideoSize: 2 * 1024 * 1024 * 1024,
      },
      global: {
        stubs: {
          MomentRouteMap: MomentRouteMapStub,
          AuthenticatedImage: AuthenticatedImageStub,
          ElIcon: true,
        },
      },
    })

    await wrapper.findAll('.thumb-remove')[0].trigger('click')
    await flushPromises()
    expect(apiMocks.deleteMomentMedia).toHaveBeenCalledWith(11, 101)

    await wrapper.get('.btn-secondary').trigger('click')
    expect(wrapper.emitted('saved')).toHaveLength(1)
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('shows a clear hint for no-EXIF photos and auto-geocodes when picking coordinates on map', async () => {
    apiMocks.inspectExif.mockResolvedValueOnce({
      data: { taken_at: null, latitude: null, longitude: null, geocode: null },
    })
    apiMocks.reverseGeocode.mockResolvedValueOnce({
      data: { location_name: '白堤', address: '杭州市西湖区白堤', city: '杭州市', province: '浙江省' },
    })
    const wrapper = mount(MomentUploadModal, {
      props: {
        visible: true,
        editingMoment: null,
        recentLocations: [],
        amapConfigured: false,
        maxImageSize: 20 * 1024 * 1024,
        maxVideoSize: 2 * 1024 * 1024 * 1024,
      },
      global: { stubs: { MomentRouteMap: MomentRouteMapStub, ElIcon: true } },
    })

    // 即使未配 AMAP_KEY，地点关键词搜索框也始终可用
    expect(wrapper.find('[data-testid="poi-search-input"]').exists()).toBe(true)

    const wechatImg = new File([new Uint8Array(64)], '微信图片.jpg', { type: 'image/jpeg' })
    const input = wrapper.get<HTMLInputElement>('[data-testid="media-file-input"]')
    Object.defineProperty(input.element, 'files', { value: [wechatImg], configurable: true })
    await input.trigger('change')
    await flushPromises()
    expect(wrapper.text()).toContain('未包含 EXIF')

    // 展开迷你地图点选后自动反查并回填中文地点
    await wrapper.get('.coords-actions .link-btn').trigger('click')
    wrapper.findComponent(MomentRouteMapStub).vm.$emit('pick-coords', { latitude: 30.259, longitude: 120.148 })
    await flushPromises()
    expect(apiMocks.reverseGeocode).toHaveBeenCalledWith(30.259, 120.148)
    expect(wrapper.get<HTMLInputElement>('[data-testid="location-name-input"]').element.value).toBe('白堤')
  })

  it('displays trip badge for synced trip_location items and routes edit to trip edit page', async () => {
    apiMocks.getMoments.mockResolvedValueOnce({
      data: {
        items: [
          {
            id: -7,
            source: 'trip_location',
            trip_id: 3,
            trip_title: '措木及日',
            location_id: 7,
            happened_at: '2026-11-08T12:00:00Z',
            location_name: '措木及日游客中心',
            address: '西藏自治区林芝市',
            city: '林芝市',
            province: '西藏自治区',
            latitude: 29.680261,
            longitude: 94.374678,
            note: null,
            created_at: '2026-11-08T12:00:00Z',
            updated_at: '2026-11-08T12:00:00Z',
            photos: [],
          },
        ],
        total: 1,
        years: [2026],
        recent_locations: [],
      },
    })

    const wrapper = mount(MomentsTimelineView, {
      global: {
        stubs: {
          MomentRouteMap: MomentRouteMapStub,
          AuthenticatedImage: AuthenticatedImageStub,
          PhotoViewer: PhotoViewerStub,
          ElIcon: true,
        },
      },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('措木及日')
    await wrapper.get('[data-testid="trip-badge-3"]').trigger('click')
    expect(mockRouterPush).toHaveBeenCalledWith('/trips/3')
  })
})
