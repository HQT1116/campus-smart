# Specialist Agents and Auto Chat Implementation Plan

> 历史计划提示（2026-12-17）：任务和授权文字属于当时阶段，不覆盖后续用户指令；状态见 [交接](../../HANDOFF.md)。M1/M2a已实现，本机库0006、当前配置已开启M2a且用户简单试用可用；三级记忆尚待详细设计。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task in the current session. 用户未要求子代理，本计划不授权委派。保留所有已有未提交改动，不自动提交、推送、修改 .env 或重启已有后端。

**Goal:** 四个专业 Agent 通过统一协议接入聊天 auto，单意图自动执行，多意图提示拆分，保持独立确认与旧模式兼容。

**Architecture:** 服务端静态 Agent 注册表和 SingleAgentDispatcher；ChatService 拥有运行/SSE/持久化生命周期，Agent 负责对应能力。先接受一次幂等运行，再调用现有 IntentRoutingService 分类；目标确定后执行一次，路由和执行摘要使用已有 JSON metadata。

**Tech Stack:** 复用 Python/FastAPI、Pydantic、SQLAlchemy/Alembic、OpenAI 兼容适配器、Vue 3/TypeScript/Pinia、pytest/httpx 与现有前端 node:test；无新增依赖。

**Spec:** [专业 Agent 与单意图自动聊天设计](../../design/specialist-agents-and-auto-chat.md)。状态：**应用已实现并验证**。用户确认设计后要求实现，见 [实施记录](../../implementation-specialist-agents-auto.md)。多意图只提示拆分；本轮未重新执行浏览器和真实部署验收。

## Global Constraints

- 四类目录继续为 general/knowledge/venue/billing，对应固定 *_agent。
- answer_mode 扩展为 chat|knowledge|tools|auto，省略时仍为 chat。前端初始选择也保留 chat。
- 多意图提示拆分问题，本轮不执行任何 Agent；澄清/多意图不调用回答模型和业务工具。
- 复用 payload_hash_version=2，不新增表或列，不增加迁移，Alembic head 继续为 0004_business。
- 显式 knowledge 保留 metadata v1，auto 使用 metadata v2；独立路由接口保持 execution_status=not_dispatched。
- venue 只允许四项场馆工具，billing 只允许两项账单工具；显式 tools 保留六工具策略，执行层强制白名单。
- 分类 5 秒/一次请求；工具 Agent 默认 3 次决策、4 次工具调用、30 秒；单工具 5 秒；RAG 12 秒；聊天总超时 120 秒，租约 150 秒。配置覆盖继续受既有上限约束。
- 身份来自服务端，私人资源检查归属，写结果仍先预览、再独立 HTTP 确认并使用幂等键。
- 不运行正式质量测评，不引入多 Agent 任务规划、框架、MCP 或动态 Skill。

## 文件与接口地图

| 文件 | 职责 / 改动 |
| --- | --- |
| 新建 backend/app/schemas/agent.py | AgentContext、AgentResult、AgentEvent 联合、RoutingSummary、ExecutionSummary、AutoMessageMetadata、ToolPolicy |
| 新建 backend/app/services/agents/base.py | SpecialistAgent 协议、AgentRegistry；事件序列校验位于 dispatch.py；复用 schemas/intent.py 的 ID |
| 新建 backend/app/services/agents/general.py | GeneralAgent：记忆组装、普通流和类型化终态 |
| 新建 backend/app/services/agents/knowledge.py | KnowledgeAgent：提取现有 RAG 流程、证据/来源、引用检查与无证据答复 |
| 新建 backend/app/services/agents/business.py | BusinessAgent：绑定 Agent ID/ToolPolicy，复用工具循环，返回结构化预览引用 |
| 新建 backend/app/services/dispatch.py | SingleAgentDispatcher：单目标校验、静态注册表选择、活动运行校验、事件验证 |
| 修改 backend/app/services/agent.py、tools.py | 不可变策略、两层工具白名单；保留工具保护和原业务生命周期 |
| 修改 backend/app/repositories/chat.py | auto 初始 metadata、执行前检查、完整 metadata 保存及异常/过期终态 |
| 修改 backend/app/services/chat.py，复用未修改的 memory.py | auto 流程、统一消费 Agent 事件、模式输入预算、done/error 分模式组装 |
| 修改 backend/app/api/chat.py、main.py | 请求允许 auto、依赖装配、测试可注入注册表 |
| 修改 frontend/src/services/api.ts、stores/chat.ts | 新 metadata 联合、新 SSE 校验/合并与恢复 |
| 修改 frontend/src/views/WorkbenchView.vue | 新增可选自动模式与识别/执行状态、扩展业务卡片刷新条件 |
| 新建 frontend/src/components/AgentStatus.vue | 只显示面向用户的能力名称和安全执行状态 |
| 修改 .env.example、docker-compose.yml、README.md | 描述已有开关组合和启用步骤，不新增 auto 配置或改用户 .env |

agents/ 新包包含空 __init__.py。若现有组件职责适合，可将 AgentStatus 的纯展示放入已有消息组件；不为此重排整个前端目录。实施前用 rg 核对定位，行号以当前源码为准。

## Task 1: 严格契约与可验证的单目标选择

**Files:** 新建 schemas/agent.py、services/agents/__init__.py、services/agents/base.py、services/dispatch.py、tests/test_specialist_contracts.py。

**Interfaces:** SpecialistAgent.agent_id 与 stream(context: AgentContext) -> AsyncIterator[AgentEvent]；AgentRegistry.get(agent_id: AgentId) -> SpecialistAgent；SingleAgentDispatcher.stream(context: AgentContext, route: IntentRoute) -> AsyncIterator[AgentEvent]。AgentRegistry 构造时拒绝重复 ID/ID 与实例不匹配；不提供运行时注册 API。

- [x] 写 Schema 与选择器失败测试，覆盖空/重复目标、目标映射、任意 Agent ID、非法 metadata 状态、重复终态、无终态和终态后事件。测试使用 fake Agent，调用次数以计数器验证。

```python
async def test_multiple_targets_never_start_an_agent(dispatcher, context, multi_route, spies):
    with pytest.raises(AppError) as error:
        _ = [event async for event in dispatcher.stream(context, multi_route)]
    assert error.value.code == 'AGENT_DISPATCH_INVALID'
    assert sum(agent.calls for agent in spies.values()) == 0
```

其中 dispatcher/context/multi_route/spies 在同一测试文件定义：context 使用测试用户和临时会话/运行 ID；multi_route 用真实 IntentRoute 及四项分数；spies 为四个记录调用次数的 fake Agent。不能用 mock 掩盖 IntentRoute 本身的一致性校验。

- [x] 在 backend 运行 `D:/condaenv/campus-smart/python.exe -s -m pytest tests/test_specialist_contracts.py -q`，确认因新接口缺失失败。
- [x] 实现设计第 4/6 节的冻结上下文、严格事件联合和结果；RoutingSummary 从 IntentRoute 明确选字段转换，不随意 model_dump 全量存库。注册表缺失目标为 AGENT_TARGET_NOT_AVAILABLE；执行器只允许 single_agent。
- [x] 事件序列检查器要求最多一个 retrieval_result、恰好一个最终 completed；业务工具事件继续用既有 Schema，未知 payload/结果 Agent 不符为 AGENT_RESPONSE_INVALID。
- [x] 运行相同测试转绿，核对没有模型/工具/数据库副作用；新类型不改变现有 HTTP 请求。

## Task 2: 业务 Agent 策略与执行层隔离

**Files:** 修改 services/agent.py、services/tools.py；新建 services/agents/business.py、tests/test_specialist_tools.py；扩展 tests/test_agent.py、tests/test_tools.py、tests/test_business_tools.py。

**Interfaces:** ToolPolicy（冻结，allowed_tools 为 frozenset，system_prompt 为服务端固定字符串）；ToolExecutor.definitions(policy: ToolPolicy)；ToolExecutor.execute(context, request, emit, *, policy: ToolPolicy)。AgentService 构造时绑定 policy，原 stream(user, ids, messages, emit) 仍可用于显式 tools；通过 BusinessAgent 的有界队列桥接原 stream，并收集成功 preview_* 结构化结果，不新增 stream_events 方法、不二次执行。

- [x] 写“已注册但超出本 Agent 权限”的失败测试，参数化 venue→list_bills/preview_bill、billing→list_venues/check_availability/list_reservations/preview_reservation；使用临时 SQL 审计与业务 spy。

```python
with pytest.raises(AppError) as error:
    await executor.execute(tool_context, forbidden_request, emit, policy=venue_policy)
assert error.value.code == 'TOOL_NOT_ALLOWED'
assert business_spy.calls == []
assert workflow_spy.calls == []
assert (await audit_rows())[0]['status'] == 'blocked'
```

该测试的 executor、tool_context、emit、venue_policy、forbidden_request 和两个 spy 在本文件 fixture 创建；audit_rows 读取实际 ToolRepository 结果。未知工具继续验证 unregistered，无审计授权/写入时业务零执行。

- [x] 运行 `D:/condaenv/campus-smart/python.exe -s -m pytest tests/test_specialist_tools.py -q` 观察失败。
- [x] 实现 definitions 过滤和 execute 中实际策略拦截；不能修改全局 REGISTRY，不能给共享执行器设置可变 current_agent。为旧 tools 显式绑定六工具策略，给两个业务 Agent 分别绑定固定子集与对应提示。
- [x] 让单次工具循环向内部结果收集器提供成功 preview_* 的类型化结果；只输出安全 preview_ids 和结构化 answer_status，私人 fields 不进入 SSE/metadata。保留当前审计、预算、DSML 流保护、取消和零重试。
- [x] 对 partial slots、有效预览、修改取消旧预览、文字确认、工具失败后预览保留写用例；所有查询/确认仍走原业务服务。无预览结构结果的自然语言追问按 answered，不用正文推断状态。
- [x] 运行新旧 agent/tools/business_tools 测试转绿，确认显式 tools 全部六工具仍可用。

## Task 3: 普通聊天与 RAG 专业封装

**Files:** 新建 services/agents/general.py、services/agents/knowledge.py、tests/test_specialist_answers.py；修改 services/chat.py、services/memory.py；回归 tests/test_rag_chat.py、tests/test_memory.py、tests/test_llm.py。

**Interfaces:** GeneralAgent(memory, model, settings).stream(context)；KnowledgeAgent(memory, rag, model, settings).stream(context)。二者满足 Task 1 协议。ChatService 使用相同事件消费者处理正文/检查点；显式 chat/knowledge 可复用专业封装，但不发 auto 的 routing_result/agent_start，不换旧 metadata 协议。

- [x] 用受控模型/RAG 编写失败测试：普通成功、空回答、length/断流、无证据、需要检索澄清、有效引用、缺失/伪造引用、RAG 依赖失败；断言对应模型和工具调用次数。

```python
events = [event async for event in knowledge_agent.stream(context)]
assert [event.kind for event in events] == ['retrieval_result', 'text_delta', 'completed']
assert events[-1].result.answer_status == 'insufficient_evidence'
assert answer_model.calls == 0
```

同文件 fixture 向 rag 返回空 items/revision，memory 用真实预算逻辑和临时仓储，answer_model 为计数 fake。再覆盖 history/summary 不作为证据、新检索仍调用真实服务接口。

- [x] 运行 `D:/condaenv/campus-smart/python.exe -s -m pytest tests/test_specialist_answers.py -q` 确认失败。
- [x] 将 chat.py 内 RAG 资料组装、无证据固定答复和引用验证移至 KnowledgeAgent；GeneralAgent 复用普通记忆和模型流。保持现有错误 code、输出字节限制、stop 检查及来源顺序。
- [x] 统一消费 AgentEvent；旧 _done 必须按 metadata schema/模式处理，不能把任意 metadata 当成 RAG 或强制通用回答引用来源。auto 的 RAG 放入嵌套 knowledge，显式 knowledge 仍存旧 v1。
- [x] 运行新测试和上述旧回归，确认显式 knowledge 的 needs_clarification 仍映射为旧 insufficient_evidence，前端旧事件序列不变。

## Task 4: auto 幂等接受、持久化与生命周期

**Files:** 修改 repositories/chat.py、services/chat.py、services/memory.py、api/chat.py、main.py；新建 tests/test_auto_chat.py；扩展 tests/test_chat.py、tests/test_intent_api.py。

**Interfaces:** ChatRequest.answer_mode 加 auto；ChatService.accept(user, cid, key, text, answer_mode='chat') 签名保留。ChatRepository 增加 assert_live(user, cid, rid) -> None，复用 _live 的归属/租约检查；save_metadata/finish 参数保留，但 auto 对象必须完整校验。ChatService 注入 intent 与 SingleAgentDispatcher；应用工厂增加可选 agent_registry 测试注入参数，默认装配四个专业封装。

- [x] 写 HTTP/SSE 与 SQL 集成失败测试：四类单意图、澄清、多意图拆分、关闭路由、目标未配置、身份/会话越权、同 key 重复、同 key 模式变化、忙碌会话。使用真实仓储和类型化 fake 分类器/Agent。

```python
first = await post_auto(client, cid, key, '查我的待缴账单')
duplicate = await post_auto(client, cid, key, '查我的待缴账单')
assert first.status_code == 200
assert duplicate.status_code == 409
assert classifier.calls == 1
assert billing_agent.calls == 1
assert duplicate.json()['error']['details']['run_id'] == parse_events(first)[0]['run_id']
```

post_auto 在同文件使用真实请求体（conversation_id/client_request_id/message/answer_mode=auto），parse_events 沿用 test_tools_chat.py 的 SSE JSON 解析方式；fixture 定义实际 app、临时 SQL、两个计数依赖和测试用户。

- [x] 运行 `D:/condaenv/campus-smart/python.exe -s -m pytest tests/test_auto_chat.py -q` 确认 auto 校验/实现缺失。
- [x] 先校验静态开关/模型和基础输入，再由 repo.accept 检查归属/幂等/并发并创建 auto metadata v2；指纹仍 v2，旧 v1/chat 测试不得删除。start 后分类一次；classification 错误存 failed，不伪成功。
- [x] 保存 RoutingSummary 后发送 routing_result；单目标校验对应依赖和预算、assert_live，保存 running，发 agent_start 并执行。目标服务关闭只影响该目标，general 不依赖 RAG/Agent 开关。
- [x] 澄清使用现有固定追问；多意图使用设计第 5 节原文。两者执行状态 skipped，答案分别 needs_clarification/needs_split，正文和 metadata 同事务 completed，零 Agent/工具/回答模型。
- [x] 消费事件、保存检查点和完整 metadata；done 只在 finish 成功后发送。新增错误保持结构化、安全映射；旧显式模式不要求新事件。
- [x] 写并通过中断/超时/租约过期/保存失败用例，覆盖运行在路由前、路由后、工具后停止；失败清理及 _expire 更新 auto execution；提交已成功但连接失败仍按 SQL completed 恢复 done。
- [x] 比较实际数据库：auto 允许新增两条消息/一次 run 及成功草稿/预览；未确认 Reservation/Bill 不新增；history/snapshot 恢复完整路由、来源与工具状态，不重放模型。独立 intent/route 的全表计数测试仍通过。
- [x] 运行 tests/test_auto_chat.py tests/test_chat.py tests/test_intent_api.py tests/test_rag_chat.py tests/test_tools_chat.py tests/test_business_chat.py 转绿。

## Task 5: 前端自动模式与恢复

**Files:** 修改 frontend/src/services/api.ts、stores/chat.ts、views/WorkbenchView.vue；新建 components/AgentStatus.vue、frontend/tests/auto.test.ts；回归 tests/chat.test.ts、rag.test.ts、tools.test.ts、business.test.ts。

**Interfaces:** AnswerMode 增加 auto；ChatMetadata = KnowledgeMetadata | AutoMessageMetadata；StreamEvent 增加 routing_result/agent_start 及 auto done/error 的安全状态。使用 schema_version/answer_mode 判别来源保存位置，routing/execution 结构与设计第 6/7 节完全一致。

- [x] 按现有 node:test + fetch 替身写失败测试，覆盖发送 answer_mode=auto、捕获发送时模式、新事件有效/非法顺序、routing 与 knowledge 合并、needs_split 零开始事件、错误与快照恢复、停止/切换会话的迟到事件隔离。

```typescript
assert.equal(JSON.parse(sentBody).answer_mode, 'auto')
assert.equal(chat.messages[1].metadata?.answer_mode, 'auto')
const metadata = chat.messages[1].metadata
if (metadata?.answer_mode !== 'auto') assert.fail('expected auto metadata')
assert.equal(metadata.routing?.target_agents[0], 'knowledge_agent')
assert.equal(metadata.knowledge?.sources[0].source_id, 'S1')
```

sentBody 由同文件 fetch 替身捕获，序列构造 accepted/routing_result/agent_start/retrieval_result/message_delta/done；chat 使用实际 Pinia store，检索示例来源字段复用现有 rag 测试。

- [x] 在 frontend 运行 `npm test`，确认新行为失败。
- [x] 实现严格事件校验和状态合并；旧 metadata/null 无需新事件也能显示；不能对所有 metadata 执行旧 RAG done 校验。前端错误保留安全提示，GET 恢复，禁止自动重发 POST。
- [x] 增加可选“自动”模式和 AgentStatus 显示，默认仍 chat；多意图显示多个能力与未执行状态，不展示置信分或内部协议。
- [x] 扩展 BusinessPanel 会话预览 GET 刷新条件，覆盖 auto 业务完成/恢复/失败后已有预览，切换会话拒绝旧卡片；仍须核对完整预览后点击确认。
- [x] 运行 `npm test` 和 `npm run build` 转绿，核查模板绑定及 API/Store 关键交互，模式、路由和错误、来源/确认组件回归通过；真实浏览器验收单列。

## Task 6: 集成验收与交接

**Files:** 新建 backend/tests/test_auto_integration.py、docs/implementation-specialist-agents-auto.md；更新本设计、PRD、ROADMAP、HANDOFF、文档索引、聊天/API/前端/Agent 设计与 README；配置样例/可选 Compose 增加开关组合说明。

- [x] 用真实模型 SDK + HTTP 替身 + SQL 验证端到端分类一次、工具策略、预览、来源与 SSE 顺序。编写两轮预约补槽、明确换题、模糊指代、文字不确认与本人权限用例；验收数据仅在独立临时库。
- [x] 后端全量（工作目录 backend），每次生成新的临时目录，不删除/重用用户产物；长任务定期汇报。

```powershell
$specialistTestTemp = '../.data/pytest-specialist-auto-' + [guid]::NewGuid().ToString('N')
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest -q --tb=short --basetemp=$specialistTestTemp
```
- [x] 前端（frontend）：`npm test`、`npm run build`；出现新失败先修复再声明完成。检查旧 chat/knowledge/tools、确认幂等及独立路由全量回归。
- [x] 沿用已有授权范围，在独立 Alembic SQLite 中作少量真实功能抽样：四个单意图、一个多意图拆分、一个澄清、两轮补槽与文字确认不写入。分类/模型不可用时明确记录阻塞，不能把替身成绩当作在线成绩。不得仅为文档阶段提前发在线请求。
- [x] 审阅新旧 metadata、配置默认值、日志脱敏、取消传播、阶段剩余超时、执行器工具策略及独立确认边界，修复缺口后只重跑受影响和必要回归。
- [x] 使用 `git -c core.whitespace=cr-at-eol diff --check`，检查 Markdown 链接/围栏；记录实际命令、通过/跳过/警告、未验收项目与影响范围。保持未提交，不自动推送或创建 PR。
- [x] 更新阶段状态与下一步，多 Agent 任务规划/执行仍单列。用户已有 .env/后端进程未修改时，交接明确新增功能需更新源码并由用户启用 INTENT_ENABLED、按目标启用 RAG/Agent、重启后生效。

## 计划自检与执行边界

设计覆盖对应：契约/注册表→Task 1；策略/写边界→Task 2；普通/RAG→Task 3；运行/幂等/错误/元数据→Task 4；前端→Task 5；多轮集成/验收/文档→Task 6。上述复选框按实际交付标记；新阶段验证独立记录，不沿用前阶段测试数字。未重新执行的浏览器与部署验证明确单列。

本轮已按顺序实现，不创建子代理、不自动提交；实现过程中如果跨出单目标范围，应先更新设计，不能将多目标列表直接循环执行。

- [ ] 新增 auto 的真实浏览器全链路、专用 MySQL/Redis 与全新交付镜像复验（本轮未执行，保留历史验收边界）。
