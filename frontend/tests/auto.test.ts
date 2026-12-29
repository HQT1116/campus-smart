import { test, afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { createPinia, setActivePinia } from 'pinia'
import { useChatStore } from '../src/stores/chat.ts'
import { streamChat, getRun } from '../src/services/api.ts'

const originalFetch = globalThis.fetch
afterEach(() => { globalThis.fetch = originalFetch })
const routing = {schema_version:1,route_type:'single_agent',intents:['knowledge'],target_agents:['knowledge_agent'],reason_code:'single_intent',source:'llm',elapsed_ms:2,context_version:0}
const execution = {agent_id:'knowledge_agent',effective_mode:'knowledge',status:'running',elapsed_ms:null,error_code:null}
const source = {source_id:'S1',document_id:'d',version_id:'v',version:1,chunk_id:'ch',title:'规则',heading_path:[],line_start:1,line_end:2,page_start:null,page_end:null,content_hash:'h',excerpt:'规则',source_url:null}
function response(records:Record<string,unknown>[]) {
  const text=records.map((event,i)=>'event: '+event.type+'\ndata: '+JSON.stringify({request_id:'req',run_id:'run',conversation_id:'c',event_seq:i+1,...event})+'\n\n').join('')
  return new Response(new ReadableStream({start(controller){controller.enqueue(new TextEncoder().encode(text));controller.close()}}))
}
function accepted(){return {type:'accepted',user_message_id:'u',assistant_message_id:'a'}}

test('auto sends once and retains routing when RAG sources arrive',async()=>{
  setActivePinia(createPinia())
  let sent:Record<string,unknown>={},posts=0
  globalThis.fetch=async(url,init)=>{
    if(String(url).endsWith('/chat/stream')){
      posts++;sent=JSON.parse(String(init?.body))
      return response([accepted(),{type:'routing_result',routing},{type:'agent_start',execution},
        {type:'retrieval_result',status:'matched',knowledge_base_revision:1,sources:[source],degraded_steps:[]},
        {type:'message_delta',message_id:'a',content:'规则[S1]'},
        {type:'done',message_id:'a',status:'completed',answer_status:'answered',cited_source_ids:['S1'],preview_ids:[],execution:{...execution,status:'completed',elapsed_ms:4}}])
    }
    if(String(url).endsWith('/conversations'))return Response.json({data:{conversation_id:'c',title:'new'},error:null})
    return Response.json({data:{items:[],total:0},error:null})
  }
  const chat=useChatStore();chat.answerMode='auto' as typeof chat.answerMode
  await chat.sendMessage('体育馆规则')
  assert.equal(sent.answer_mode,'auto');assert.equal(posts,1)
  assert.equal(chat.error,undefined);assert.equal(chat.messages[1].status,'completed')
  const metadata=chat.messages[1].metadata as unknown as Record<string,any>
  assert.equal(metadata.routing.target_agents[0],'knowledge_agent')
  assert.equal(metadata.knowledge.sources[0].source_id,'S1')
  assert.equal(metadata.execution.status,'completed')
})

test('multi-intent auto finishes with split prompt and no agent start',async()=>{
  setActivePinia(createPinia())
  globalThis.fetch=async(url)=>{
    if(String(url).endsWith('/conversations'))return Response.json({data:{conversation_id:'c',title:'new'},error:null})
    if(String(url).endsWith('/chat/stream'))return response([accepted(),
      {type:'routing_result',routing:{...routing,route_type:'multi_agent',intents:['venue','billing'],target_agents:['venue_agent','billing_agent'],reason_code:'multiple_intents'}},
      {type:'message_delta',message_id:'a',content:'请拆分问题'},
      {type:'done',message_id:'a',status:'completed',answer_status:'needs_split',preview_ids:[],execution:{agent_id:null,effective_mode:null,status:'skipped',elapsed_ms:0,error_code:null}}])
    return Response.json({data:{items:[],total:0},error:null})
  }
  const chat=useChatStore();chat.answerMode='auto' as typeof chat.answerMode
  await chat.sendMessage('查预约和账单')
  assert.equal(chat.error,undefined);assert.equal(chat.messages[1].status,'completed')
  const metadata=chat.messages[1].metadata as unknown as Record<string,any>
  assert.equal(metadata.answer_status,'needs_split');assert.equal(metadata.execution.status,'skipped')
})

test('invalid auto route mapping and start before route are rejected',async()=>{
  for(const invalid of [{type:'routing_result',routing:{...routing,target_agents:['billing_agent']}},{type:'agent_start',execution}]){
    globalThis.fetch=async()=>response([accepted(),invalid])
    await assert.rejects(streamChat('c','key','text',()=>{},new AbortController().signal,'auto' as any))
  }
})

test('auto rejects completion outside capability and fabricated preview references',async()=>{
  const generalRoute={...routing,intents:['general'],target_agents:['general_agent']}
  const general={...execution,agent_id:'general_agent',effective_mode:'chat'}
  for(const extra of [{answer_status:'pending_confirmation',preview_ids:['fake']},{answer_status:'insufficient_evidence'},{answer_status:'needs_split'}]){
    globalThis.fetch=async()=>response([accepted(),{type:'routing_result',routing:generalRoute},
      {type:'agent_start',execution:general},{type:'message_delta',message_id:'a',content:'text'},
      {type:'done',message_id:'a',status:'completed',answer_status:'answered',preview_ids:[],execution:{...general,status:'completed',elapsed_ms:2},...extra}])
    await assert.rejects(streamChat('c','key','text',()=>{},new AbortController().signal,'auto'))
  }
})

test('broken auto stream restores all saved metadata using GET without replay',async()=>{
  setActivePinia(createPinia());let posts=0
  const metadata={schema_version:2,answer_mode:'auto',answer_status:'answered',routing,execution:{...execution,status:'completed',elapsed_ms:5},preview_ids:[],
    knowledge:{schema_version:1,answer_mode:'knowledge',answer_status:'answered',knowledge_base_revision:1,sources:[source],cited_source_ids:['S1']}}
  globalThis.fetch=async(url)=>{
    if(String(url).endsWith('/conversations'))return Response.json({data:{conversation_id:'c',title:'new'}})
    if(String(url).endsWith('/chat/stream')){posts++;return response([accepted(),{type:'routing_result',routing},{type:'agent_start',execution}])}
    if(String(url).includes('/chat/runs/'))return Response.json({data:{run_id:'run',conversation_id:'c',status:'completed',
      user_message:{id:'u',role:'user',content:'text',status:'completed'},assistant_message:{id:'a',role:'assistant',content:'规则[S1]',status:'completed',metadata}}})
    return Response.json({data:{items:[],total:0}})
  }
  const chat=useChatStore();chat.answerMode='auto';await chat.sendMessage('text')
  assert.equal(posts,1);assert.equal(chat.error,undefined);assert.deepEqual(chat.messages[1].metadata,metadata)
})

test('snapshot with inconsistent auto metadata is rejected',async()=>{
  globalThis.fetch=async()=>Response.json({data:{assistant_message:{metadata:{schema_version:2,answer_mode:'auto',answer_status:'answered',routing,
    execution:{...execution,agent_id:'billing_agent'},preview_ids:[],knowledge:null}},user_message:{}}})
  await assert.rejects(getRun('run'))
})

test('uncertain persistence error reads snapshot and retains auto failure without POST replay',async()=>{
  setActivePinia(createPinia());let posts=0,reads=0
  const failed={...execution,status:'failed',elapsed_ms:3,error_code:'RESULT_PERSIST_FAILED'}
  globalThis.fetch=async(url)=>{
    if(String(url).endsWith('/conversations'))return Response.json({data:{conversation_id:'c',title:'new'}})
    if(String(url).endsWith('/chat/stream')){posts++;return response([accepted(),{type:'routing_result',routing},{type:'agent_start',execution},
      {type:'error',code:'RESULT_PERSIST_FAILED',message:'状态待确认'}])}
    if(String(url).includes('/chat/runs/')){reads++;return Response.json({data:{run_id:'run',conversation_id:'c',status:'failed',error_message:'已保存失败状态',
      user_message:{id:'u',role:'user',content:'text',status:'completed'},assistant_message:{id:'a',role:'assistant',content:'',status:'failed',
        metadata:{schema_version:2,answer_mode:'auto',answer_status:'pending',routing,execution:failed,knowledge:null,preview_ids:[]}}}})}
    return Response.json({data:{items:[],total:0}})
  }
  const chat=useChatStore();chat.answerMode='auto';await chat.sendMessage('text')
  assert.equal(posts,1);assert.equal(reads,1);assert.equal(chat.error,'已保存失败状态')
  assert.equal(chat.messages[1].error_message,'已保存失败状态')
  assert.equal(chat.messages[1].metadata?.answer_mode,'auto')
})
