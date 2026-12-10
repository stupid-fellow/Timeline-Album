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
  restoreFromWebDav: vi.fn(),
}))

import WebDavSyncSection from '../../components/WebDavSyncSection.vue'
import {
  getWebDavConfig,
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
})
