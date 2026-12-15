import { test, afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { createPinia, setActivePinia } from 'pinia'
import { useChatStore } from '../src/stores/chat.ts'
import { streamChat } from '../src/services/api.ts'

const originalFetch = globalThis.fetch
afterEach(() => { globalThis.fetch = originalFetch })
function frame(type:string, event_seq:number, payload:Record<string,unknown>={}) {
  return 'event: '+type+'\ndata: '+JSON.stringify({type,event_seq,request_id:'q',run_id:'r',conversation_id:'c',...payload})+'\n\n'
}
function response(text:string) {
  return new Response(new ReadableStream({start(c) {c.enqueue(new TextEncoder().encode(text));c.close()}}))
}
const activity = {tool_call_id:'t1',tool_name:'list_bills',status:'succeeded',elapsed_ms:12,error_code:null,message:'模拟查询完成。'}

test('campus mode shows each tool status and preserves failures with the answer', async () => {
  setActivePinia(createPinia())
  let sent:Record<string,unknown> = {}
  globalThis.fetch = async (url, init) => {
    if (String(url).endsWith('/conversations')) return Response.json({data:{conversation_id:'c',title:'service'}})
    if (String(url).endsWith('/chat/stream')) {
      sent=JSON.parse(String(init?.body))
      return response(frame('accepted',1,{user_message_id:'u',assistant_message_id:'a'})+
        frame('tool_start',2,{...activity,status:'running',elapsed_ms:0})+
        frame('tool_result',3,{...activity,status:'failed',error_code:'TOOL_TIMEOUT',message:'查询超时。'})+
        frame('error',4,{code:'TOOL_TIMEOUT',message:'查询超时。'}))
    }
    return Response.json({data:{items:[],total:0}})
  }
  const chat=useChatStore()
  chat.answerMode='tools'
  await chat.sendMessage('查我的账单')
  assert.equal(sent.answer_mode,'tools')
  assert.equal(chat.messages[1].tool_calls?.length,1)
  assert.equal(chat.messages[1].tool_calls?.[0].status,'failed')
  assert.equal(chat.messages[1].status,'failed')
  assert.match(chat.error ?? '',/查询超时/)
})

test('tool activity is restored from history without replaying a query', async () => {
  setActivePinia(createPinia())
  let writes=0
  globalThis.fetch = async (_url,init) => {
    if (init?.method==='POST') writes++
    return Response.json({data:{items:[{id:'a',run_id:'r',role:'assistant',content:'模拟账单为空。',status:'completed',tool_calls:[activity]}],has_more:false,next_before_seq:null}})
  }
  const chat=useChatStore()
  await chat.selectConversation('c')
  assert.equal(chat.messages[0].tool_calls?.[0].tool_name,'list_bills')
  assert.equal(writes,0)
})

test('malformed tool events and uncorrelated tool results are rejected', async () => {
  for (const bad of [{...activity,status:'confirmed'},{...activity,tool_name:'execute_code'},
    {...activity,elapsed_ms:-1},{...activity,tool_call_id:''}]) {
    globalThis.fetch=async () => response(frame('tool_result',1,bad)+frame('done',2))
    await assert.rejects(streamChat('c','key','查账单',()=>{},new AbortController().signal,'tools'),/工具/)
  }
  setActivePinia(createPinia())
  globalThis.fetch=async (url) => {
    if(String(url).endsWith('/conversations')) return Response.json({data:{conversation_id:'c',title:'service'}})
    if(String(url).endsWith('/chat/stream')) return response(frame('accepted',1,{user_message_id:'u',assistant_message_id:'a'})+frame('tool_result',2,activity)+frame('done',3,{message_id:'a'}))
    if(String(url).endsWith('/chat/runs/r')) return Response.json({data:{run_id:'r',conversation_id:'c',status:'failed',user_message:{id:'u',role:'user',content:'查',status:'completed'},assistant_message:{id:'a',role:'assistant',content:'',status:'failed',tool_calls:[]},error_message:'工具状态待确认。'}})
    return Response.json({data:{items:[],total:0}})
  }
  const chat=useChatStore(); await chat.sendMessage('查')
  assert.notEqual(chat.messages[1].status,'completed')
})
