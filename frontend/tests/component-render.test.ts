import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import {createRequire} from 'node:module'
import {createSSRApp} from 'vue'
import {renderToString} from '@vue/server-renderer'
import {parse,compileScript} from '@vue/compiler-sfc'
import ts from 'typescript'
import {taskPresentation} from '../src/services/multi.ts'
import {plannerKnowledge,goalText} from '../src/services/plannerLoop.ts'
import {MemoryPanelState,preferenceNames} from '../src/services/memory.ts'

test('actual agent status explains failure without inventing a business preview',async()=>{
  const source=await readFile(new URL('../src/components/AgentStatus.vue',import.meta.url),'utf8')
  const {descriptor}=parse(source)
  const compiled=compileScript(descriptor,{id:'failure-test',inlineTemplate:true})
  const js=ts.transpileModule(compiled.content,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText
  const result={exports:{}} as any
  new Function('require','module','exports',js)(createRequire(import.meta.url),result,result.exports)
  const metadata={routing:null,execution:{status:'failed',error_code:'MODEL_TIMEOUT'},preview_ids:[]}
  const html=await renderToString(createSSRApp(result.exports.default,{metadata,messageStatus:'failed'}))
  assert.match(html,/回答生成超时/);assert.doesNotMatch(html,/业务预览/)
  const withPreview=await renderToString(createSSRApp(result.exports.default,{metadata:{...metadata,preview_ids:['p']},messageStatus:'failed'}))
  assert.match(withPreview,/业务预览/)
})

test('actual academic source cards render versioned links, abstract scope and escaped content',async()=>{
  const source=await readFile(new URL('../src/components/AcademicSources.vue',import.meta.url),'utf8')
  const {descriptor}=parse(source)
  const compiled=compileScript(descriptor,{id:'academic-test',inlineTemplate:true})
  const js=ts.transpileModule(compiled.content,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText
  const result={exports:{}} as any
  new Function('require','module','exports',js)(createRequire(import.meta.url),result,result.exports)
  const html=await renderToString(createSSRApp(result.exports.default,{metadata:{schema_version:1,basis:'abstract',cited_source_ids:['P1'],sources:[{
    source_id:'P1',provider:'arxiv',paper_id:'2301.12345',version:3,title:'<script>alert(1)</script>',authors:['A'],
    abs_url:'https://arxiv.org/abs/2301.12345v3',published_at:'2023-01-01T00:00:00Z',excerpt:'<img src=x onerror=alert(1)>',abstract_complete:false}]}}))
  assert.match(html,/https:\/\/arxiv.org\/abs\/2301.12345v3/)
  assert.match(html,/摘要/);assert.match(html,/v3/);assert.match(html,/&lt;script&gt;/)
  assert.doesNotMatch(html,/<script>|<img src=x/)
})

test('actual multi-agent component renders safe errors, grouped tools, sources and saved previews',async()=>{
  const source=await readFile(new URL('../src/components/MultiAgentStatus.vue',import.meta.url),'utf8')
  const {descriptor}=parse(source)
  const compiled=compileScript(descriptor,{id:'multi-test',inlineTemplate:true})
  const js=ts.transpileModule(compiled.content,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText
  const localRequire=createRequire(import.meta.url)
  const load=(name:string)=>{
    if(name==='../services/multi')return {taskPresentation}
    if(name.endsWith('ToolCalls.vue'))return {default:{props:['calls'],template:'<ul><li v-for="call in calls">{{ call.tool_name }}</li></ul>'}}
    if(name.endsWith('KnowledgeSources.vue'))return {default:{props:['metadata'],template:'<span>来源 {{ metadata.sources[0].title }}</span>'}}
    return localRequire(name)
  }
  const result={exports:{}} as any
  new Function('require','module','exports',js)(load,result,result.exports)
  const base={task_id:'t1',ordinal:1,intent:'knowledge',agent_id:'knowledge_agent',status:'completed',content:'<script>alert(1)</script>',
    knowledge:{sources:[{title:'校园规定'}]},preview_ids:[],error:null}
  const html=await renderToString(createSSRApp(result.exports.default,{messageStatus:'completed',
    metadata:{orchestration:{planning_status:'completed',aggregate_status:'partial_success',tasks:[base,{...base,task_id:'t2',ordinal:2,intent:'billing',agent_id:'billing_agent',status:'failed',content:'',knowledge:null,preview_ids:['p'],error:{message:'查询失败，请重试'}}]}},
    calls:[{task_id:'t2',tool_call_id:'call',tool_name:'list_bills'}]}))
  assert.match(html,/部分事项已完成/);assert.match(html,/查询失败，请重试/);assert.match(html,/业务预览/)
  assert.match(html,/来源 校园规定/);assert.match(html,/list_bills/);assert.match(html,/&lt;script&gt;/)
  assert.doesNotMatch(html,/<script>alert/)
})

test('actual planner-loop component renders batches, steps, failures, clarification and previews safely',async()=>{
  const source=await readFile(new URL('../src/components/PlannerLoopStatus.vue',import.meta.url),'utf8')
  const {descriptor}=parse(source)
  const compiled=compileScript(descriptor,{id:'planner-test',inlineTemplate:true})
  const js=ts.transpileModule(compiled.content,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText
  const localRequire=createRequire(import.meta.url)
  const load=(name:string)=>{
    if(name==='../services/plannerLoop')return {plannerKnowledge,goalText}
    if(name.endsWith('ToolCalls.vue'))return {default:{props:['calls'],template:'<span>工具记录</span>'}}
    if(name.endsWith('KnowledgeSources.vue'))return {default:{props:['metadata'],template:'<span>资料来源</span>'}}
    return localRequire(name)
  }
  const result={exports:{}} as any
  new Function('require','module','exports',js)(load,result,result.exports)
  const html=await renderToString(createSSRApp(result.exports.default,{messageStatus:'completed',calls:[],metadata:{
    rounds:[{round_no:1},{round_no:2}],goals:[{goal_id:'g1',intent:'venue',spec:{objective:'预约'},assessment:{status:'awaiting_confirmation'}}],evidence:[],
    final_answer:{composition_status:'deterministic_fallback'},termination:{resolved:false},tasks:[{
      assignment:{task_id:'t1',round_no:2,agent_id:'venue_agent',objective:'<script>alert(1)</script>'},status:'failed',
      steps:[{step_no:1,action_kind:'tool',status:'succeeded'}],report:{answer:'',preview_ids:['p'],error:{message:'回答失败，预览已保留'},
        unresolved_items:[{message:'请补充日期',missing_fields:['date']}]}}]}}))
  assert.match(html,/第 2 批处理/);assert.match(html,/步骤 1/);assert.match(html,/回答失败/);assert.match(html,/业务预览/)
  assert.match(html,/请补充日期/);assert.match(html,/预览待确认/);assert.match(html,/&lt;script&gt;/)
  assert.doesNotMatch(html,/<script>alert/)
})

test('actual memory panel renders its open empty state without extraction confirmation',async()=>{
  const source=await readFile(new URL('../src/components/MemoryPanel.vue',import.meta.url),'utf8')
  const {descriptor}=parse(source)
  const compiled=compileScript(descriptor,{id:'memory-test',inlineTemplate:true})
  const js=ts.transpileModule(compiled.content,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText
  const localRequire=createRequire(import.meta.url)
  let setup:any
  const load=(name:string)=>{
    if(name==='../services/api')return {request:async()=>{throw new Error('记忆服务暂时不可用')}}
    if(name==='../services/memory')return {MemoryPanelState,preferenceNames}
    if(name==='vue')return {...localRequire(name),ref:()=>({value:true})}
    return localRequire(name)
  }
  const result={exports:{}} as any
  new Function('require','module','exports',js)(load,result,result.exports)
  const component=result.exports.default,original=component.setup
  component.setup=(props:any,ctx:any)=>{const render=original(props,ctx);setup=render;return render}
  const html=await renderToString(createSSRApp(component,{refreshKey:0}))
  assert.match(html,/我的长期记忆/);assert.match(html,/偏好可能为空/);assert.match(html,/刷新/)
  assert.doesNotMatch(html,/确认学习|确认提取/)
  assert.equal(typeof setup,'function')
})

test('actual memory activity renders original source and history query states',async()=>{
  const source=await readFile(new URL('../src/components/MemoryActivity.vue',import.meta.url),'utf8')
  const {descriptor}=parse(source)
  const compiled=compileScript(descriptor,{id:'source-read-test',inlineTemplate:true})
  const js=ts.transpileModule(compiled.content,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText
  const result={exports:{}} as any
  new Function('require','module','exports',js)(createRequire(import.meta.url),result,result.exports)
  const html=await renderToString(createSSRApp(result.exports.default,{activities:[{activity_id:'s',operation:'read_source',
    consumer_id:'general_agent',status:'succeeded',result_count:5,elapsed_ms:2,error_code:null},
    {activity_id:'h',operation:'query_history',consumer_id:'planner',status:'succeeded',result_count:20,elapsed_ms:2,error_code:null},
    {activity_id:'r',operation:'retrieve',consumer_id:'planner',status:'succeeded',result_count:10,elapsed_ms:2,error_code:null},
    {activity_id:'p',operation:'profile',consumer_id:'maintenance',status:'empty',result_count:0,elapsed_ms:2,error_code:null}]}))
  assert.match(html,/查看历史原文/);assert.match(html,/已完成/);assert.match(html,/5 条/)
  assert.match(html,/查询对话记录/);assert.match(html,/20 条/)
  assert.match(html,/检索记忆/);assert.match(html,/10 条/)
  assert.match(html,/整理用户画像/)
})
test('actual memory panel displays and edits a preference outside built-in categories',async()=>{
  const source=await readFile(new URL('../src/components/MemoryPanel.vue',import.meta.url),'utf8')
  const {descriptor}=parse(source)
  const compiled=compileScript(descriptor,{id:'custom-profile',inlineTemplate:true})
  const js=ts.transpileModule(compiled.content,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText
  const localRequire=createRequire(import.meta.url)
  const row={id:'custom',kind:'preference',preference_key:'learning_style',value:'先给示例',text:'learning_style: 先给示例',
    record_version:1,basis:'explicit',source_conversation_id:null} as any
  class State extends MemoryPanelState {
    constructor(api:any){super(api);this.items=[row];this.selected=row;this.value=row.value;this.total=1}
  }
  const load=(name:string)=>{
    if(name==='../services/api')return {request:async()=>{throw new Error('offline')}}
    if(name==='../services/memory')return {MemoryPanelState:State,preferenceNames}
    if(name==='vue')return {...localRequire(name),ref:()=>({value:true})}
    return localRequire(name)
  }
  const result={exports:{}} as any
  new Function('require','module','exports',js)(load,result,result.exports)
  const html=await renderToString(createSSRApp(result.exports.default,{refreshKey:0}))
  assert.match(html,/learning_style：先给示例/);assert.match(html,/保存修改/);assert.match(html,/删除这条记忆/)
})
