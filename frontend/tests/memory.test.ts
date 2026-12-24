import {test} from 'node:test'
import assert from 'node:assert/strict'
import {MemoryPanelState,memoryActivity} from '../src/services/memory.ts'
import {createPinia,setActivePinia} from 'pinia'
import {useChatStore} from '../src/stores/chat.ts'

test('memory panel loads, edits, reuses retry key and displays errors without losing rows',async()=>{
  const row={id:'r',kind:'preference',preference_key:'answer_length',value:'concise',text:'answer_length: concise',record_version:1} as any
  const keys:string[]=[];let fails=true
  const state=new MemoryPanelState({
    list:async()=>({items:[row],total:1,page:1,page_size:20}),detail:async()=>row,
    edit:async(_key:string,value:string,_version:number,key:string)=>{keys.push(key);if(fails)throw new Error('暂时不可用');return {...row,value,record_version:2}},
    remove:async()=>({status:'deleted'})
  })
  await state.load();assert.equal(state.items.length,1)
  await state.select(row);state.value='detailed'
  await state.save();assert.match(state.error,/暂时不可用/);assert.equal(state.items[0].record_version,1)
  fails=false;await state.save();assert.equal(keys[0],keys[1]);assert.equal(state.selected?.record_version,2)
  await state.forget();assert.equal(state.selected,null)
})

test('memory panel passes the selected conversation when loading records',async()=>{
  const calls:string[]=[]
  const state=new MemoryPanelState({
    list:async(_page:number,conversationId?:string)=>{calls.push(conversationId??'none');return {items:[],total:0,page:1,page_size:20}},
    detail:async()=>({} as any),edit:async()=>({} as any),remove:async()=>({})
  })
  await state.load(1,'conversation-a'); await state.load(1,'conversation-b')
  assert.deepEqual(calls,['conversation-a','conversation-b'])
})

test('memory activity rejects private content and malformed status',()=>{
  const activity={activity_id:'a',operation:'search',consumer_id:'planner',status:'empty',result_count:0,elapsed_ms:4,error_code:null}
  assert.equal(memoryActivity(activity).status,'empty')
  assert.throws(()=>memoryActivity({...activity,text:'private'}))
  assert.throws(()=>memoryActivity({...activity,status:'unknown'}))
})

test('source read activity decodes without exposing original content',()=>{
  const activity={activity_id:'source',operation:'read_source',consumer_id:'planner',status:'succeeded',result_count:5,elapsed_ms:2,error_code:null}
  assert.equal(memoryActivity(activity).operation,'read_source')
  assert.throws(()=>memoryActivity({...activity,messages:[{content:'private original'}]}))
})

test('history query activity decodes and rejects filters and original messages',()=>{
  const activity={activity_id:'history',operation:'query_history',consumer_id:'planner',status:'succeeded',result_count:20,elapsed_ms:2,error_code:null}
  assert.equal(memoryActivity(activity).operation,'query_history')
  assert.throws(()=>memoryActivity({...activity,filters:{keywords:['private']}}))
  assert.throws(()=>memoryActivity({...activity,messages:[{content:'private'}]}))
})

test('unified retrieval activity accepts only safe status projection',()=>{
  const activity={activity_id:'retrieval',operation:'retrieve',consumer_id:'planner',status:'succeeded',result_count:10,elapsed_ms:2,error_code:null}
  assert.equal(memoryActivity(activity).operation,'retrieve')
  assert.throws(()=>memoryActivity({...activity,query:'private question'}))
  assert.throws(()=>memoryActivity({...activity,items:[{content:'private'}]}))
})

test('memory activity deduplicates SSE and restores from GET without another POST',async()=>{
  setActivePinia(createPinia())
  const original=globalThis.fetch
  const activity={activity_id:'a1',operation:'search',consumer_id:'planner',status:'empty',result_count:0,elapsed_ms:1,error_code:null}
  let posts=0
  globalThis.fetch=async(url,init)=>{
    if(String(url).endsWith('/chat/stream')){
      posts++
      const records=[{type:'accepted',user_message_id:'u',assistant_message_id:'a'},
        {type:'memory_status',memory_activity:activity},{type:'memory_status',memory_activity:activity},
        {type:'message_delta',message_id:'a',content:'回答'}]
      const content=records.map((event,i)=>'event: '+event.type+'\n'+'data: '+JSON.stringify({request_id:'req',run_id:'run',conversation_id:'c',event_seq:i+1,...event})+'\n\n').join('')
      return new Response(new ReadableStream({start(controller){controller.enqueue(new TextEncoder().encode(content));controller.close()}}))
    }
    if(String(url).includes('/chat/runs/'))return new Response(JSON.stringify({data:{run_id:'run',conversation_id:'c',status:'completed',
      user_message:{id:'u',run_id:'run',role:'user',content:'问题',status:'completed'},
      assistant_message:{id:'a',run_id:'run',role:'assistant',content:'已保存回答',status:'completed',memory_activity:[activity]}}}))
    return new Response(JSON.stringify({data:{items:[],total:0}}))
  }
  try{
    const chat=useChatStore();chat.conversationId='c';await chat.sendMessage('问题')
    assert.equal(posts,1);assert.equal(chat.messages[1].content,'已保存回答')
    assert.equal(chat.messages[1].memory_activity?.length,1)
  }finally{globalThis.fetch=original}
})
test('profile activity accepts bounded safe metadata and rejects private values',()=>{
  const activity={activity_id:'profile',operation:'profile',consumer_id:'maintenance',status:'empty',result_count:0,elapsed_ms:2,error_code:null}
  assert.equal(memoryActivity(activity).operation,'profile')
  assert.throws(()=>memoryActivity({...activity,preferences:['private']}))
})
