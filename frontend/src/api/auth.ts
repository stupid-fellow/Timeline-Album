import request from './request'

export function getSetupStatus() {
  return request.get<{ needs_setup: boolean; allow_registration: boolean }>('/auth/setup-status')
}

export function setupAccount(username: string, password: string) {
  return request.post<{ access_token: string; token_type?: string }>('/auth/setup', { username, password })
}

export function register(username: string, password: string) {
  return request.post('/auth/register', { username, password })
}

export function login(username: string, password: string) {
  return request.post('/auth/login', { username, password })
}

export function changePassword(current_password: string, new_password: string, confirm_password: string) {
  return request.post('/auth/change-password', { current_password, new_password, confirm_password })
}
