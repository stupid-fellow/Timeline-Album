import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'

vi.mock('element-plus', async (importOriginal) => {
  const actual = await importOriginal<any>()
  return {
    ...actual,
    ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
    ElMessageBox: { confirm: vi.fn(() => Promise.resolve()) },
  }
})

vi.mock('../../api/webdav', () => ({
  getWebDavConfig: vi.fn(),
  saveWebDavConfig: vi.fn(),
  testWebDavConnection: vi.fn(),
  triggerWebDavSync: vi.fn(),
  getWebDavProgress: vi.fn(),
  cancelWebDavSync: vi.fn(),
  restoreFromWebDav: vi.fn(),
}))

import WebDavSyncSection from '../../components/WebDavSyncSection.vue'
import {
  cancelWebDavSync,
  getWebDavConfig,
  getWebDavProgress,
  restoreFromWebDav,
  saveWebDavConfig,
  testWebDavConnection,
  triggerWebDavSync,
} from '../../api/webdav'
import { ElMessage } from 'element-plus'

enableAutoUnmount(afterEach)

describe('WebDavSyncSection', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(getWebDavConfig).mockResolvedValue({
      data: {
        enabled: true,
        server_url: 'https://dav.jianguoyun.com/dav/',
        username: 'me@example.com',
        has_password: true,
        remote_path: '/时光相册',
        auto_sync_interval_minutes: 60,
        sync_on_change: true,
        sync_media: true,
        sync_delete: false,
        last_sync_at: '2026-12-10T03:00:00+00:00',
        last_sync_status: 'success',
        last_sync_message: '已同步 3 条时光记录、1 次旅行；上传 2 个新增媒体文件（跳过 5 个未变更）',
        last_sync_uploaded_files: 2,
        last_sync_skipped_files: 5,
      },
    } as any)
    vi.mocked(getWebDavProgress).mockResolvedValue({
      data: {
        running: false,
        phase: 'idle',
        total_files: 0,
        completed_files: 0,
        uploaded_files: 0,
        skipped_files: 0,
        failed_files: 0,
        current_file: '',
        current_file_sent: 0,
        current_file_size: 0,
        speed_bps: 0,
        errors: [],
        last_sync_status: 'success',
        last_sync_message: '已同步',
        last_sync_at: '2026-12-10T03:00:00+00:00',
        last_sync_uploaded_files: 2,
        last_sync_skipped_files: 5,
      },
    } as any)
  })

  it('loads saved config, tests connection, saves settings, syncs immediately, and restores from WebDAV', async () => {
    vi.mocked(testWebDavConnection).mockResolvedValue({
      data: { ok: true, message: '连接成功，远端目录 /时光相册 已就绪' },
    } as any)
    vi.mocked(saveWebDavConfig).mockResolvedValue({
      data: {
        enabled: true,
        server_url: 'https://dav.jianguoyun.com/dav/',
        username: 'me@example.com',
        has_password: true,
        remote_path: '/时光相册',
        auto_sync_interval_minutes: 60,
        sync_on_change: true,
        sync_media: true,
        sync_delete: false,
        last_sync_at: '2026-12-10T03:00:00+00:00',
        last_sync_status: 'success',
        last_sync_message: '已同步',
        last_sync_uploaded_files: 2,
        last_sync_skipped_files: 5,
      },
    } as any)
    vi.mocked(triggerWebDavSync).mockResolvedValue({
      data: {
        status: 'success',
        message: '已同步 3 条时光记录、1 次旅行；上传 1 个新增媒体文件（跳过 6 个未变更）',
        uploaded_files: 1,
        skipped_files: 6,
        deleted_files: 0,
        synced_moments: 3,
        synced_trips: 1,
        last_sync_at: '2026-12-10T03:45:00+00:00',
      },
    } as any)
    vi.mocked(restoreFromWebDav).mockResolvedValue({
      data: {
        status: 'success',
        message: '恢复完成：新增 1 条时光记录、0 次旅行，拉取 2 个媒体文件',
        restored_moments: 1,
        restored_trips: 0,
        restored_media_files: 2,
        skipped_media_files: 5,
      },
    } as any)

    const wrapper = mount(WebDavSyncSection, {
      global: { stubs: { ElIcon: true } },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('WebDAV 自动同步')
    expect(wrapper.text()).toContain('上传 2 个新增媒体文件')

    await wrapper.get('[data-testid="webdav-test-btn"]').trigger('click')
    await flushPromises()
    expect(testWebDavConnection).toHaveBeenCalledTimes(1)
    expect(ElMessage.success).toHaveBeenCalledWith('连接成功，远端目录 /时光相册 已就绪')

    await wrapper.get('[data-testid="webdav-save-btn"]').trigger('click')
    await flushPromises()
    expect(saveWebDavConfig).toHaveBeenCalledWith(
      expect.objectContaining({
        enabled: true,
        server_url: 'https://dav.jianguoyun.com/dav/',
        remote_path: '/时光相册',
        sync_on_change: true,
        sync_media: true,
      }),
    )

    await wrapper.get('[data-testid="webdav-sync-btn"]').trigger('click')
    await flushPromises()
    expect(triggerWebDavSync).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('上传 1 个新增媒体文件')

    await wrapper.get('[data-testid="webdav-restore-btn"]').trigger('click')
    await flushPromises()
    expect(restoreFromWebDav).toHaveBeenCalledTimes(1)
  })

  it('displays live video upload progress and supports cancelling an active sync', async () => {
    vi.mocked(triggerWebDavSync).mockResolvedValue({
      data: {
        status: 'running',
        message: '已在后台开始同步，请查看下方实时进度',
        uploaded_files: 0,
        skipped_files: 0,
        deleted_files: 0,
        synced_moments: 0,
        synced_trips: 0,
        last_sync_at: null,
      },
    } as any)
    vi.mocked(getWebDavProgress)
      .mockResolvedValueOnce({
        data: { running: false, phase: 'idle', total_files: 0, completed_files: 0, uploaded_files: 0, skipped_files: 0, failed_files: 0, current_file: '', current_file_sent: 0, current_file_size: 0, speed_bps: 0, errors: [], last_sync_status: 'success', last_sync_message: '', last_sync_at: null, last_sync_uploaded_files: 0, last_sync_skipped_files: 0 },
      } as any)
      .mockResolvedValueOnce({
        data: {
          running: true,
          phase: 'uploading',
          total_files: 10,
          completed_files: 8,
          uploaded_files: 8,
          skipped_files: 0,
          failed_files: 0,
          current_file: 'photos/2026-11-28_林芝/VID_001.mp4',
          current_file_sent: 50 * 1024 * 1024,
          current_file_size: 100 * 1024 * 1024,
          speed_bps: 2 * 1024 * 1024,
          errors: [],
          last_sync_status: 'running',
          last_sync_message: '',
          last_sync_at: null,
          last_sync_uploaded_files: 8,
          last_sync_skipped_files: 0,
        },
      } as any)
      .mockResolvedValueOnce({
        data: {
          running: false,
          phase: 'cancelled',
          total_files: 10,
          completed_files: 8,
          uploaded_files: 8,
          skipped_files: 0,
          failed_files: 0,
          current_file: '',
          current_file_sent: 0,
          current_file_size: 0,
          speed_bps: 0,
          errors: [],
          last_sync_status: 'cancelled',
          last_sync_message: '已手动停止同步（已保留本次成功上传的 8 个文件进度，下次将自动续传）',
          last_sync_at: null,
          last_sync_uploaded_files: 8,
          last_sync_skipped_files: 0,
        },
      } as any)
    vi.mocked(cancelWebDavSync).mockResolvedValue({
      data: { cancelled: true, message: '已发送停止信号，正在保存已完成文件的断点进度...' },
    } as any)

    const wrapper = mount(WebDavSyncSection, {
      global: { stubs: { ElIcon: true } },
    })
    await flushPromises()

    await wrapper.get('[data-testid="webdav-sync-btn"]').trigger('click')
    await flushPromises()

    expect(triggerWebDavSync).toHaveBeenCalledWith({ background: true })
    expect(wrapper.find('[data-testid="webdav-live-progress"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('VID_001.mp4')
    expect(wrapper.text()).toContain('50.0 MB / 100.0 MB')
    expect(wrapper.text()).toContain('2.0 MB/s')

    await wrapper.get('[data-testid="webdav-cancel-btn"]').trigger('click')
    await flushPromises()
    expect(cancelWebDavSync).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('已手动停止同步')
  })
})
