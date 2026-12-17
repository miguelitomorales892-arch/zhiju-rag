import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, onTestFinished, vi } from 'vitest'
import { ApiClient } from '../src/api/client'
import LoginPanel from '../src/components/LoginPanel.vue'
import ProfilePanel from '../src/components/ProfilePanel.vue'

afterEach(() => vi.unstubAllGlobals())
const account = { id: 'member-id', username: 'member', is_admin: false }

it('注册确认密码，使用相同凭据直接登录工作区', async () => {
  const request = vi.fn()
    .mockResolvedValueOnce(new Response(null, { status: 201 }))
    .mockResolvedValueOnce(new Response(null, { status: 204 }))
    .mockResolvedValueOnce(Response.json(account))
  vi.stubGlobal('fetch', request)
  const wrapper = mount(LoginPanel)
  await wrapper.get('[aria-expanded]').trigger('click')
  expect(wrapper.text()).toContain('联系管理员重置密码')
  await wrapper.findAll('button').find(button => button.text() === '注册账号')!.trigger('click')
  expect(wrapper.get('.primary').text()).toBe('注册并登录')
  const submit = async () => {
    await wrapper.get('form').trigger('submit')
    await flushPromises()
  }
  const password = wrapper.get<HTMLInputElement>('[name=password]')
  await wrapper.get('[name=username]').setValue('member')
  await password.setValue('test-only')
  await wrapper.get('[name=confirmation]').setValue('mismatch')
  await submit()
  expect(wrapper.get('[role=alert]').text()).toContain('不一致')
  expect(request).not.toHaveBeenCalled()
  await wrapper.get('[name=confirmation]').setValue('test-only')
  await submit()
  expect(JSON.parse(request.mock.calls[0][1].body)).toEqual({ username: 'member', password: 'test-only' })
  expect(request.mock.calls[1][1].body).toBe(request.mock.calls[0][1].body)
  expect(password.element.value).toBe('')
  expect(request.mock.calls.map(call => call[0])).toEqual([
    '/api/auth/register', '/api/auth/session', '/api/auth/me',
  ])
  expect(wrapper.emitted('login')).toEqual([[account]])
  wrapper.unmount()
})

it('注册成功但自动登录失败时，保留用户名并只重试登录', async () => {
  const request = vi.fn()
    .mockResolvedValueOnce(new Response(null, { status: 201 }))
    .mockResolvedValueOnce(Response.json({ detail: '请稍后重试' }, { status: 429 }))
    .mockResolvedValueOnce(new Response(null, { status: 204 }))
    .mockResolvedValueOnce(Response.json(account))
  vi.stubGlobal('fetch', request)
  const wrapper = mount(LoginPanel)
  await wrapper.findAll('button').find(button => button.text() === '注册账号')!.trigger('click')
  await wrapper.get('[name=username]').setValue('member')
  await wrapper.get('[name=password]').setValue('test-only')
  await wrapper.get('[name=confirmation]').setValue('test-only')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(wrapper.emitted('login')).toBeUndefined()
  expect(wrapper.get('[role=status]').text()).toContain('账号已注册')
  expect(wrapper.get('[role=alert]').text()).toContain('请稍后重试')
  expect(wrapper.get<HTMLInputElement>('[name=username]').element.value).toBe('member')
  expect(wrapper.get<HTMLInputElement>('[name=password]').element.value).toBe('')
  expect(wrapper.get('.primary').text()).toBe('进入工作区')
  await wrapper.get('[name=password]').setValue('test-only')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(request.mock.calls.map(call => call[0])).toEqual([
    '/api/auth/register', '/api/auth/session', '/api/auth/session', '/api/auth/me',
  ])
  expect(wrapper.emitted('login')).toEqual([[account]])
  wrapper.unmount()
})

it('个人中心提示原密码错误，改密成功后才通知应用重新登录', async () => {
  // jsdom 尚未实现原生对话框的打开与关闭方法。
  const prototype = HTMLDialogElement.prototype
  if (!prototype.showModal) {
    Object.assign(prototype, { showModal: vi.fn(), close: vi.fn() })
    onTestFinished(() => {
      Reflect.deleteProperty(prototype, 'showModal')
      Reflect.deleteProperty(prototype, 'close')
    })
  }
  const request = vi.fn()
    .mockResolvedValueOnce(Response.json({ detail: '原密码错误' }, { status: 403 }))
    .mockResolvedValueOnce(new Response(null, { status: 204 }))
  vi.stubGlobal('fetch', request)
  const wrapper = mount(ProfilePanel, { props: { client: new ApiClient(account.id, vi.fn()), account } })
  expect(wrapper.text()).toContain('普通成员')
  await wrapper.get('[name=current_password]').setValue('wrong-pass')
  await wrapper.get('[name=new_password]').setValue('new-test-pass')
  await wrapper.get('[name=confirmation]').setValue('new-test-pass')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(wrapper.get('[role=alert]').text()).toBe('原密码错误')
  expect(wrapper.emitted('passwordChanged')).toBeUndefined()
  await wrapper.get('[name=current_password]').setValue('old-test-pass')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(request.mock.calls[1][0]).toBe('/api/auth/change-password')
  expect(JSON.parse(request.mock.calls[1][1].body)).toEqual({
    current_password: 'old-test-pass', new_password: 'new-test-pass',
  })
  expect(wrapper.emitted('passwordChanged')).toHaveLength(1)
  wrapper.unmount()
})
