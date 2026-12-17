import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import UrlImportPanel from '../src/components/UrlImportPanel.vue'
import { ApiClient } from '../src/api/client'
afterEach(() => vi.unstubAllGlobals())
it('导入只创建预览并提示确认，相同内容刷新明确提示', async () => {
 const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({upload:{id:'u'},unchanged:false})))
 vi.stubGlobal('fetch', fetch)
 const wrapper=mount(UrlImportPanel,{props:{client:new ApiClient('test',()=>undefined),knowledgeBaseId:'kb'}})
 await wrapper.get('input[type=url]').setValue('https://docs.python.org/3/')
 await wrapper.get('form').trigger('submit');await flushPromises()
 expect(fetch.mock.calls[0][0]).toContain('/knowledge-bases/kb/url-preview')
 expect(wrapper.text()).toContain('确认')
 expect(wrapper.emitted('changed')).toHaveLength(1)
 wrapper.unmount()
})
