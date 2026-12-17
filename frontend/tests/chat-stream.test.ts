import { expect, it } from 'vitest'
import { readChatEvents } from '../src/api/chat'

function response(text: string): Response {
  const bytes = new TextEncoder().encode(text)
  return new Response(
    new ReadableStream({
      start(controller) {
        for (const byte of bytes) controller.enqueue(new Uint8Array([byte]))
        controller.close()
      },
    }),
  )
}

it('跨字节、CRLF 和多事件分包保持中文正文完整', async () => {
  const events = []
  for await (const event of readChatEvents(
    response(
      'event: delta\r\ndata: {"text":"中文"}\r\n\r\nevent: done\ndata: {"status":"answered","answer":"中文","citation_ids":[]}\n\n',
    ),
  ))
    events.push(event)
  expect(events[0]?.data.text).toBe('中文')
  expect(events.at(-1)?.event).toBe('done')
})

it('无终止事件不能被视为回答完成', async () => {
  await expect(async () => {
    for await (const _ of readChatEvents(response('event: delta\ndata: {"text":"部分"}\n\n'))) {
      /* consume */
    }
  }).rejects.toThrow('中断')
})

it('拒绝无效 JSON 和过大事件', async () => {
  await expect(async () => {
    for await (const _ of readChatEvents(response('event: delta\ndata: invalid\n\n'))) {
      /* consume */
    }
  }).rejects.toThrow()
  await expect(async () => {
    for await (const _ of readChatEvents(new Response('x'.repeat(300000)))) {
      /* consume */
    }
  }).rejects.toThrow()
})
