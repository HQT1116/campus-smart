import {test} from 'node:test'
import assert from 'node:assert/strict'
import {checkPlannerMetadata,PlannerStreamState} from '../src/services/plannerLoop.ts'
import {afterEach} from 'node:test'
import {createPinia,setActivePinia} from 'pinia'
import {useChatStore} from '../src/stores/chat.ts'
const originalFetch=globalThis.fetch
afterEach(()=>{globalThis.fetch=originalFetch})

export function fixture() {
  return {schema_version:4,answer_mode:'auto',strategy:'planner_loop',
    routing:{schema_version:1,route_type:'multi_agent',intents:['venue','billing'],target_agents:['venue_agent','billing_agent'],reason_code:'multiple_intents',source:'llm',elapsed_ms:0,context_version:0},
    goals:['venue','billing'].map((intent,i)=>({goal_id:'g'+(i+1),intent,spec:null,assessment:{goal_id:'g'+(i+1),status:'pending',supporting_task_ids:[],evidence_refs:[],unresolved_item_refs:[]}})),
    rounds:[],tasks:[],evidence:[],final_answer:null,termination:null,usage_breakdown:{llm_calls:1,action_calls:0,complete:false}}
}
test('v4 decoder keeps old protocol independent and rejects unknown versions and internals',()=>{
  checkPlannerMetadata(fixture())
  for(const version of [true,3,5])assert.throws(()=>checkPlannerMetadata({...fixture(),schema_version:version}))
  assert.throws(()=>checkPlannerMetadata({...fixture(),thought:'hidden'}))
})
test('v4 stream rejects fabricated done and backwards task transitions',()=>{
  const stream=new PlannerStreamState(fixture().routing)
  stream.consume({type:'orchestration_start',metadata_schema_version:4,metadata:fixture()})
  assert.throws(()=>stream.consume({type:'done',metadata_schema_version:4,metadata:fixture()}))
  assert.throws(()=>stream.consume({type:'message_delta',content:'premature'}))
})
test('v4 rejects mismatched goal coverage, source identity, and unfinished terminal tasks',()=>{
  const f=fixture()
  assert.throws(()=>checkPlannerMetadata({...f,goals:f.goals.slice(0,1)}))
  assert.throws(()=>checkPlannerMetadata({...f,evidence:[{evidence_id:'e1',task_id:'t8'}]}))
  assert.throws(()=>checkPlannerMetadata({...f,termination:{decision:'finalize',reason_code:'goals_satisfied',resolved:true,partial:false,error:null}}))
})

function finished() {
  const m=fixture() as Record<string,unknown>
  const goals=fixture().goals.map(g=>({...g,assessment:{...g.assessment,status:'unable_to_complete'}}))
  m.goals=goals
  m.termination={decision:'unable_to_complete',reason_code:'unsupported_capability',resolved:false,partial:false,error:null}
  m.final_answer={decision:'unable_to_complete',sections:goals.map(g=>({goal_ids:[g.goal_id],text:'暂时无法处理，请补充信息。',task_refs:[],evidence_refs:[]})),
    user_requests:[],goal_statuses:goals.map(g=>g.assessment),preview_ids:[],evidence:[],composition_status:'deterministic_fallback',content:'当前无法处理这两个事项。'}
  return m
}
function response(records:Record<string,unknown>[]) {
  return new Response(records.map((e,i)=>'event: '+e.type+String.fromCharCode(10)+'data: '+JSON.stringify({request_id:'req',run_id:'run',conversation_id:'c',event_seq:i+1,...e})+String.fromCharCode(10,10)).join(''))
}
test('v4 store receives final projection and restores broken streams using GET without replay',async()=>{
  for(const broken of [false,true]){
    setActivePinia(createPinia());let posts=0,gets=0
    globalThis.fetch=async url=>{
      if(String(url).endsWith('/conversations'))return Response.json({data:{conversation_id:'c',title:'new'}})
      if(String(url).endsWith('/chat/stream')){
        posts++
        const records=[{type:'accepted',user_message_id:'u',assistant_message_id:'a'},
          {type:'routing_result',routing:fixture().routing},
          {type:'orchestration_start',strategy:'planner_loop',metadata_schema_version:4,metadata:fixture()}]
        return response(broken?records:records.concat([
          {type:'synthesis_start',metadata:{...finished(),final_answer:null,termination:null}},
          {type:'synthesis_result',metadata:finished()},
          {type:'message_delta',message_id:'a',content:'当前无法处理这两个事项。'},
          {type:'done',message_id:'a',metadata_schema_version:4,metadata:finished()}]))
      }
      if(String(url).includes('/chat/runs/')){
        gets++;return Response.json({data:{run_id:'run',conversation_id:'c',status:'completed',
          user_message:{id:'u',role:'user',content:'q',status:'completed'},assistant_message:{id:'a',role:'assistant',content:'当前无法处理这两个事项。',status:'completed',metadata:finished()}}})
      }
      return Response.json({data:{items:[],total:0}})
    }
    const chat=useChatStore();chat.answerMode='auto';await chat.sendMessage('查询场馆与账单')
    assert.equal(posts,1);assert.equal(gets,broken?1:0);assert.equal(chat.error,undefined)
    assert.equal(chat.messages[1]?.status,'completed');assert.equal(chat.messages[1]?.metadata?.schema_version,4)
  }
})
