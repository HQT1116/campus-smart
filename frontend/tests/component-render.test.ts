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
