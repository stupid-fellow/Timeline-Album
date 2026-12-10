import request from './request'
import type {
  BatchPlanItemInput,
  BatchPlanResponse,
  ExifInspectResult,
  Moment,
  MomentListResponse,
  Photo,
} from '../types'

export interface MomentQueryParams {
  q?: string
  year?: number | null
  month?: number | null
  media_type?: 'all' | 'image' | 'video'
  has_location?: boolean | null
  limit?: number
  offset?: number
}

export interface MomentCreatePayload {
  happened_at: string
  location_name?: string
  address?: string
  city?: string
  province?: string
  latitude?: number | null
  longitude?: number | null
  note?: string | null
}

export interface MomentUpdatePayload extends Partial<MomentCreatePayload> {
  clear_coordinates?: boolean
}

export function getMoments(params: MomentQueryParams = {}) {
  const cleaned: Record<string, unknown> = {}
  if (params.q && params.q.trim()) cleaned.q = params.q.trim()
  if (params.year != null) cleaned.year = params.year
  if (params.month != null) cleaned.month = params.month
  if (params.media_type && params.media_type !== 'all') cleaned.media_type = params.media_type
  if (params.has_location != null) cleaned.has_location = params.has_location
  if (params.limit != null) cleaned.limit = params.limit
  if (params.offset != null) cleaned.offset = params.offset
  return request.get<MomentListResponse>('/moments', { params: cleaned })
}

export function inspectExif(file: File) {
  const formData = new FormData()
  formData.append('file', file)
  return request.post<ExifInspectResult>('/moments/inspect-exif', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 0,
  })
}

export function planBatchUpload(payload: {
  items: BatchPlanItemInput[]
  distance_threshold_km?: number
  tz_offset_minutes?: number
  match_existing?: boolean
}) {
  return request.post<BatchPlanResponse>('/moments/batch-plan', payload, {
    timeout: 60000,
  })
}

export function reverseGeocode(lat: number, lng: number) {
  return request.get<{ location_name: string; address: string; city: string; province: string } | null>(
    '/moments/reverse-geocode',
    { params: { lat, lng } },
  )
}

export function createMoment(payload: MomentCreatePayload) {
  return request.post<Moment>('/moments', payload)
}

export function updateMoment(momentId: number, payload: MomentUpdatePayload) {
  return request.patch<Moment>(`/moments/${momentId}`, payload)
}

export function deleteMoment(momentId: number) {
  return request.delete(`/moments/${momentId}`)
}

export function uploadMomentMedia(
  momentId: number,
  file: File,
  options: {
    autoFillMoment?: boolean
    deduplicate?: boolean
    onProgress?: (percent: number) => void
  } = {},
) {
  const formData = new FormData()
  formData.append('file', file)
  const params: Record<string, boolean> = {}
  if (options.autoFillMoment) params.auto_fill_moment = true
  if (options.deduplicate) params.deduplicate = true
  return request.post<Photo>(`/moments/${momentId}/photos`, formData, {
    params: Object.keys(params).length > 0 ? params : undefined,
    headers: { 'Content-Type': 'multipart/form-data' },
    // 允许最高 2GB 视频在慢速 VPS 上长时间流式上传而不触发默认超时
    timeout: 0,
    onUploadProgress: (evt) => {
      if (!options.onProgress) return
      if (evt.total && evt.total > 0) {
        options.onProgress(Math.min(100, Math.round((evt.loaded / evt.total) * 100)))
      }
    },
  })
}

export function deleteMomentMedia(momentId: number, photoId: number) {
  return request.delete(`/moments/${momentId}/photos/${photoId}`)
}
