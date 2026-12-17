import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import AdminDirectory from '../src/components/AdminDirectory.vue'
import { ApiClient } from '../src/api/client'

afterEach(() => vi.unstubAllGlobals())

const props = { client: new ApiClient('owner', () => undefined), currentUserId: 'owner' }
const member = { id: 'm', username: 'member', is_admin: false, is_active: true }
const owner = { ...member, id: 'owner', username: 'owner', is_admin: true }

it('仅允许为其他账号重置密码，输入一致后提交并清空表单', async () => {
  const post = vi.fn()
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (init.method === 'POST') {
      post(url, JSON.parse(String(init.body)))
      return new Response(null, { status: 204 })
    }
    return Response.json(url.includes('/users?') ? [owner, member] : [])
  })
  const wrapper = mount(AdminDirectory, { props })
  await flushPromises()
  const rows = wrapper.findAll('[aria-label="账号列表"] li')
  expect(rows[0].text()).not.toContain('重置密码')
  await rows[1].findAll('button').find(button => button.text() === '重置密码')!.trigger('click')
  const form = rows[1].get('form')
  const [password, confirmation] = form.findAll('input[type=password]')
  await password.setValue('test-only')
  await confirmation.setValue('not-the-same')
  await form.trigger('submit')
  await flushPromises()
  expect(post).not.toHaveBeenCalled()
  expect(form.get('[role=alert]').text()).toBeTruthy()
  await confirmation.setValue('test-only')
  await form.trigger('submit')
  await flushPromises()
  expect(post).toHaveBeenCalledWith('/api/users/m/reset-password', { new_password: 'test-only' })
  expect(rows[1].find('form').exists()).toBe(false)
  expect(wrapper.get('[role=status]').text()).toContain('重新登录')
  wrapper.unmount()
})
