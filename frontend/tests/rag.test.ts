import { test, afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { createPinia, setActivePinia } from 'pinia'
import { useChatStore } from '../src/stores/chat.ts'
import { getKnowledgeChunk } from '../src/services/api.ts'

const savedFetch = globalThis.fetch
afterEach(() => { globalThis.fetch = savedFetch })
const source = { source_id:'S1',document_id:'d',version_id:'v',version:1,chunk_id:'chunk',
  title:'场馆规则',heading_path:['预约'],line_start:1,line_end:2,page_start:null,page_end:null,
  content_hash:'hash',excerpt:'提前一天预约',source_url:null }
const metadata = { schema_version:1,answer_mode:'knowledge',answer_status:'answered',knowledge_base_revision:2,sources:[source],cited_source_ids:['S1'] }
function event(type:string,event_seq:number,extra={}) {
  return 'event: '+type+'\ndata: '+JSON.stringify({type,event_seq,request_id:'r',run_id:'run',conversation_id:'c',...extra})+'\n\n'
}
test('knowledge mode is sent and sources survive the completed stream',async()=>{
  setActivePinia(createPinia())
  let body:Record<string,unknown>={}
  globalThis.fetch=async(url,init)=>{
    if(String(url).endsWith('/conversations')) return Response.json({data:{conversation_id:'c',title:'new'}})
    if(String(url).endsWith('/chat/stream')) {
      body=JSON.parse(String(init?.body))
      return new Response(event('accepted',1,{user_message_id:'u',assistant_message_id:'a'})
        +event('retrieval_result',2,{status:'matched',knowledge_base_revision:2,sources:[source],degraded_steps:[]})
        +event('message_delta',3,{message_id:'a',content:'提前一天。[S1]'})
        +event('done',4,{message_id:'a',status:'completed',answer_status:'answered',cited_source_ids:['S1']}))
    }
    return Response.json({data:{items:[],total:0}})
  }
  const chat=useChatStore()
  chat.answerMode='knowledge'
  await chat.sendMessage('怎么预约')
  assert.equal(body.answer_mode,'knowledge')
  assert.equal(chat.messages[1].status,'completed')
  assert.deepEqual(chat.messages[1].metadata,metadata)
})
test('recovery restores source metadata without resending generation',async()=>{
  setActivePinia(createPinia())
  let posts=0
  globalThis.fetch=async(url)=>{
    if(String(url).endsWith('/conversations')) return Response.json({data:{conversation_id:'c',title:'new'}})
    if(String(url).endsWith('/chat/stream')) {posts++;return new Response(event('accepted',1,{user_message_id:'u',assistant_message_id:'a'}))}
    if(String(url).includes('/chat/runs/')) return Response.json({data:{run_id:'run',conversation_id:'c',status:'completed',
      user_message:{id:'u',role:'user',content:'问题',status:'completed'},
      assistant_message:{id:'a',role:'assistant',content:'回答[S1]',status:'completed',metadata}}})
    return Response.json({data:{items:[],total:0}})
  }
  const chat=useChatStore()
  await chat.sendMessage('问题')
  assert.equal(posts,1)
  assert.deepEqual(chat.messages[1].metadata?.sources,[source])
})
test('source API preserves structured errors for source card display',async()=>{
  globalThis.fetch=async()=>Response.json({data:null,error:{code:'KNOWLEDGE_NOT_FOUND',message:'资料已停用'}},{status:404})
  await assert.rejects(getKnowledgeChunk('chunk'),/资料已停用/)
})
test('source API retains historical version status and plain content',async()=>{
  globalThis.fetch=async()=>Response.json({data:{content:'<script>untrusted</script>',title:'旧规则',
    heading_path:[],version:1,version_status:'retired'}})
  const chunk=await getKnowledgeChunk('chunk')
  assert.equal(chunk.version_status,'retired')
  assert.equal(chunk.content,'<script>untrusted</script>')
})

test('retrieval degradation survives streaming and malformed flags are rejected',async()=>{
  setActivePinia(createPinia())
  globalThis.fetch=async(url)=>{
    if(String(url).endsWith('/conversations')) return Response.json({data:{conversation_id:'c',title:'new'}})
    if(String(url).endsWith('/chat/stream')) return new Response(event('accepted',1,{user_message_id:'u',assistant_message_id:'a'})
      +event('retrieval_result',2,{status:'matched',knowledge_base_revision:2,sources:[source],degraded_steps:['rerank_unavailable']})
      +event('message_delta',3,{message_id:'a',content:'提前一天。[S1]'})
      +event('done',4,{message_id:'a',status:'completed',answer_status:'answered',cited_source_ids:['S1']}))
    return Response.json({data:{items:[],total:0}})
  }
  const chat=useChatStore()
  await chat.sendMessage('怎么预约')
  assert.deepEqual((chat.messages[1].metadata as unknown as {degraded_steps:string[]}).degraded_steps,['rerank_unavailable'])
  const { streamChat } = await import('../src/services/api.ts')
  globalThis.fetch=async()=>new Response(event('retrieval_result',1,{status:'no_evidence',knowledge_base_revision:2,sources:[],degraded_steps:['unknown_step'],needs_clarification:'true'})+event('done',2))
  await assert.rejects(streamChat('c','key','问题',()=>{},new AbortController().signal),/资料来源格式无效/)
})
