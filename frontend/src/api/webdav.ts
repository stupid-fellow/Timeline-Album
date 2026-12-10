import request from './request'
import type {
  WebDavConfigResponse,
  WebDavConfigUpdatePayload,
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

export function triggerWebDavSync() {
  return request.post<WebDavSyncResponse>('/webdav/sync', undefined, {
    timeout: 0,
  })
}

export function restoreFromWebDav() {
  return request.post<WebDavRestoreResponse>('/webdav/restore', undefined, {
    timeout: 0,
  })
}
