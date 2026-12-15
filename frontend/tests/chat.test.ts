import { test, afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { createPinia, setActivePinia } from 'pinia'
import { consumeEvents } from '../src/services/sse.ts'
import { useChatStore } from '../src/stores/chat.ts'
import { ApiError, request, streamChat } from '../src/services/api.ts'

const originalFetch = globalThis.fetch
afterEach(() => { globalThis.fetch = originalFetch })
function stream(text: string) {
  const bytes = new TextEncoder().encode(text)
  return new ReadableStream<Uint8Array>({ start(controller) {
    for (let i = 0; i < bytes.length; i += 2) controller.enqueue(bytes.slice(i, i + 2))
    controller.close()
  } })
}
function event(type: string, payload = {}) {
  return 'event: ' + type + '\ndata: ' + JSON.stringify({ type, request_id:'r', run_id:'run', conversation_id:'c', event_seq:1, ...payload }) + '\n\n'
}
test('empty proxy failure is displayed without exposing JSON parsing errors or retrying POST', async () => {
  setActivePinia(createPinia())
  let posts = 0
  globalThis.fetch = async (_url, init) => {
    if (init?.method === 'POST') posts++
    return new Response(null, {status: 500})
  }
  const chat = useChatStore()
  await chat.sendMessage('hello')
  assert.match(chat.error ?? '', /服务.*(不可用|连接|启动)/)
  assert.doesNotMatch(chat.error ?? '', /JSON|Unexpected|Response/)
  assert.equal(chat.messages.length, 0)
  assert.equal(chat.loading, false)
  assert.equal(posts, 1)
})

test('HTML and truncated JSON errors from the stream endpoint become safe API failures', async () => {
  for (const content of ['<html>private gateway detail</html>', '{"error":']) {
    globalThis.fetch = async () => new Response(content, {status: 502})
    let delivered = false
    await assert.rejects(streamChat('c', 'r', 'hello', () => {delivered = true}, new AbortController().signal),
      (error: unknown) => error instanceof ApiError && error.code === 'HTTP_ERROR' && !error.message.includes('private'))
    assert.equal(delivered, false)
  }
})

test('successful responses with empty or invalid envelopes are rejected as invalid API responses', async () => {
  for (const content of ['', '{"data":', 'null', '[]', '{}']) {
    globalThis.fetch = async () => new Response(content, {status: 200})
    await assert.rejects(request('/conversations'),
      (error: unknown) => error instanceof ApiError && error.code === 'INVALID_RESPONSE')
  }
})
test('SSE handles split UTF8, CRLF, multiline data and comments', async () => {
  const output: string[] = []
  const source = ': ping\r\n\r\nevent: message_delta\r\ndata: {"type":"message_delta",\r\ndata: "content":"中文"}\r\n\r\n'
  await consumeEvents(stream(source), e => output.push(String(e.content)))
  assert.deepEqual(output, ['中文'])
})
test('SSE does not swallow JSON errors, type mismatches or callback errors', async () => {
  await assert.rejects(consumeEvents(stream('event: done\ndata: broken\n\n'), () => {}))
  await assert.rejects(consumeEvents(stream('event: done\ndata: {"type":"error"}\n\n'), () => {}))
  await assert.rejects(consumeEvents(stream(event('done')), () => { throw new Error('business failure') }), /business failure/)
})
test('store binds accepted IDs and updates reactive streaming message', async () => {
  setActivePinia(createPinia())
  globalThis.fetch = async (url) => {
    if (String(url).endsWith('/conversations')) return Response.json({data:{conversation_id:'c',title:'new'},error:null})
    if (String(url).endsWith('/chat/stream')) return new Response(stream(
      event('accepted',{user_message_id:'u',assistant_message_id:'a'}) +
      event('message_delta',{event_seq:2,message_id:'a',content:'你好'}) +
      event('done',{event_seq:3,message_id:'a',status:'completed'})
    ))
    return Response.json({data:{items:[],total:0},error:null})
  }
  const chat = useChatStore()
  await chat.sendMessage('hello')
  assert.equal(chat.messages[1].id, 'a')
  assert.equal(chat.messages[1].content, '你好')
  assert.equal(chat.messages[1].status, 'completed')
  assert.equal(chat.loading, false)
})
test('API errors are displayed and premature EOF never becomes success', async () => {
  setActivePinia(createPinia())
  globalThis.fetch = async () => Response.json({data:null,error:{code:'LLM_NOT_CONFIGURED',message:'请配置模型'}},{status:503})
  const chat = useChatStore()
  await chat.sendMessage('hello')
  assert.match(chat.error ?? '', /请配置模型/)
  assert.equal(chat.messages.length, 0)
  globalThis.fetch = async (url) => {
    if (String(url).endsWith('/conversations')) return Response.json({data:{conversation_id:'c',title:'new'},error:null})
    if (String(url).endsWith('/chat/stream')) return new Response(stream(''))
    return Response.json({data:{items:[],total:0},error:null})
  }
  await chat.sendMessage('hello')
  assert.notEqual(chat.messages.at(-1)?.status, 'completed')
  assert.ok(chat.error)
})
test('switching conversation aborts old stream and ignores late events', async () => {
  setActivePinia(createPinia())
  let oldController: ReadableStreamDefaultController<Uint8Array> | undefined
  let oldSignal: AbortSignal | undefined
  let started: (() => void) | undefined
  const ready = new Promise<void>(resolve => { started = resolve })
  globalThis.fetch = async (url, init) => {
    if (String(url).endsWith('/conversations')) return Response.json({data:{conversation_id:'c',title:'new'}})
    if (String(url).endsWith('/chat/stream')) {
      oldSignal = init?.signal as AbortSignal
      return new Response(new ReadableStream<Uint8Array>({start(controller) {
        oldController = controller
        controller.enqueue(new TextEncoder().encode(event('accepted',{user_message_id:'u',assistant_message_id:'a'})))
        started?.()
      }}))
    }
    if (String(url).includes('/messages')) return Response.json({data:{items:[{id:'other',role:'assistant',content:'new conversation',status:'completed'}],has_more:false,next_before_seq:null}})
    return Response.json({data:{items:[],total:0}})
  }
  const chat = useChatStore()
  const sending = chat.sendMessage('hello')
  await ready
  await chat.selectConversation('other')
  assert.equal(oldSignal?.aborted,true)
  oldController?.enqueue(new TextEncoder().encode(event('message_delta',{event_seq:2,message_id:'a',content:'late'})+event('done',{event_seq:3,message_id:'a',status:'completed'})))
  oldController?.close()
  await sending
  assert.equal(chat.messages[0].content,'new conversation')
  assert.equal(chat.conversationId,'other')
})
test('broken stream recovers committed answer from run snapshot without POST replay', async () => {
  setActivePinia(createPinia())
  let posts=0
  globalThis.fetch=async (url) => {
    if (String(url).endsWith('/conversations')) return Response.json({data:{conversation_id:'c',title:'new'}})
    if (String(url).endsWith('/chat/stream')) { posts++; return new Response(stream(event('accepted',{user_message_id:'u',assistant_message_id:'a'}))) }
    if (String(url).includes('/chat/runs/')) return Response.json({data:{run_id:'run',conversation_id:'c',status:'completed',user_message:{id:'u',role:'user',content:'hello',status:'completed'},assistant_message:{id:'a',role:'assistant',content:'saved answer',status:'completed'}}})
    return Response.json({data:{items:[],total:0}})
  }
  const chat=useChatStore()
  await chat.sendMessage('hello')
  assert.equal(posts,1)
  assert.equal(chat.messages[1].content,'saved answer')
  assert.equal(chat.messages[1].status,'completed')
  assert.equal(chat.error,undefined)
})

test('done before accepted is rejected instead of marking completion', async () => {
  setActivePinia(createPinia())
  globalThis.fetch = async (url) => {
    if (String(url).endsWith('/conversations')) return Response.json({data:{conversation_id:'c',title:'new'},error:null})
    if (String(url).endsWith('/chat/stream')) return new Response(stream(event('done',{event_seq:1,message_id:'a',status:'completed'})))
    if (String(url).includes('/messages')) return Response.json({data:{items:[],has_more:false,next_before_seq:null},error:null})
    return Response.json({data:{items:[],total:0},error:null})
  }
  const chat = useChatStore()
  await chat.sendMessage('hello')
  assert.ok(chat.error)
  assert.notEqual(chat.messages.at(-1)?.status, 'completed')
  assert.equal(chat.loading, false)
})
