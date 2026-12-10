export interface User {
  id: number
  username: string
}

export interface Trip {
  id: number
  title: string
  description: string | null
  start_date: string
  end_date: string
  created_at: string
  updated_at: string
  location_count: number
  cities: string[]
  cover_photo_id?: number | null
  cover_photo_url?: string | null
}

export interface TripDetail {
  id: number
  title: string
  description: string | null
  start_date: string
  end_date: string
  created_at: string
  updated_at: string
  cover_photo_id?: number | null
  cover_photo_url?: string | null
  locations: Location[]
}

export interface Location {
  id: number
  name: string
  address: string
  longitude: number
  latitude: number
  city: string
  province: string
  note: string | null
  sort_order: number
  photo_count: number
}

export type MediaType = 'image' | 'video'

export interface Photo {
  id: number
  location_id: number | null
  moment_id?: number | null
  original_url: string
  preview_url?: string | null
  thumbnail_url: string
  file_name: string
  file_size: number
  media_type?: MediaType
  mime_type?: string
  duration?: number | null
  taken_at?: string | null
  latitude?: number | null
  longitude?: number | null
  has_thumbnail?: boolean
  stream_url?: string | null
  created_at: string
}

export interface Moment {
  id: number
  source?: 'moment' | 'trip_location'
  trip_id?: number | null
  trip_title?: string | null
  location_id?: number | null
  happened_at: string
  location_name: string
  address: string
  city: string
  province: string
  latitude: number | null
  longitude: number | null
  note: string | null
  created_at: string
  updated_at: string
  photos: Photo[]
}

export interface RecentLocation {
  location_name: string
  address: string
  city: string
  province: string
  latitude: number | null
  longitude: number | null
}

export interface MomentListResponse {
  items: Moment[]
  total: number
  years: number[]
  recent_locations: RecentLocation[]
}

export interface ExifInspectResult {
  taken_at: string | null
  latitude: number | null
  longitude: number | null
  geocode: {
    location_name: string
    address: string
    city: string
    province: string
  } | null
}

export interface BatchPlanItemInput {
  client_id: string
  file_name: string
  taken_at: string | null
  local_day: string | null
  latitude: number | null
  longitude: number | null
}

export interface BatchPlanCluster {
  cluster_id: string
  day_key: string
  happened_at: string
  location_name: string
  address: string
  city: string
  province: string
  latitude: number | null
  longitude: number | null
  matched_moment_id: number | null
  matched_moment_label: string | null
  missing_time: boolean
  missing_location: boolean
  client_ids: string[]
}

export interface BatchPlanResponse {
  clusters: BatchPlanCluster[]
  total_items: number
  total_clusters: number
}

export interface CityMarker {
  city: string
  province: string
  longitude: number
  latitude: number
  count: number
}

export interface TripRoute {
  trip_id: number
  title: string
  color: string
  locations: { name: string; longitude: number; latitude: number }[]
}

export interface OverviewStats {
  trip_count: number
  city_count: number
  province_count: number
  total_days: number
}

export interface YearlyStats {
  year: number
  count: number
}

export interface MonthlyStats {
  month: number
  count: number
}

export interface CityRank {
  city: string
  count: number
}

export interface MapStats {
  trip_count: number
  location_count: number
  city_count: number
  province_count: number
}

export interface TimelineTrip {
  id: number
  title: string
  description: string | null
  start_date: string
  end_date: string
  cover_photo_url?: string | null
  cities?: string[]
}

export interface TimelineGroup {
  year: number
  month: number
  label: string
  count: number
  trips: TimelineTrip[]
}

export interface TripListResponse {
  total: number
  page: number
  page_size: number
  items: Trip[]
}

export interface ShareViewTrip extends TripDetail {
  expires_at?: string | null
}

export interface ShareResponse {
  token: string
  url: string
  expires_at: string
}

export interface ShareListItem extends ShareResponse {
  trip_id: number
  trip_title: string
  created_at: string
}

export interface AmapPoi {
  name: string
  address: string
  location: { lng: number; lat: number }
  cityname: string
  pname: string
  coord_system?: 'gcj02' | 'wgs84'
}

export interface PhotoMapMarker {
  photo_id: number
  thumbnail_url: string
  preview_url?: string | null
  original_url: string
  location_name: string
  longitude: number
  latitude: number
  city: string
  trip_id: number
  trip_title: string
}

export interface SearchResult {
  trips: { id: number; title: string; description: string | null; start_date: string; end_date: string }[]
  locations: { id: number; name: string; address: string; city: string; province: string; trip_id: number; trip_title: string }[]
}

export interface WebDavConfigResponse {
  enabled: boolean
  server_url: string
  username: string
  has_password: boolean
  remote_path: string
  auto_sync_interval_minutes: number
  sync_on_change: boolean
  sync_media: boolean
  sync_delete: boolean
  last_sync_at: string | null
  last_sync_status: 'idle' | 'running' | 'success' | 'error' | string
  last_sync_message: string
  last_sync_uploaded_files: number
  last_sync_skipped_files: number
}

export interface WebDavConfigUpdatePayload {
  enabled: boolean
  server_url: string
  username: string
  password?: string
  remote_path: string
  auto_sync_interval_minutes: number
  sync_on_change: boolean
  sync_media: boolean
  sync_delete: boolean
}

export interface WebDavTestResponse {
  ok: boolean
  message: string
}

export interface WebDavSyncResponse {
  status: string
  message: string
  uploaded_files: number
  skipped_files: number
  deleted_files: number
  failed_files?: number
  synced_moments: number
  synced_trips: number
  last_sync_at: string | null
}

export interface WebDavProgressResponse {
  running: boolean
  phase: 'idle' | 'scanning' | 'uploading' | 'waiting_remote' | 'finalizing' | 'done' | 'error' | 'cancelled' | string
  total_files: number
  completed_files: number
  uploaded_files: number
  skipped_files: number
  failed_files: number
  current_file: string
  current_file_sent: number
  current_file_size: number
  speed_bps: number
  errors: string[]
  last_sync_status: string
  last_sync_message: string
  last_sync_at: string | null
  last_sync_uploaded_files: number
  last_sync_skipped_files: number
}

export interface WebDavCancelResponse {
  cancelled: boolean
  message: string
}

export interface WebDavRestoreResponse {
  status: string
  message: string
  restored_moments: number
  restored_trips: number
  restored_media_files: number
  skipped_media_files: number
}

export interface StorageStatsResponse {
  photo_count: number
  photo_bytes: number
  video_count: number
  video_bytes: number
  thumbnail_bytes: number
  preview_cache_count: number
  preview_cache_bytes: number
  total_bytes: number
}

export interface ClearPreviewCacheResponse {
  deleted_files: number
  freed_bytes: number
}
