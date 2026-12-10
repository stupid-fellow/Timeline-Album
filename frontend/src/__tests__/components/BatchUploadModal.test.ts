import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'

vi.mock('element-plus', async (importOriginal) => {
  const actual = await importOriginal<any>()
  return {
    ...actual,
    ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  }
})

vi.mock('../../utils/exifClient', () => ({
  extractClientExif: vi.fn(),
}))

vi.mock('../../api/moments', () => ({
  planBatchUpload: vi.fn(),
  createMoment: vi.fn(),
  uploadMomentMedia: vi.fn(),
}))

vi.mock('../../api/amap', () => ({
  searchPoi: vi.fn(),
}))

import BatchUploadModal from '../../components/BatchUploadModal.vue'
import { extractClientExif } from '../../utils/exifClient'
import { createMoment, planBatchUpload, uploadMomentMedia } from '../../api/moments'

enableAutoUnmount(afterEach)

describe('BatchUploadModal', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('groups selected photos via batch-plan, reuses matched existing moment, and creates new moment for new group', async () => {
    vi.mocked(extractClientExif)
      .mockResolvedValueOnce({
        takenAtIso: '2026-12-09T09:02:00.000Z',
        localDay: '2026-12-09',
        latitude: 29.6321,
        longitude: 94.3717,
        timeSource: 'exif',
        hasExifTime: true,
        hasExifGps: true,
        fileLastModifiedIso: '2026-12-09T09:02:00.000Z',
      })
      .mockResolvedValueOnce({
        takenAtIso: '2026-11-28T10:00:00.000Z',
        localDay: '2026-11-28',
        latitude: 43.7711,
        longitude: 11.2486,
        timeSource: 'exif',
        hasExifTime: true,
        hasExifGps: true,
        fileLastModifiedIso: '2026-11-28T10:00:00.000Z',
      })
      .mockResolvedValueOnce({
        takenAtIso: '2026-11-28T10:15:00.000Z',
        localDay: '2026-11-28',
        latitude: 43.772,
        longitude: 11.249,
        timeSource: 'exif',
        hasExifTime: true,
        hasExifGps: true,
        fileLastModifiedIso: '2026-11-28T10:15:00.000Z',
      })

    vi.mocked(planBatchUpload).mockImplementation(async (payload) => {
      const [id0, id1, id2] = payload.items.map((i) => i.client_id)
      return {
        data: {
          total_items: 3,
          total_clusters: 2,
          clusters: [
            {
              cluster_id: 'c-1',
              day_key: '2026-12-09',
              happened_at: '2026-12-09T09:02:00+00:00',
              location_name: '迎宾大道',
              address: '西藏自治区林芝市迎宾大道',
              city: '林芝市',
              province: '西藏自治区',
              latitude: 29.6321,
              longitude: 94.3717,
              matched_moment_id: 99,
              matched_moment_label: '迎宾大道',
              missing_time: false,
              missing_location: false,
              client_ids: [id0],
            },
            {
              cluster_id: 'c-2',
              day_key: '2026-11-28',
              happened_at: '2026-11-28T10:00:00+00:00',
              location_name: '托斯卡纳',
              address: 'Toscana, Italia',
              city: 'Firenze',
              province: 'Toscana',
              latitude: 43.7715,
              longitude: 11.2488,
              matched_moment_id: null,
              matched_moment_label: null,
              missing_time: false,
              missing_location: false,
              client_ids: [id1, id2],
            },
          ],
        },
      } as any
    })

    vi.mocked(createMoment).mockResolvedValue({ data: { id: 201 } } as any)
    vi.mocked(uploadMomentMedia).mockResolvedValue({ data: { id: 1 } } as any)

    const wrapper = mount(BatchUploadModal, {
      props: { visible: true },
      global: { stubs: { ElIcon: true } },
    })

    const f1 = new File(['1'], 'lz1.jpg', { type: 'image/jpeg' })
    const f2 = new File(['2'], 'it1.jpg', { type: 'image/jpeg' })
    const f3 = new File(['3'], 'it2.jpg', { type: 'image/jpeg' })

    const dropzone = wrapper.get('[data-testid="batch-dropzone"]')
    await dropzone.trigger('drop', {
      dataTransfer: { files: [f1, f2, f3] },
    })
    await flushPromises()

    expect(planBatchUpload).toHaveBeenCalledTimes(1)
    expect(wrapper.findAll('[data-testid^="batch-cluster-"]')).toHaveLength(2)
    expect(wrapper.text()).toContain('迎宾大道')
    expect(wrapper.text()).toContain('托斯卡纳')
    expect(wrapper.text()).toContain('合并到已有节点')

    await wrapper.get('[data-testid="batch-submit-btn"]').trigger('click')
    await flushPromises()

    // 第一组匹配到已有节点 99，不重复新建 Moment；第二组新建 Moment 201
    expect(createMoment).toHaveBeenCalledTimes(1)
    expect(createMoment).toHaveBeenCalledWith(
      expect.objectContaining({
        location_name: '托斯卡纳',
        latitude: 43.7715,
        longitude: 11.2488,
      }),
    )

    expect(uploadMomentMedia).toHaveBeenCalledTimes(3)
    expect(uploadMomentMedia).toHaveBeenNthCalledWith(1, 99, f1, expect.any(Object))
    expect(uploadMomentMedia).toHaveBeenNthCalledWith(2, 201, f2, expect.any(Object))
    expect(uploadMomentMedia).toHaveBeenNthCalledWith(3, 201, f3, expect.any(Object))
    expect(wrapper.emitted('saved')).toHaveLength(1)
  })

  it('singles out and alerts photos missing EXIF time or GPS info, and allows moving them into another group', async () => {
    const { ElMessage } = await import('element-plus')
    vi.mocked(extractClientExif)
      .mockResolvedValueOnce({
        takenAtIso: '2026-11-28T10:00:00.000Z',
        localDay: '2026-11-28',
        latitude: 43.7711,
        longitude: 11.2486,
        timeSource: 'exif',
        hasExifTime: true,
        hasExifGps: true,
        fileLastModifiedIso: '2026-11-28T10:00:00.000Z',
      })
      .mockResolvedValueOnce({
        takenAtIso: null,
        localDay: null,
        latitude: null,
        longitude: null,
        timeSource: 'none',
        hasExifTime: false,
        hasExifGps: false,
        fileLastModifiedIso: '2026-12-10T01:00:00.000Z',
      })

    vi.mocked(planBatchUpload).mockImplementation(async (payload) => {
      const [idGood, idNoInfo] = payload.items.map((i) => i.client_id)
      return {
        data: {
          total_items: 2,
          total_clusters: 2,
          clusters: [
            {
              cluster_id: 'c-1',
              day_key: '2026-11-28',
              happened_at: '2026-11-28T10:00:00+00:00',
              location_name: '托斯卡纳',
              address: 'Toscana, Italia',
              city: 'Firenze',
              province: 'Toscana',
              latitude: 43.7711,
              longitude: 11.2486,
              matched_moment_id: null,
              matched_moment_label: null,
              missing_time: false,
              missing_location: false,
              client_ids: [idGood],
            },
            {
              cluster_id: 'c-2',
              day_key: 'unknown',
              happened_at: '2026-12-10T01:00:00+00:00',
              location_name: '',
              address: '',
              city: '',
              province: '',
              latitude: null,
              longitude: null,
              matched_moment_id: null,
              matched_moment_label: null,
              missing_time: true,
              missing_location: true,
              client_ids: [idNoInfo],
            },
          ],
        },
      } as any
    })

    const wrapper = mount(BatchUploadModal, {
      props: { visible: true },
      global: { stubs: { ElIcon: true } },
    })

    const fGood = new File(['1'], 'italy.jpg', { type: 'image/jpeg' })
    const fNoInfo = new File(['2'], 'wechat_stripped.jpg', { type: 'image/jpeg' })

    await wrapper.get('[data-testid="batch-dropzone"]').trigger('drop', {
      dataTransfer: { files: [fGood, fNoInfo] },
    })
    await flushPromises()

    // 必须显式弹出告警横幅和提示，并列出缺失信息的文件名
    const banner = wrapper.get('[data-testid="missing-info-banner"]')
    expect(banner.text()).toContain('wechat_stripped.jpg')
    expect(ElMessage.warning).toHaveBeenCalled()

    // 缺失信息的分组自动置顶，便于用户第一时间看到并处理
    const cards = wrapper.findAll('[data-testid^="batch-cluster-"]')
    expect(cards).toHaveLength(2)
    expect(cards[0].attributes('data-missing-info')).toBe('true')
    expect(cards[0].text()).toContain('wechat_stripped.jpg')
  })
})
