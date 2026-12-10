import { describe, it, expect, vi, beforeEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const { mockPush, mockReplace, mockRoute } = vi.hoisted(() => ({
  mockPush: vi.fn(),
  mockReplace: vi.fn(),
  mockRoute: { path: '/login' },
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: mockPush, replace: mockReplace }),
  useRoute: () => mockRoute,
  createRouter: vi.fn(() => ({ beforeEach: vi.fn() })),
  createWebHistory: vi.fn(),
}))

vi.mock('../../router', () => ({
  default: { push: mockPush, replace: mockReplace, currentRoute: { value: { meta: {} } } },
}))

vi.mock('../../api/auth', () => ({
  login: vi.fn(),
  register: vi.fn(),
  setupAccount: vi.fn(),
  getSetupStatus: vi.fn(),
}))

vi.mock('element-plus', async (importOriginal) => {
  const actual = await importOriginal<any>()
  return {
    ...actual,
    ElMessage: {
      success: vi.fn(),
      error: vi.fn(),
      warning: vi.fn(),
    },
  }
})

import { getSetupStatus, setupAccount } from '../../api/auth'
import { ElMessage } from 'element-plus'
import LoginView from '../../views/LoginView.vue'

describe('LoginView', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
    mockRoute.path = '/login'
    vi.mocked(getSetupStatus).mockResolvedValue({
      data: { needs_setup: false, allow_registration: false },
    } as any)
  })

  it('renders only the login form (no registration tab) after initial setup is complete', async () => {
    const wrapper = mount(LoginView, {
      global: { stubs: { ElMessage: true } },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="login-form"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="setup-form"]').exists()).toBe(false)
    expect(wrapper.findAll('[role="tab"]')).toHaveLength(0)
    expect(wrapper.text()).toContain('登录')
    expect(wrapper.text()).not.toContain('注册')
    expect(wrapper.get('label[for="login-username"]').exists()).toBe(true)
    expect(wrapper.get('#login-username').attributes('name')).toBe('username')
    expect(wrapper.get('label[for="login-password"]').exists()).toBe(true)
  })

  it('shows the dedicated initial account setup page on fresh install and signs in automatically on submit', async () => {
    vi.mocked(getSetupStatus).mockResolvedValue({
      data: { needs_setup: true, allow_registration: false },
    } as any)
    vi.mocked(setupAccount).mockResolvedValue({
      data: { access_token: 'fresh-owner-token' },
    } as any)

    const wrapper = mount(LoginView, {
      global: { stubs: { ElMessage: true } },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="setup-form"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="login-form"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('初次安装')
    expect(wrapper.text()).toContain('设置管理员账户')

    await wrapper.get('#setup-username').setValue('owner')
    await wrapper.get('#setup-password').setValue('secret123')
    await wrapper.get('#setup-password-confirm').setValue('mismatch')
    await wrapper.get('[data-testid="setup-form"]').trigger('submit')
    expect(ElMessage.warning).toHaveBeenCalledWith('两次输入的密码不一致')
    expect(setupAccount).not.toHaveBeenCalled()

    await wrapper.get('#setup-password-confirm').setValue('secret123')
    await wrapper.get('[data-testid="setup-form"]').trigger('submit')
    await flushPromises()

    expect(setupAccount).toHaveBeenCalledWith('owner', 'secret123')
    expect(localStorage.getItem('token')).toBe('fresh-owner-token')
    expect(mockPush).toHaveBeenCalledWith('/')
  })

  it('exposes the home coordinate easter egg linking to an AMap marker for Guoyuan Road', async () => {
    const wrapper = mount(LoginView, {
      global: { stubs: { ElMessage: true } },
    })
    await flushPromises()
    const link = wrapper.find('a.field-coordinate')
    expect(link.exists()).toBe(true)
    expect(link.text()).toBe('32.0983 N · 118.2732 E')
    const href = link.attributes('href') ?? ''
    expect(href).toContain('https://uri.amap.com/marker?')
    expect(href).toContain('position=118.273211,32.098298')
  })
})
