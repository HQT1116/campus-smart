import {test,afterEach} from 'node:test'
import assert from 'node:assert/strict'
import {createPinia,setActivePinia} from 'pinia'
import {useChatStore} from '../src/stores/chat.ts'
import {streamChat} from '../src/services/api.ts'
import {checkMultiMetadata,taskPresentation} from '../src/services/multi.ts'

const originalFetch=globalThis.fetch
afterEach(()=>{globalThis.fetch=originalFetch})
const routing={schema_version:1,route_type:'multi_agent',intents:['venue','billing'],target_agents:['venue_agent','billing_agent'],reason_code:'multiple_intents',source:'llm',elapsed_ms:1,context_version:0}
function task(i=1,status='queued') {return {task_id:'t'+i,ordinal:i,intent:i===1?'venue':'billing',agent_id:i===1?'venue_agent':'billing_agent',status,answer_status:status==='completed'?'answered':null,content:status==='completed'?'成功结果':'',knowledge:null,preview_ids:[],error:status==='failed'?{code:'TOOL_TIMEOUT',message:'本事项失败'}:null,elapsed_ms:['completed','failed'].includes(status)?1:null,usage:null}}
function orchestration(status='running') {return {schema_version:1,strategy:'independent_parallel',planning_status:'completed',plan_decision:'execute',plan_reason_code:'independent_tasks',memory_context_version:1,tasks:[task(1,status==='partial_success'?'completed':'queued'),task(2,status==='partial_success'?'failed':'queued')],aggregate_status:status,error:null}}
function metadata(){return {schema_version:3,answer_mode:'auto',answer_status:'partial_answer',routing,orchestration:orchestration('partial_success'),preview_ids:[],usage_breakdown:{preparation:null,planner:null,tasks:[{task_id:'t1',usage:null},{task_id:'t2',usage:null}],complete:false}}}
function response(records:Record<string,unknown>[]) {
  return new Response(records.map((e,i)=>'event: '+e.type+'\ndata: '+JSON.stringify({request_id:'req',run_id:'run',conversation_id:'c',event_seq:i+1,...e})+'\n\n').join('').replaceAll('\\n','\n'))
}
function records(){return [{type:'accepted',user_message_id:'u',assistant_message_id:'a'},{type:'routing_result',routing},
  {type:'planning_start',strategy:'independent_parallel'},
  {type:'plan_result',decision:'execute',reason_code:'independent_tasks',tasks:[task(),task(2)].map(({task_id,ordinal,intent,agent_id})=>({task_id,ordinal,intent,agent_id}))},
  {type:'task_start',task_id:'t1',agent_id:'venue_agent'},{type:'task_start',task_id:'t2',agent_id:'billing_agent'},
  {type:'task_result',task:task(1,'completed')},{type:'task_error',task:task(2,'failed')},
  {type:'message_delta',message_id:'a',content:'场馆成功，账单失败'},
  {type:'done',message_id:'a',status:'completed',metadata_schema_version:3,answer_status:'partial_answer',orchestration:orchestration('partial_success'),preview_ids:[]}]}

test('v3 restores partial results and rejects mismatched tasks or fake success',()=>{
  checkMultiMetadata(metadata())
  for(const mutate of [(m:any)=>m.orchestration.tasks[1].ordinal=1,(m:any)=>m.orchestration.tasks[1].agent_id='venue_agent',
    (m:any)=>m.orchestration.tasks[1].content='未经验证的文字',(m:any)=>m.answer_status='answered',
    (m:any)=>m.preview_ids=['unowned'],(m:any)=>m.extra=true]){
    const value=metadata();mutate(value);assert.throws(()=>checkMultiMetadata(value))
  }
})

test('partial error keeps stream open and child text stays in task cards',async()=>{
  setActivePinia(createPinia())
  globalThis.fetch=async(url)=>{
    if(String(url).endsWith('/conversations'))return Response.json({data:{conversation_id:'c',title:'new'}})
    if(String(url).endsWith('/chat/stream'))return response(records())
    return Response.json({data:{items:[],total:0}})
  }
  const chat=useChatStore();chat.answerMode='auto';await chat.sendMessage('查场馆和账单')
  assert.equal(chat.error,undefined);assert.equal(chat.messages[1].status,'completed')
  assert.equal(chat.messages[1].content,'场馆成功，账单失败')
  assert.equal((chat.messages[1].metadata as any).orchestration.tasks[0].content,'成功结果')
  assert.equal((chat.messages[1].metadata as any).orchestration.aggregate_status,'partial_success')
})

test('task error before start allowed only for budget-not-started',async()=>{
  for(const code of ['TASK_NOT_STARTED','TOOL_TIMEOUT']){
    const r=records().slice(0,4).concat({type:'task_error',task:{...task(1,'failed'),error:{code,message:'未执行'}}} as any,
      {type:'error',code:'CHAT_TIMEOUT'} as any)
    globalThis.fetch=async()=>response(r)
    if(code==='TASK_NOT_STARTED')await streamChat('c','k','q',()=>{},new AbortController().signal,'auto')
    else await assert.rejects(streamChat('c','k','q',()=>{},new AbortController().signal,'auto'))
  }
})

test('broken multi stream restores saved cards with GET and never repeats POST',async()=>{
  setActivePinia(createPinia());let posts=0,gets=0
  globalThis.fetch=async(url)=>{
    if(String(url).endsWith('/conversations'))return Response.json({data:{conversation_id:'c',title:'new'}})
    if(String(url).endsWith('/chat/stream')){posts++;return response(records().slice(0,7))}
    if(String(url).includes('/chat/runs/')){gets++;return Response.json({data:{run_id:'run',conversation_id:'c',status:'completed',
      user_message:{id:'u',role:'user',content:'q',status:'completed'},assistant_message:{id:'a',role:'assistant',content:'已保存汇总',status:'completed',metadata:metadata()}}})}
    return Response.json({data:{items:[],total:0}})
  }
  const chat=useChatStore();chat.answerMode='auto';await chat.sendMessage('q')
  assert.equal(posts,1);assert.equal(gets,1);assert.equal(chat.error,undefined)
  assert.equal((chat.messages[1].metadata as any).orchestration.tasks[0].content,'成功结果')
})

test('task presentation distinguishes failure, previews and source groups',()=>{
  const card=taskPresentation({...task(2,'failed'),preview_ids:['p']} as any,[])
  assert.equal(card.state,'处理失败');assert.equal(card.title,'账单服务');assert.equal(card.hasPreview,true)
  assert.equal(card.error,'本事项失败')
})

test('completed history rejects an orchestration that is still running',async()=>{
  const {getRun}=await import('../src/services/api.ts')
  const meta={...metadata(),answer_status:'pending',orchestration:orchestration('running')}
  globalThis.fetch=async()=>Response.json({data:{assistant_message:{status:'completed',metadata:meta}}})
  await assert.rejects(getRun('run'))
})
