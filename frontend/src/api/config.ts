import request from './request'

export interface AppConfig {
  amap_key: string
  amap_security_code: string
  amap_configured?: boolean
  allow_registration?: boolean
  needs_setup?: boolean
  max_image_size?: number
  max_video_size?: number
}

export async function getConfig(): Promise<AppConfig> {
  const { data } = await request.get<AppConfig>('/config')
  return data
}

export async function getRegistrationStatus(): Promise<{ allow_registration: boolean; needs_setup?: boolean }> {
  const { data } = await request.get<{ allow_registration: boolean; needs_setup?: boolean }>('/auth/registration-status')
  return data
}
