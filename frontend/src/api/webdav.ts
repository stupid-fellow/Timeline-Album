import request from './request'
import type {
  WebDavCancelResponse,
  WebDavConfigResponse,
  WebDavConfigUpdatePayload,
  WebDavProgressResponse,
  WebDavRestoreResponse,
  WebDavSyncResponse,
  WebDavTestResponse,
} from '../types'

export function getWebDavConfig() {
  return request.get<WebDavConfigResponse>('/webdav/config')
}

export function saveWebDavConfig(payload: WebDavConfigUpdatePayload) {
  return request.put<WebDavConfigResponse>('/webdav/config', payload)
}

export function testWebDavConnection(payload: {
  server_url: string
  username: string
  password?: string
  remote_path: string
}) {
  return request.post<WebDavTestResponse>('/webdav/test', payload, {
    timeout: 30000,
  })
}

export function triggerWebDavSync(options?: { background?: boolean }) {
  return request.post<WebDavSyncResponse>('/webdav/sync', undefined, {
    params: options?.background ? { background: true } : undefined,
    timeout: options?.background ? 30000 : 0,
  })
}

export function getWebDavProgress() {
  return request.get<WebDavProgressResponse>('/webdav/progress', {
    timeout: 15000,
  })
}

export function cancelWebDavSync() {
  return request.post<WebDavCancelResponse>('/webdav/cancel', undefined, {
    timeout: 15000,
  })
}

export function restoreFromWebDav() {
  return request.post<WebDavRestoreResponse>('/webdav/restore', undefined, {
    timeout: 0,
  })
}
