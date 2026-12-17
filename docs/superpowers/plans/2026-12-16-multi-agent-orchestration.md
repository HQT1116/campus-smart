# Multi-Agent Orchestration Implementation Plan

> 历史计划提示（2026-12-17）：任务和授权文字属于当时阶段，不覆盖后续用户指令；状态见 [交接](../../HANDOFF.md)。M1/M2a已实现，本机库0006、当前配置已开启M2a且用户简单试用可用；三级记忆尚待详细设计。

2026-12-17 后续入口：本计划保留M1已完成记录；新增 [Planner闭环与子Agent ReAct计划](2026-12-17-planner-react-orchestration.md) 对应 [新设计](../../design/planner-react-orchestration.md)，M2a代码已实现并默认关闭，见 [实施记录](../../implementation-planner-react.md)。本M1计划仅保留当时的一次规划协议与验证记录。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task in the current session. 本计划不授权子代理；在同一会话逐步实施。保留所有已有未提交改动，不自动提交/推送，不覆盖 .env，不重启用户现有后端。

**Goal:** auto 识别多意图后，由一次 Planner 分配独立专业任务，服务端有界并行执行，保留成功结果并明确失败事项，支持 SSE、历史和崩溃后结果恢复。

**Architecture:** 应用内 PlannerService + MultiAgentOrchestrator + 共用 AgentExecutor + 确定性 ResultRenderer。复用四个专业 Agent、父 ChatRun、幂等指纹 v2 和现有确认 API；新多任务 metadata v3，工具审计增加可空 task_id。

**Tech Stack:** 复用 Python/FastAPI、Pydantic、SQLAlchemy/Alembic、现有模型适配器、Vue 3/TypeScript/Pinia、pytest/httpx 和前端 node:test。不增加编排框架或任务队列。

**Spec:** [完整技术设计](../../design/multi-agent-orchestration.md)。状态：**M1 代码与自动化已完成；代码默认关闭；M1当时未迁移/启用，当前本机0006并启用M2a**。用户确认 Planner 分工及部分失败保留结果。下列清单已按实际实现和证据更新；详细命令/失败修正/限制见 [实施记录](../../implementation-multi-agent.md)。M2、真实模型及浏览器验收后置。

## 全局约束与实施顺序

- 只实现 M1 独立任务；有条件、数据依赖、同域多预览的请求整体提示拆分，零子任务。M2 不在本计划开发范围。
- MULTI_AGENT_ENABLED 默认 false。关闭时多意图维持现有拆分提示；开启后仅多目标分支进入 Planner，单目标/显式模式不变。
- 任务数 2–4、并发默认 2；一个 Agent 最多一个任务，计划目标集恰好等于路由目标集。任务 ID 由服务端生成。
- Planner 只有一次请求、无工具/重试/重规划。失败为结构化父错误，不回退通用回答。
- 子失败不取消兄弟；父级存储/身份/租约失败、用户停止与连接断开取消未结束任务。成功结果始终保留已提交快照。
- 一个父 run、一条 assistant 消息、一个 metadata 写入协调者；子任务不能自行接受运行、修改摘要或回写父 JSON。
- 仅查询与预览，预约/账单结果仍由独立 HTTP 明确确认并幂等提交；模型无 confirm 工具。
- 代码 Alembic head 已为 0005_tool_task_id；开发库保留此前 0004_business，本轮未连接/迁移。不要修改现有历史迁移。
- 后端每项行为先写失败测试，记录红灯原因，再最小实现和绿灯。前端验证关键交互与错误显示。实际库 API 实现前按当前工具要求查相应文档。

## 文件与接口地图

以下是原计划与实现的文件地图，“新增”文件已存在。组件分组复用原 KnowledgeSources/ToolCalls/BusinessPanel，无需分别修改三个组件；新增 frontend/src/services/multi.ts 与组件渲染测试。

| 文件 | 变更与接口 |
| --- | --- |
| 新增 backend/app/schemas/orchestration.py | PlannerRequest/PlannerDecision、TaskSpec、TaskSnapshot、MultiAgentMessageMetadata、PreparedMemory、TaskExecutionContext；v3 与旧类型联合解码 |
| 新增 backend/app/adapters/planner.py | PlannerModel 协议；JSON 有界解析与供应商适配，不执行工具 |
| 新增 backend/app/services/planner.py | PlannerService.plan(context, route, prepared)；严格校验并生成任务编号 |
| 新增 backend/app/services/orchestration.py | MultiAgentOrchestrator.stream(context, route)；共享 ToolBudget、worker 生命周期与单协调者状态写入 |
| 新增 backend/app/services/aggregation.py | ResultRenderer.render(tasks)；固定顺序正文、状态和安全错误提示 |
| backend/app/services/dispatch.py、services/agents/base.py | 可选任务输入；提取 AgentExecutor.stream(context, agent_id, *, task_context=None)，SingleAgentDispatcher 委托执行 |
| backend/app/services/agents/general.py、knowledge.py、business.py | 可选任务输入、同一记忆快照、任务范围提示；沿用原事件协议 |
| backend/app/services/memory.py | prepare；build/build_knowledge/retrieval_history 的 prepared/task 分支与单次摘要 |
| backend/app/services/agent.py、services/tools.py、schemas/tools.py | task_id 从服务端上下文传到工具循环/审计；注入整轮 ToolBudget，执行前消耗 |
| backend/app/models/tools.py、repositories/tools.py | 可空 task_id 列、任务检查、历史关联、恢复和按任务查询成功预览摘要 |
| 新增 backend/migrations/versions/0005_tool_task_id.py | 加 nullable VARCHAR(8) 和 (run_id,task_id,created_at,id) 索引；可升降级 |
| backend/app/repositories/chat.py | v1/v2/v3 分派；任务快照串行保存；终态/租约恢复保留完成任务；预览任务归属校验 |
| backend/app/services/chat.py、api/chat.py | auto 多分支、父 SSE、done/error/v3 快照与稳定请求结构 |
| backend/app/core/config.py、main.py、adapters/llm.py | 推荐配置校验、Planner/Orchestrator 可替换注入与模型传输复用 |
| .env.example、docker-compose.yml | 公开开关/预算，默认 false；不修改真实 .env |
| frontend/src/services/api.ts、stores/chat.ts | v3 严格解码、新 SSE、任务状态机、恢复与旧版本兼容 |
| 新增 frontend/src/components/MultiAgentStatus.vue | 规划与各任务状态、成功内容详情、安全失败和待确认提示 |
| frontend/src/components/KnowledgeSources.vue、ToolCalls.vue、BusinessPanel.vue | 按任务区分来源/工具；授权恢复所有真实预览，分别确认 |
| frontend/src/views/WorkbenchView.vue | 展示多任务组件，默认模式保持 chat |
| 新增 backend/tests/test_multi_contracts.py、test_planner.py | 类型、JSON、目标覆盖、输入信任边界和依赖拒绝 |
| 新增 backend/tests/test_multi_memory.py、test_multi_tools.py、test_multi_dispatch.py | 单次快照、全局预算/审计/权限、共用执行器 |
| 新增 backend/tests/test_multi_orchestration.py、test_multi_chat.py、test_multi_integration.py | 并行、部分失败、取消、持久化、SSE、幂等和恢复 |
| backend/tests/test_migrations.py、现有 test_auto_*.py/test_specialist_*.py | 新迁移、旧自动/显式路径与工具边界回归 |
| 新增 frontend/tests/multi.test.ts；现有 auto/rag/tools/business/chat.test.ts | v3/事件/关键状态、错误/断线/会话隔离、独立确认兼容 |

协议以设计第 3–10 节为准。Coordinator 内部 snapshot 更新由同一个协程执行，stream 输出已验证父事件；持久化服务回调/依赖应显式注入，不让 Agent 任意访问父 metadata。

依赖方向固定为 schemas/orchestration.py 导入现有 schemas/agent.py 复用类型，后者不反向导入前者，避免 v3 联合解码引入循环依赖。ToolQuota 的 reserve() 异步协议放 schemas/tools.py，工具服务只依赖该协议，不导入 orchestration 调度服务；ToolBudget 为其实际实现。

## 跨任务接口约定

以下为已实现的 Python 接口概览，类型定义由 Task 1/4 完成；省略号仅表示声明。ChatEvent 定义为严格带 type 的新父事件联合，复用当前信封，不能在业务层返回未经校验的任意 dict。

~~~python
from typing import AsyncIterator, Protocol

class PlannerModel(Protocol):
    async def plan_tasks(self, request: "PlannerRequest") -> "PlannerModelResponse": ...

class ToolQuota(Protocol):
    async def reserve(self) -> None: ...

class PlannerService:
    async def plan(self, context: "AgentContext", route: "IntentRoute",
                   prepared: "PreparedMemory") -> "ValidatedPlan": ...

class AgentExecutor:
    def stream(self, context: "AgentContext", agent_id: "AgentId", *,
               task_context: "TaskExecutionContext | None" = None
               ) -> AsyncIterator["AgentEvent"]: ...

class MultiAgentOrchestrator:
    def stream(self, context: "AgentContext", route: "IntentRoute"
               ) -> AsyncIterator["ChatEvent"]: ...

class ResultRenderer:
    def render(self, tasks: tuple["TaskSnapshot", ...]) -> "RenderedResult": ...
~~~

PlannerModelResponse 固定为 raw_json（有界 str）、usage（三整数或 null），校验用的原文不落通用日志。ValidatedPlan 为 decision/reason_code/tasks（tuple[TaskSpec,...]），非执行 tasks 为空。TaskExecutionContext 为 task、prepared、tool_quota 三字段，服务端 AgentContext 仍单独传递。RenderedResult 为 content、aggregate_status、answer_status、preview_ids 四字段；renderer 不访问模型/数据库，引用仍在 TaskSnapshot.knowledge。ChatEvent 只定义 payload，外层 event_seq/request_id 继续由 ChatService.events 添加。

TaskExecutionContext/PreparedMemory 为冻结的内部数据结构，不尝试序列化 ToolQuota；外部 Planner/任务快照/metadata/事件采用严格 Pydantic 类型。Task 1 定义边界类型，Task 4 实现构造和上下文渲染。

## Task 1：严格规划与多任务状态协议

**Files:** 新增 schemas/orchestration.py、tests/test_multi_contracts.py；现有 schemas/agent.py 作为被复用的单意图类型，不反向导入 v3。

- [x] 严格冻结协议、有限枚举与跨字段验证已实现；新增 test_multi_contracts.py，覆盖目标重复/错配、依赖非空、额外字段、严格版本、片段长度和未验证结果拒绝。
- [x] v1/v2/v3 联合解码、TaskSnapshot/metadata 大小与终态一致性已实现；ChatEvent 的父事件 payload 在 schemas/orchestration.py 校验。
- [x] 新增定向从缺少协议入口的红灯推进至绿灯，最终随全量 482 项通过；旧专业协议回归通过。

最小契约用例（目标接口示例，可直接放入新测试文件；后续补跨字段参数化）：

~~~python
import pytest
from pydantic import ValidationError
from app.schemas.orchestration import PlannerDecision

def test_execute_cannot_repeat_an_agent():
    task = dict(intent="billing", agent_id="billing_agent",
                request_excerpt="查账单", objective="查询本人账单", depends_on=[])
    with pytest.raises(ValidationError):
        PlannerDecision.model_validate(dict(schema_version=1, decision="execute",
            reason_code="independent_tasks", tasks=[task, task.copy()]))

def test_split_has_no_executable_tasks():
    value = PlannerDecision.model_validate(dict(schema_version=1,
        decision="needs_split", reason_code="dependency_required", tasks=[]))
    assert value.tasks == []
~~~


## Task 2：Planner 适配器、服务与保守拒绝

**Files:** 新增 adapters/planner.py、services/planner.py、tests/test_planner.py；修改 adapters/llm.py 复用有界传输；此任务先用替身注入，不接聊天。

**Interfaces:** 消费 PlannerRequest / PlannerDecision，产出 PlannerModelResponse / ValidatedPlan；parse_planner_json(raw_json: str) → PlannerDecision 放适配器，覆盖集合/原文片段检查放服务层。

- [x] PlannerModel/PlannerService、16 KiB JSON 有界解析、重复键/非有限数/代码围栏拒绝、精确目标覆盖和原文片段校验已实现。
- [x] 零或一次 Planner 调用；条件/常见依赖/同域多笔预览保守预检，其他语义交给模型。结构化故障与 MODEL_TIMEOUT 映射已有定向测试。
- [x] 定向与全量回归通过；真实供应商的语义分工/隐含依赖识别尚未抽样，不将受控模型输出算作语义验收。

测试替身以调用次数为可断言状态：RecordingPlanner 返回预置 JSON/受控异常，保存 calls 计数；不保存真实提示词到测试报告。对“如果没欠费才预约”等语义用例，既测服务收到 needs_split 的零执行，也在最终在线抽样单独核查模型能否正确拒绝，不能把前者当成后者。

JSON 重复键失败用例（parse_planner_json 将解析异常统一转换为 AppError）：

~~~python
import pytest
from app.core.errors import AppError
from app.adapters.planner import parse_planner_json

def test_planner_duplicate_keys_are_rejected():
    raw = '{"schema_version":1,"decision":"execute","decision":"needs_split",' + \
          '"reason_code":"dependency_required","tasks":[]}'
    with pytest.raises(AppError) as failure:
        parse_planner_json(raw)
    assert failure.value.code == "PLANNER_INVALID_PLAN"
~~~


## Task 3：工具任务归属与 Alembic 迁移

**Files:** 新增 migrations/versions/0005_tool_task_id.py、tests/test_multi_tools.py；修改 models/tools.py、schemas/tools.py、repositories/tools.py、services/agent.py、services/tools.py、repositories/chat.py、tests/test_migrations.py。

**Interfaces:** ToolContext/ToolActivity 新增 task_id: str | None = None；validate_agent_previews(..., *, task_id=None)；新增成功审计预览读取方法 list_task_preview_ids(user,cid,rid,task_id) → list[str]，只返回与任务相关的安全 ID，外层继续实际预览验证。

- [x] 仅新增 0005_tool_task_id、可空审计列与复合索引；ToolContext/ToolActivity/Repository/工具服务全链路传递服务端 task_id。
- [x] 测试校验任务必须属于活动计划、审计故障发生于实际工具之前；集成校验兄弟预览冒领、跨用户确认拒绝及回答失败后真实预览恢复。
- [x] 迁移测试通过 MySQL 离线 DDL、SQLite base→head→0004→head→base 与列/索引检查；原工具/业务回归通过。

迁移测试继续使用 tests/test_migrations.py 中 migrate(url, *arguments) 辅助方法，url 指向 tmp_path SQLite；MySQL --sql 只编译不连接。不得把升降级命令指向本机开发库，也不因迁移测试而修改用户 .env。


## Task 4：一次记忆快照与专业 Agent 可复用输入

**Files:** 修改 services/memory.py、schemas/agent.py、services/agents/base.py/general.py/knowledge.py/business.py；新增 tests/test_multi_memory.py，扩展 test_memory.py/test_specialist_answers.py。

- [x] prepare 单次快照、不可变 tuple 历史和独立提示列表已实现；test_multi_memory 验证一次读取、并行渲染互不污染和 retrieval_history 复用。
- [x] 各专业 Agent 接收可选任务范围，业务底层重建 system 时重注入范围；集成断言实际提示保留范围，RAG 用分配片段检索并单独保存来源。
- [x] 摘要规则保留失败/未执行/待确认限定；旧 memory/专业/RAG 回归通过。未新增强制触发摘要后的多 Agent 并行专用断言，见末尾补充覆盖。

**Interfaces:** memory.prepare(user,cid,run_id) → PreparedMemory；原 build/build_knowledge/retrieval_history 添加 keyword-only prepared=None，任务背景通过 task=None 注入渲染。各 specialist.stream(context, *, task_context=None) 继续返回 AgentEvent 流。测试使用记录 summary 调用次数的现有模型替身，触发阈值后并行两次 render，断言 summary_calls == 1 且两个结果分别保留自己的工具/资料系统规则。


## Task 5：提取共用 AgentExecutor

**Files:** 修改 services/dispatch.py；新增 tests/test_multi_dispatch.py；扩展 test_specialist_contracts.py/test_auto_chat.py。

**Interfaces:** 消费四目标注册表、AgentContext 和可选 TaskExecutionContext；产出经过序列校验的 AgentEvent。SingleAgentDispatcher.stream(context,route) 保留旧签名，内部调用 executor.stream(context,route.target_agents[0])。

- [x] 共用 AgentExecutor 已从 dispatcher 提取，SingleAgentDispatcher 继续拒绝非单目标并委托共用校验。
- [x] test_multi_dispatch 验证直接 target+task_context 执行及 16 KiB 结果拒绝；原专业协议测试继续覆盖错误结果/顺序/引用/工具等既有校验。
- [x] 显式/单目标无 task_context 路径保持兼容，所有原单意图与专业测试随全量通过。


## Task 6：共享预算、并行调度与确定性汇总

**Files:** 新增 services/orchestration.py、services/aggregation.py、tests/test_multi_orchestration.py；修改 services/agent.py/services/tools.py 注入共享预算。

- [x] 有界 worker 队列、默认并发二、互斥 ToolBudget、不退款、单协调者持久化和按计划顺序 renderer 已实现。
- [x] 同步屏障证明实际并行与并发槽；测试覆盖局部/全部失败、任务与队列超时、父取消、审计/存储致命失败以及已提交快照隔离。
- [x] 子文本全流验证、TaskSnapshot/metadata 字节上限、超限小型失败快照及未知 usage=null 已实现；任务结束先结算工具状态，新增定向与全量通过。

屏障替身放在新测试文件内，不依赖未定义 fixture：为每个 agent 的 stream 创建 asyncio.Event started 与 release；stream 先 started.set() 再等待 release。测试启动 orchestrator 消费协程后，等待两个 started 都 set，再 release，最后断言结果。这会让串行实现可靠超时失败；wait_for 的短超时只用于防挂，不以运行毫秒数证明并行。并发上限测试增加第三任务，断言释放首个 worker 前第三个 started 尚未 set。

共享预算最小测试（目标接口为 reserve()，成功消耗无返回值，超限抛 AppError）：

~~~python
import asyncio
from app.core.errors import AppError
from app.services.orchestration import ToolBudget

async def test_shared_budget_cannot_be_overspent():
    budget = ToolBudget(limit=1)
    outcomes = await asyncio.gather(budget.reserve(), budget.reserve(),
                                    return_exceptions=True)
    assert sum(value is None for value in outcomes) == 1
    errors = [value for value in outcomes if isinstance(value, AppError)]
    assert len(errors) == 1
    assert errors[0].code == "MULTI_AGENT_TOOL_LIMIT"
~~~

协调者接口应输出与第 10 节一致的父事件，只有协调者写 task snapshot。测试用 InMemoryStateSink 记录有序深拷贝，并可在指定调用号抛受控存储错误；涉及锁、COMMIT、归属的断言留给 Task 7/9 的真实 Repository 测试，不能用内存替身假装数据库事务已验收。


## Task 7：聊天 auto、v3 持久化与恢复

**Files:** 修改 services/chat.py、repositories/chat.py、api/chat.py、core/config.py、main.py；新增 tests/test_multi_chat.py，扩展 test_auto_chat.py/test_chat.py。

**Interfaces:** ChatService 调用 orchestrator.stream(context,route)，消费第 10 节 ChatEvent。Repository.save_metadata(user,cid,rid,metadata) 沿用原签名、内部新增 v3 验证；finish 原签名保留。task snapshot 经单协调者写入完整 metadata，不新增 worker 专用写父 JSON API。

- [x] auto 多目标分支、可替换装配和开关默认 false 已实现；v2→v3 保存后才发布对应任务事件，幂等指纹仍为 v2。
- [x] test_multi_chat 验证一次父 run/分类/规划、SSE/历史/快照、重复请求不重放、部分/全失败、规划拒绝、取消和租约恢复保留已完成任务。
- [x] Repository 阻止计划身份及终态任务篡改；配置边界与预算交叉约束已有定向，原 chat/auto/business/RAG 测试全量通过。

新 API 集成 fixture 仿照 test_auto_chat.py 的 campus：tmp_path SQLite、_env_file=None、受控 classifier/planner/model/registry，ASGITransport；私有归属用两个 X-Demo-User-Id。测试表初始化可沿用现有 Base.metadata.create_all，但 Task 9 必须再经 Alembic 验证，不把 create_all 当迁移验收。


## Task 8：前端 v3、任务状态与预览恢复

**Files:** 修改 services/api.ts、stores/chat.ts、KnowledgeSources.vue、ToolCalls.vue、BusinessPanel.vue、WorkbenchView.vue；新增 MultiAgentStatus.vue、tests/multi.test.ts。

**Interfaces:** ChatMetadata 扩展 v3 联合；decodeChatMetadata(value: unknown): ChatMetadata 与 decodeStreamEvent(value: unknown): StreamEvent 明确新增版本路径（若现有解析入口名称不同，保留已有导出并在其内部调用新 helper）。MultiAgentStatus props 接收已解码 v3 orchestration 与 run 状态，组件不自行请求 Planner 或业务写入；预览确认沿用 BusinessPanel 的原 API。

- [x] 严格 v3/任务/事件解码、MultiStreamState 与 Pinia 已实现；测试覆盖部分失败继续流、子正文留任务卡、未启动错误约束、GET 恢复及不重放 POST。
- [x] MultiAgentStatus 按任务展示状态/错误/结果/来源/工具，复用业务面板逐项确认；实际 SFC 编译/SSR 测试验证安全文本、来源分组及保存预览提示。
- [x] 前端 npm test 37 passed；vue-tsc 与生产构建通过。沿用既有确认/幂等交互测试；未进行浏览器多预览完整交互验收。


## Task 9：跨模块与迁移集成、可选在线功能抽样

**Files:** 新增 tests/test_multi_integration.py；更新 .env.example、docker-compose.yml、scripts/online/README.md；需要在线脚本时新增 scripts/online/multi.py。

- [x] 跨模块测试以真实模型 SDK + HTTP 替身、实际专业 Agent/工具服务/SQL、Alembic 临时 SQLite、ASGI HTTP/SSE 覆盖两份预览及回答失败后恢复。
- [x] 聊天阶段 Reservation/Bill 零新增；每份预览独立确认幂等键、重复确认一份结果、他人确认 404；历史/租约/取消与 RAG 归属在其他定向覆盖。
- [x] .env.example/Compose 同步开关与预算默认 false；真实 .env、既有进程和开发库未修改。运行文档注明新代码启动前先迁移0005。
- [x] 后端最终全量 482 passed / 2 skipped / 7 warnings（78.35 秒），前端37项与构建通过；实际命令见实施记录。

| 位置 | 必需验证命令 | 目的 |
| --- | --- | --- |
| backend | D:/condaenv/campus-smart/python.exe -s -m pytest tests/test_multi_contracts.py tests/test_planner.py tests/test_multi_memory.py tests/test_multi_tools.py tests/test_multi_dispatch.py tests/test_multi_orchestration.py tests/test_multi_chat.py tests/test_multi_integration.py -q | 新行为定向 |
| backend | D:/condaenv/campus-smart/python.exe -s -m pytest tests/test_migrations.py -q | 临时 SQLite 升降级与 MySQL 离线 DDL |
| backend | D:/condaenv/campus-smart/python.exe -s -m pytest -q | 后端全量 |
| frontend | npm test | 前端关键行为 |
| frontend | npm run build | TypeScript 与生产构建 |
| 仓库根目录 | git -c core.whitespace=cr-at-eol diff --check | 差异空白 |

若 Windows 已知依赖导致某项检查需在现有 Linux 容器环境执行，记录实际命令与范围；不要为了测试重建用户整套服务。真实 MySQL/Redis 有专用测试环境时补必要集成，未执行则如实单列，不将 SQLite 冒充 MySQL 并发验证。


## Task 10：交接、开关与文档自审

**Files:** 新增 docs/implementation-multi-agent.md；同步 PRD.md、ROADMAP.md、HANDOFF.md、README.md、design/multi-agent-orchestration.md 和本计划。

- [x] 设计、PRD、ROADMAP、HANDOFF、README、运行文档与实施记录同步代码 head/默认开关/状态/错误/验证边界。
- [x] 保留既有未提交改动，无提交/推送/真实配置修改/开发库迁移/现有进程重启；M2 保持未开始。
- [x] 文档检查通过：23 份 Markdown、253 个本地链接、2 个 JSON/4 个 Python 示例及代码围栏；差异空白检查通过。

## 实际差异与待补验收

- Planner 预检明确条件等可零模型调用，其他至多一次；task/记忆上下文放新 orchestration schema，原 agent schema 不反向导入。
- 父 ChatEvent 为严格 type + payload 并按事件类型验证内部 Pydantic 模型；无新增聊天端点或队列依赖。前端分组由 MultiAgentStatus 组合已有组件完成。
- 原计划每条测试大纲包含多个边缘情形，上面清单按实际用例改写，不宣称所有原列举故障都逐项做过注入。关键状态、权限、失败/取消/恢复与写边界已覆盖；全量通过不能代替环境验收。
- [ ] 补充回归：强制触发摘要后的多 Agent 共享快照、保留旧审计行的迁移数据断言、COMMIT 成功但响应丢失的专门注入、四目标同时规划与全部配置边界参数化。相应实现/通用恢复在现有测试覆盖，以上未作新增专用用例。
- [ ] 运行环境：按实施记录先迁移0005、部署兼容前后端、开启开关。当前未执行，不能将代码完成说成当前运行实例已支持。
- [ ] 可选独立验收：真实供应商语义分工与依赖拒绝、真实 MySQL 并发/Redis、浏览器多卡及两预览分别确认、交付镜像重建。本轮没有付费调用，auto.py 不覆盖 M1。

## 文档自审与验证基线

后端最终482项、前端37项和构建证据见 [实施记录](../../implementation-multi-agent.md)；两个专用依赖测试未配置而跳过，七条警告为既有警告。Markdown 链接/围栏、新设计及计划 JSON/Python 示例语法与差异空白检查通过，实际检查命令与范围已写实施记录。历史单意图433/30等数字仅为历史，不作为 M1 验收。
