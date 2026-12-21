# 情景记忆来源原文回查开发计划

**2026-12-21收尾更新：来源读取已完成，并支持统一retrieve_memory在同消费者/父run中成功命中的情景。** 当前Recall决策最多9次，新检索每消费者4次/父run8次；本计划下方“最多5次决策”和“.env触发值5”均为2026-12-20历史快照。2026-12-21上次已核实15/5，本次不读取/修改真实.env。现行契约见 [统一检索](../../design/unified-memory-retrieval.md)，验证及下一模块见 [交接](../../HANDOFF.md)。

> **For agentic workers:** Use superpowers:executing-plans to implement this plan task-by-task. 本次用户已要求文档后立即编码，在当前codex分支顺序执行，不委派、不额外提交或切换工作区。

**Goal:** Agent主动检索情景摘要后，按需读取其来源原文以核对具体表达。

**Architecture:** 复用SQL来源链与消费者私人observations；新增typed读取动作、SQL资源级核验、独立读取配额和安全活动。原文交付前重新验证，保持固定工作快照、15/5压缩与业务确认约束。

**Tech Stack:** 现有Python/FastAPI/Pydantic/SQLAlchemy、Vue/TypeScript；复用已有库API，无新依赖/表/迁移。

**Spec:** [三级记忆方案6.4](../../design/three-level-memory.md#64-情景来源原文回查2026-12-18-增量)。

**历史执行状态（2026-12-20）：** 三项完成，证据见 [实施记录](../../implementation-three-level-memory.md)。当时后端631 passed/8 skipped/12 warnings、前端48 passed、构建/diff通过，真实模型/浏览器/独立MySQL/Redis未复验；当时曾发现.env触发值5与固定15冲突，2026-12-21已另核实恢复15/5。不要根据旧快照重复修改真实配置。

## Global Constraints

- 默认每次2400 UTF-8估算字节、最多5条，单条过长标记片段；offset0–4。
- 同消费者同父run已检索episodic才可读取；只返回该记录的5条来源，归属/状态/版本/revision/hash必须有效。
- 读取每消费者2次/父run4次/3秒；控制器最多5次模型决策，共享现有父动作预算。
- 无默认长期注入，无业务证据/参数绑定/授权，无真实.env改动或生产数据迁移。

### Task 1：类型、SQL来源、配额与读取服务

文件：backend/app/schemas/memory.py、repositories/memory.py、services/memory_search.py、services/run_budget.py、core/config.py；测试backend/tests/test_memory_source.py。

接口：MemorySourceArgs(memory_id,offset=0,limit=5)、MemorySourceResult；MemoryObservation=MemorySearchResult|MemorySourceResult；repo.source_messages(user,memory_id,version,max_revision)返回已核验WorkingMessage列表；search.read_source(context,consumer,args,prepared,results)返回MemorySourceResult。

- [x] 先写正常读取/未先命中/跨消费者/跨用户/删除与过期/参数错误/超长与分页/审计失败测试，运行确认失败。
- [x] 在现有模型上增加类型与严格参数；SQL过滤有效情景并核验committed来源hash；读服务只依赖已有检索结果授权，独立计额、审计后交付。
- [x] 定向pytest验证正常结果为问题0/回答0/问题1/回答1/问题2，工作记忆仍从seq6开始，读取不新增Embedding。

```python
args = MemorySourceArgs(memory_id=hit.memory_id, offset=0, limit=5)
result = await search.read_source(context, 'general_agent', args, prepared, [matched])
assert [m.content for m in result.source.messages] == ['问题0','回答0','问题1','回答1','问题2']
```

### Task 2：控制器、Planner/专业Agent接入与模型预算

文件：adapters/memory_recall.py、adapters/agent_runtime.py、schemas/{agent_runtime,orchestration,planner_loop}.py、services/{memory_search,memory,react_runtime}.py；测试test_memory_source.py、test_memory_actions.py、test_memory_adapters.py、test_three_level_memory_integration.py。

- [x] 补模型search→read_source→continue的真实HTTP替身测试和ReAct search→memory_read_source→finish测试，先失败。
- [x] 控制器提供remaining_source_reads，最多5决策；ReAct读结果仅进入memory_observations，公开步骤只含安全字段。所有模型交付前源记录复核，预算仅裁剪旧历史/旧observations。
- [x] 覆盖Planner与单Agent入口、M2a步骤、父动作仅扣一次、当前问题/证据/工具结果保护，以及来源删除后缓存原文不再交付。

```python
actions = [dict(kind='memory_search', arguments={'query':'之前怎么说的'}),
           dict(kind='memory_read_source', arguments={'memory_id':episode_id}),
           dict(kind='finish', proposed_outcome='answered', answer='你当时问了问题0。')]
```

### Task 3：安全活动展示与完整回归

文件：frontend/src/services/memory.ts、components/MemoryActivity.vue、frontend/tests/memory.test.ts、component-render.test.ts、.env.example、docs/HANDOFF.md、docs/implementation-three-level-memory.md。

- [x] 先增加read_source解码/组件显示及拒绝正文的失败测试，再实现活动文案与类型。
- [x] 更新.env.example和交接；运行后端全量、前端测试、前端构建、git diff --check，记录跳过/警告及未验收的真实模型质量。

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --tb=short -rs --basetemp=C:/codex-memory-tests/source-final
# frontend目录
npm test
npm run build
```
