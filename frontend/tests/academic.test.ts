import {test} from 'node:test'
import assert from 'node:assert/strict'
import {checkAcademic,checkV5,initialV5,checkRoutingV2,V5StreamState} from '../src/services/academic.ts'
import {streamChat,getRun} from '../src/services/api.ts'
import {afterEach} from 'node:test'
import {createPinia,setActivePinia} from 'pinia'
import {useChatStore} from '../src/stores/chat.ts'
const originalFetch=globalThis.fetch
afterEach(()=>{globalThis.fetch=originalFetch})

const source={source_id:'P1',provider:'arxiv',paper_id:'2301.12345',version:3,title:'Retrieval',authors:['A'],
  abs_url:'https://arxiv.org/abs/2301.12345v3',doi:null,published_at:'2023-01-01T00:00:00Z',updated_at:'2023-02-01T00:00:00Z',
  excerpt:'Uses retrieval.',abstract_complete:true,observed_at:'2026-12-21T00:00:00Z'}
export const routing={schema_version:2,route_type:'single_agent',intents:['academic'],target_agents:['academic_agent'],reason_code:'single_intent',source:'llm',elapsed_ms:0,context_version:0} as const
test('paper snapshot rejects arbitrary URLs and fabricated citations',()=>{
  checkAcademic({schema_version:1,basis:'abstract',sources:[source],cited_source_ids:['P1']})
  assert.throws(()=>checkAcademic({schema_version:1,basis:'abstract',sources:[{...source,abs_url:'https://evil.test'}],cited_source_ids:[]}))
  assert.throws(()=>checkAcademic({schema_version:1,basis:'abstract',sources:[source],cited_source_ids:['P2']}))
})
test('v5 single state preserves academic capability and rejects extra fields',()=>{
  checkRoutingV2(routing)
  const value=initialV5(routing)
  checkV5(value)
  assert.throws(()=>checkV5({...value,secret:'unexpected'}))
  assert.throws(()=>checkV5({...value,state:{...value.state,academic:{schema_version:1,basis:'abstract',sources:[source],cited_source_ids:[]}}}))
})

test('academic SSE updates source cards and done',async()=>{
  const final=initialV5(routing)
  if(final.execution_kind!=='single')throw new Error('fixture')
  final.state={agent_id:'academic_agent',answer_status:'answered',knowledge:null,preview_ids:[],
    academic:{schema_version:1,basis:'abstract',sources:[source],cited_source_ids:['P1']},
    execution:{agent_id:'academic_agent',effective_mode:'academic',status:'completed',elapsed_ms:2,error_code:null}}
  const execution={...final.state.execution,status:'running',elapsed_ms:null}
  const records=[{type:'accepted',user_message_id:'u',assistant_message_id:'a'},
    {type:'routing_result',routing},{type:'agent_start',execution},
    {type:'academic_result',academic:{...final.state.academic,cited_source_ids:[]}},
    {type:'message_delta',message_id:'a',content:'摘要 [P1]'},
    {type:'done',message_id:'a',status:'completed',metadata_schema_version:5,metadata:final}]
  const requests:string[]=[]
  globalThis.fetch=async(input,init)=>{
    requests.push((init?.method??'GET')+' '+String(input))
    if(String(input).endsWith('/chat/stream'))return new Response(records.map((r,i)=>'event: '+r.type+'\ndata: '+JSON.stringify({run_id:'r',conversation_id:'c',request_id:'q',event_seq:i+1,...r})+'\n\n').join(''))
    return new Response(JSON.stringify({data:{items:[],total:0},error:null}))
  }
  setActivePinia(createPinia());const store=useChatStore();store.conversationId='c';store.answerMode='auto'
  await store.sendMessage('Find retrieval papers')
  const message=store.messages.at(-1)!
  assert.equal(message.status,'completed');assert.deepEqual(message.metadata,final)
  assert.equal(message.content,'摘要 [P1]');assert.equal(requests.filter(s=>s.startsWith('POST')).length,1)
})

test('v5 stream cannot restart planning and discard active tasks',()=>{
  const route={...routing,route_type:'multi_agent',reason_code:'multiple_intents',intents:['billing','academic'],target_agents:['billing_agent','academic_agent']} as const
  const stream=new V5StreamState(route as any)
  stream.consume({type:'planning_start',strategy:'independent_parallel'})
  assert.throws(()=>stream.consume({type:'planning_start',strategy:'independent_parallel'}))
})

test('v5 loop allows five goals and still limits each batch to four',()=>{
  const intents=['general','knowledge','venue','billing','academic']
  const route={...routing,route_type:'multi_agent',reason_code:'multiple_intents',intents,target_agents:intents.map(i=>i+'_agent')}
  const state={schema_version:5,answer_mode:'auto',strategy:'planner_loop',routing:route,
    goals:intents.map((intent,i)=>({goal_id:'g'+(i+1),intent,spec:null,assessment:{goal_id:'g'+(i+1),status:'pending',supporting_task_ids:[],evidence_refs:[],unresolved_item_refs:[]}})),
    rounds:[],tasks:[],evidence:[],final_answer:null,termination:null,usage_breakdown:{llm_calls:0,action_calls:0,complete:false}}
  checkV5({schema_version:5,answer_mode:'auto',execution_kind:'planner_loop',routing:route,state})
  assert.throws(()=>checkV5({schema_version:5,answer_mode:'auto',execution_kind:'planner_loop',routing:route,state:{...state,rounds:[{round_no:1,plan_status:'completed',task_ids:['t1','t2','t3','t4','t5'],review_status:'pending',validated_decision:null,safe_reason_code:null}]}}))
})

test('broken academic stream restores v5 papers using GET without repeating POST',async()=>{
  const metadata=initialV5(routing)
  if(metadata.execution_kind!=='single')throw new Error('fixture')
  metadata.state={agent_id:'academic_agent',answer_status:'answered',knowledge:null,preview_ids:[],
    academic:{schema_version:1,basis:'abstract',sources:[source],cited_source_ids:['P1']},
    execution:{agent_id:'academic_agent',effective_mode:'academic',status:'completed',elapsed_ms:2,error_code:null}}
  let posts=0,reads=0
  const snapshot={run_id:'r',conversation_id:'c',status:'completed',user_message:{id:'u',role:'user',content:'论文',status:'completed'},
    assistant_message:{id:'a',role:'assistant',content:'摘要 [P1]',status:'completed',metadata}}
  globalThis.fetch=async(input)=>{
    const url=String(input)
    if(url.endsWith('/chat/stream')){
      posts++
      return new Response([{type:'accepted',user_message_id:'u',assistant_message_id:'a'},
        {type:'routing_result',routing},{type:'agent_start',execution:{...metadata.state.execution,status:'running',elapsed_ms:null}}]
        .map((r,i)=>'event: '+r.type+'\ndata: '+JSON.stringify({run_id:'r',conversation_id:'c',request_id:'q',event_seq:i+1,...r})+'\n\n').join(''))
    }
    if(url.includes('/chat/runs/')){reads++;return Response.json({data:snapshot})}
    return Response.json({data:{items:[],total:0}})
  }
  setActivePinia(createPinia());const store=useChatStore();store.conversationId='c';store.answerMode='auto'
  await store.sendMessage('论文')
  assert.equal(posts,1);assert.equal(reads,1);assert.equal(store.error,undefined)
  assert.deepEqual(store.messages.at(-1)!.metadata,metadata)
  // A forged task owner cannot enter restored tool activity.
  snapshot.assistant_message={...snapshot.assistant_message,tool_calls:[{tool_call_id:'bad',tool_name:'search_papers',task_id:'t8',status:'succeeded',elapsed_ms:1,error_code:null,message:'done'}]} as any
  await assert.rejects(getRun('r'))
})
