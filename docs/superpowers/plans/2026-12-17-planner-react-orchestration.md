# Planner 闭环与子 Agent ReAct Implementation Plan

> 历史计划提示（2026-12-17）：任务和授权文字属于当时阶段，不覆盖后续用户指令；状态见 [交接](../../HANDOFF.md)。M1/M2a已实现，本机库0006、当前配置已开启M2a且用户简单试用可用；三级记忆尚待详细设计。

2026-12-17执行状态：用户在文档完成后明确要求编码，8项任务已实施。实际文件/签名与计划伪代码差异、测试范围和未执行项目见 [实施记录](../../implementation-planner-react.md)。默认关闭新策略，保留既有未提交改动。后续用户单独授权迁移，本机开发库已完成备份和0006升级，见实施记录。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task in the current session. 步骤使用复选框；本计划不授权子代理、自动提交/推送、真实配置修改、开发库迁移、现有进程重启或付费调用。用户已授权实现代码；本计划不授权开发环境变更或集成操作。

**Goal:** 将M1一次规划与固定汇总升级为Planner规划/评估/合并/有界重规划，子Agent统一结构化ReAct，保留成功结果、证据与业务确认边界。

**Architecture:** 复用现有父ChatRun、四专业Agent和单协调者，新增独立v4协议与追加状态，按批并行、跨批绑定已提交类型输出。Planner decide与compose可替换，ReAct运行时执行白名单动作，服务端验证状态、证据、依赖和预算。

**Tech Stack:** 沿用Python/FastAPI、Pydantic、SQLAlchemy/Alembic、现有模型/RAG/业务适配器、Vue 3/TypeScript/Pinia与pytest/node:test。无新增编排框架、消息队列或依赖服务。

**Spec:** [完整技术设计](../../design/planner-react-orchestration.md)，2026-12-17文档阶段；[M1基线](../../design/multi-agent-orchestration.md)及其482/37历史测试不算本计划验收。

## 全局约束

- 实现M2a：Planner首规/复评/合并与ReAct；复杂同批DAG、同域多笔预览与草稿操作隔离M2b后置。
- 默认PLANNER_LOOP_ENABLED=false；启用需INTENT_ENABLED与MULTI_AGENT_ENABLED。旧显式/auto单目标、v1/v2/v3读取及M1继续兼容。
- 至多3执行批、每批1–4任务、总计8任务、并发默认2、同批每Agent最多1任务；总工具/检索16、总实际LLM请求40。次数执行前预占，不退款。
- 子Agent默认4决策步骤含finish；knowledge每任务最多2检索。首规+复评至多4调用，compose至多1调用；复评统一在批末进行。
- 父超时推荐300秒、lease至少330秒，仅启用时校验预算覆盖；不在代码阶段直接改用户.env。引用/动作/证据/最终文本有界并严格校验。
- Planner没有业务工具/确认权限，身份来自服务端；预览不自动重试、同类本run只能一份准备动作。查询失败最多一次受控重试，成功结果复用。
- 一个父run、一条assistant消息、一个metadata写入者；v4轮次/任务追加、终态不可改写。停止/断线/租约恢复不续跑，GET不执行。
- 本地开发库不用于测试。迁移只新增0006，不修改0001–0005；SQLite迁移和MySQL离线DDL均必需，真实MySQL/Redis未运行则单列。
- 不输出/存储完整思维链或提示词；动作审计仅安全摘要，私人类型输出保存授权聊天metadata。
- 每个新增后端行为先写断言失败测试，再实现和绿灯；先完成设计再改接口。库API编码前按可用文档核对，不复制计划伪代码充当生产实现。

## 文件与接口地图

| 任务 | 新增/修改文件 | 产出 |
| --- | --- | --- |
| 1 | 新增backend/app/schemas/agent_runtime.py、planner_loop.py、chat_metadata.py；测试test_planner_loop_contracts.py | 动作、观测、类型输出、任务报告、Planner决策、v4与兼容解码 |
| 2 | 新增services/agent_results.py；修改services/business.py、adapters/business.py；测试test_agent_results.py | OutputFactory/EvidenceRegistry/BindingRegistry/GoalValidator/TaskLedger |
| 3 | 新增models/agent_steps.py、repositories/agent_steps.py、migrations/versions/0006_agent_steps.py；修改models/tools.py、repositories/tools.py、schemas/tools.py、migrations/env.py和main.py模型注册；测试test_agent_steps.py、test_migrations.py | 先审计再执行、工具step关联、旧行与权限兼容 |
| 4 | 新增adapters/agent_runtime.py、services/react_runtime.py；修改adapters/llm.py、services/agents/*.py、agent.py、rag.py、tools.py；测试test_react_runtime.py、test_react_specialists.py | 统一有界决策/动作/观测/finish协议及专业适配 |
| 5 | 新增services/planner_loop.py；修改adapters/planner.py、llm.py；测试test_planner_loop_service.py | Planner decide/compose、目标评估与合并验证/降级 |
| 6 | 修改services/orchestration.py、dispatch.py、chat.py、memory.py、repositories/chat.py、main.py、core/config.py、.env.example、docker-compose.yml；测试test_planner_loop_orchestration.py | 跨批协调、全局预算、v4保存/恢复、策略与装配 |
| 7 | 新增frontend/src/services/plannerLoop.ts、tests/planner-loop.test.ts；修改api.ts、stores/chat.ts、PlannerLoopStatus.vue、WorkbenchView.vue、component-render.test.ts | v4解码、批次/步骤/引用/预览展示 |
| 8 | 新增backend/tests/test_planner_loop_integration.py；更新运行文档与本计划 | 真实服务+替身传输+隔离SQL集成、全量回归与实施记录 |

表中省略前缀的schemas/adapters/services/models/repositories路径均相对backend/app/，migrations相对backend/，test_*.py相对backend/tests/；前端路径已完整列出。实现前读取对应现有代码，新增文件保持单一职责，不进行无关重构。

原设计接口草图（用于说明职责，实际签名/文件映射以实施记录为准）：

~~~python
from typing import Protocol

class AgentActionModel(Protocol):
    async def propose_action(self, request: "AgentActionRequest") -> "AgentAction": ...

class PlannerLoopModel(Protocol):
    async def decide_loop(self, request: "PlannerLoopRequest") -> "PlannerLoopDecision": ...
    async def compose_answer(self, request: "CompositionRequest") -> "FinalAnswerDraft": ...

class ReActRuntime:
    async def run_task(self, assignment: "TaskAssignment", context: "TaskRunContext",
                       emit: "StepEventSink") -> "TaskReport": ...

class PlannerLoopService:
    async def decide(self, state: "PlannerLoopState") -> "ValidatedDecision": ...
    async def compose(self, state: "PlannerLoopState") -> "FinalAnswer": ...
~~~

这些类型由Task 1定义：TaskRunContext含已验证AgentContext、PreparedMemory、共享RunBudget及只读能力策略；StepEventSink是异步类型事件回调。PlannerLoopState是不可变的已提交v4快照与服务端上下文，不混入候选JSON。ReActRuntime的propose/execute_action/validate_finish/limit_result对应动作适配、网关执行、结果验证和安全超限报告。RunBudget协议在基础schema，只暴露reserve_llm/reserve_action/ensure_time，不允许工具依赖Planner服务。

## Task 1：结构化契约与版本分派

**Interfaces:** TaskSpec/M1 PlannerDecision旧类型不变；AgentAction为tool/retrieve/finish判别联合。TaskReport分离execution_status/outcome（answered/insufficient_evidence/needs_clarification/pending_confirmation/unable_to_complete）。PlannerLoopDecision包含首次proposed_goals与goal_assessments/next_tasks；后续不能改目标全集。TaskProposal含purpose固定枚举及仅检索必填的search_query，TaskAssignment由服务端生成。decode_chat_metadata分派v1–v4的新入口只依赖schemas，不导入服务。

- [x] 新增严格动作/报告/决策/v4契约测试，覆盖thought/身份额外字段、版本布尔值、非法报告、空continue及非法JSON。

~~~python
import pytest
from pydantic import ValidationError
from app.schemas.agent_runtime import ActionAdapter

def test_agent_cannot_send_thought_or_control_identity():
    with pytest.raises(ValidationError):
        ActionAdapter.validate_python({"kind": "tool", "name": "list_bills",
            "arguments": {}, "thought": "internal", "user_id": "other"})
~~~

- [x] 观察缺模块红灯后补实现；新增行为断言与旧multi/specialist契约在本轮全量回归通过。实际命令见实施记录。
- [x] 实现新Schema、v1–v4联合解码、容量和跨字段约束；按路由预分配目标，验证首规全集及前批output_ref绑定。
- [x] 固定criterion/purpose与能力对应，类型化claim_evidence、未解决事项引用与包含真实有界data的动作观测。
- [x] 保留M1任务t1…t4，v4定义t1…t8；验证空初始快照、任务/报告一致性与终态不可逆。配置及前端反例验证非法终态。
- [x] 新增及M1/单目标旧测试全部通过；未把真实语义充分性算作Schema验收。

## Task 2：可信输出、证据、绑定及目标检查

**Interfaces:** OutputFactory.from_tool/from_retrieval生成DomainOutput；EvidenceRegistry.register和resolve生成/核实evidence；BindingRegistry.resolve(assignment, committed_reports, context)返回已校验输入；GoalValidator.validate(proposal, state)返回GoalAssessment；TaskLedger.key/record/progress处理重复和跨轮不变量。签名使用Task 1类型，schema不回引这些服务。

- [x] test_agent_results验证Decimal精确转分和拒绝浮点/非有限/有损金额；输出由真实观测投影，不从answer提取。

~~~python
import pytest
from decimal import Decimal
from app.services.agent_results import normalize_amount_cents

def test_currency_is_projected_from_decimal_not_model_float():
    assert normalize_amount_cents(Decimal("12.30")) == 1230
    with pytest.raises(ValueError):
        normalize_amount_cents(12.3)
~~~

normalize_amount_cents是Task 2新增的纯函数，拒绝非Decimal、非有限、超范围与多余小数，不能使用四舍五入改变真实金额。

- [x] 实现可信输出工厂、limit+1完整性标记和资源归属检查，保持旧HTTP业务Schema；条件预览集成读取真实SQL值。
- [x] 测试原文literal依据、同批/失败输出拒绝；两批真实集成验证上批可用时段字段绑定下一批预览。
- [x] 实现固定字段映射、条件枚举、执行前再次核对参数；缺槽位返回澄清，预览沿用冲突保护；无支付/收费能力时拒绝推导。
- [x] 测试同义任务key、换ID同digest不算进展、成功读不重放和共享预算；旧业务/权限用例继续通过。

## Task 3：步骤审计与0006迁移

**Interfaces:** AgentStepRepository.start(context, task_id, step_no, action_summary)、finish(identity,status,error,elapsed)、settle_task(context,task_id)、list_for_runs(context,run_ids)；SQL先验证用户/会话/run与活动v4任务。tool_calls增加可空step_no；旧v1–v3调用仍可空。

- [x] 新增0006并验证step_no、agent_steps与可逆升降级；旧迁移文件哈希保持不变。未另造旧行迁移夹具。
- [x] test_agent_steps复用真实ChatRepository临时SQL夹具，保存合法活动v4任务，验证其他用户start/finish被拒绝。

~~~python
from app.core.errors import AppError

async def assert_audit_prevents_action(repository, context, perform_action):
    try:
        await repository.start(context, "t1", 1, {"kind": "retrieve", "name": "knowledge_search"})
    except AppError:
        assert perform_action.calls == 0
        return
    raise AssertionError("foreign task must be rejected before any action")
~~~

- [x] 验证活动任务归属、重复step唯一冲突、运行终态拒绝新步骤，以及恢复时不把已中断步骤改为成功。
- [x] 注册新模型/仓储与工具step关联；执行前提交审计、结束/取消结算悬空动作，断线集成核对SQL步骤终态。
- [x] 新增步骤与旧工具/迁移测试通过；临时SQLite覆盖head升降级及返回0005再升级，MySQL仅离线DDL，不连接开发库。

## Task 4：统一ReAct与专业能力适配

**Interfaces:** AgentActionRequest含分配任务、能力/动作Schema、有限观测；AgentActionModel.propose_action可替换。ReActRuntime执行一次决策、一个受审计动作或finish，返回可信TaskReport。专业策略注册表决定动作类型/工具，非模型决定。

- [x] test_react_runtime使用脚本动作Model、记录型Audit、真实共享Budget和RAG替身装配运行时，不引入生产测试端点。

~~~python
async def test_retrieval_observation_precedes_second_decision(knowledge_rig):
    rig = knowledge_rig
    rig.model.script = [
        {"kind": "retrieve", "query": "体育馆预约规则"},
        {"kind": "finish", "proposed_outcome": "insufficient_evidence", "answer": "资料不足",
         "selected_output_ids": [], "claim_evidence": [], "unresolved_items": [
             {"code": "evidence_gap", "goal_id": "g1", "missing_fields": [],
              "message": "未检索到可核实的预约规则", "suggested_agent_id": None}
         ]}
    ]
    report = await rig.runtime.run_task(rig.assignment, rig.context, rig.emit)
    assert len(rig.gateway.actions) == 1
    assert rig.model.requests[1].observations[0].status == "succeeded"
    assert report.execution_status == "completed"
    assert report.outcome == "insufficient_evidence"
~~~

fixture网关默认返回一次成功但无证据的检索观测，所有观测字段按Task 1构造。另写反例删除evidence_gap后断言AGENT_RESULT_INVALID，确保正常资料不足与非法结果不混淆。

- [x] 实现一次决策一个受审计动作、finish计步、最后一步禁止外部动作；测试末步拦截、共享额度与专业白名单拒绝。
- [x] 两次检索测试验证完整有界观测先于下一决策，局部S1映射为稳定e1且同源证据不重复。
- [x] 四专业能力在M2a接共享ReAct；finish仅选择可信已有outputs，所有真实预览保留并在复评/合并前查SQL复验。
- [x] 真实HTTP/SQL集成验证预览成功后回答失败、提交后响应丢失：prepare只执行一次，恢复原预览且明确失败状态。
- [x] 所有专业/工具/RAG旧回归通过；显式模式、auto单目标与M1保留原路径。

## Task 5：Planner决策、评估和最终合并

**Interfaces:** PlannerLoopService.decide调用一次decide_loop并返回ValidatedDecision（已冻结目标/已编号任务或终止指令）；compose调用一次compose_answer并验证为FinalAnswer。FinalAnswerValidator与PlannerResultRenderer放services/aggregation.py，后者只消费TaskReport/GoalAssessment，不把v4强转v3。

- [x] Planner模型采用可替换队列/记录替身；service和integration夹具提供合法初始目标、报告与受控异常。

~~~python
import pytest
from app.core.errors import AppError

async def test_planner_cannot_finalize_a_goal_without_required_evidence():
    service, model, state = make_service_with_missing_evidence()
    model.decisions = [finalize_proposal_for(state.goals)]
    with pytest.raises(AppError) as error:
        await service.decide(state)
    assert error.value.code == "PLANNER_DECISION_INVALID"
    assert model.decide_calls == 1
~~~

该文件显式导入pytest/AppError，make_service_with_missing_evidence基于已定义make_state，finalize_proposal_for返回全部目标satisfied但没有来源的严格决策；辅助构造不用真实模型/数据库。

- [x] 实现首规/复评范围、冻结目标、状态优先规则、只读补试和no_progress验证；测试缺证据不能finalize及否定预约不能授权预览。
- [x] compose验证目标覆盖、任务/证据引用；回归验证结构化澄清进入可见答复，超长合并仍保留失败、缺字段与确认提示。
- [x] 实现一次有界compose、关键状态模板和确定性降级；真实传输503集成仍仅一次compose且不重放子任务。
- [x] Planner service及M1 planner/renderer旧回归通过；真实语义与引用忠实度验收单列。

## Task 6：跨批协调、预算、v4恢复与策略装配

**Interfaces:** 新策略实例可放services/planner_loop.py中的PlannerLoopOrchestrator.stream(context,route)；保留M1 MultiAgentOrchestrator。RunBudget实现与TaskLedger由每run创建，new_run隔离。ChatRepository支持v4 append/终态校验，decode入口分派v1–v4。

- [x] 同步屏障证明同批并行、子任务完成即保存且全批结束后才复评；真实集成验证第二批读取前批已提交输出。

~~~python
async def test_review_waits_until_entire_batch_is_settled():
    rig = build_barrier_rig()
    run = rig.start()
    await rig.both_workers_started()
    rig.release_first()
    await rig.first_report_committed()
    assert rig.planner.review_calls == 0
    rig.release_second()
    await run
    assert rig.planner.review_calls == 1
~~~

build_barrier_rig辅助工厂写在该文件，使用asyncio.Event而非耗时比较；start返回消费stream的Task，finally取消/收集，避免失败时遗留任务。

- [x] 实现3批/8任务/16动作/40请求及deadline硬边界；测试配置上限、低额度、worker预留、成功读防重放与证据无进展。未穷举边界组合。
- [x] 实际模型传输前统一预占，覆盖分类/摘要/改写/动作/规划与合并，不重复扣减；预览每种每run预占一次不退款。
- [x] v4集成使用Alembic临时SQLite、隔离Settings、真实SDK MockTransport和ASGI SSE；旧v3/auto幂等回归通过。
- [x] 实现单协调者、提交后发事件、候选/已提交副本分离及追加/终态不变量；集成核对SSE与SQL公开投影一致。
- [x] 断线后保留前批结果与真实预览，未完成任务/步骤结算；测试取消不等待未消费回执、GET恢复不重POST/不执行。
- [x] 启用时校验272秒预算与lease；.env.example/Compose默认false，真实.env保持原样；Chat/auto/M1/显式回归通过。

## Task 7：前端v4、批次/步骤/多次来源与确认

**Interfaces:** plannerLoop.ts导出checkPlannerLoopMetadata、PlannerLoopStreamState、goalPresentation、stepPresentation；api.ts使用版本联合。store只消费已解码事件，不自己执行规划。MultiAgentStatus根据schema_version选择M1或v4展示，不把两个版本状态强制合并。

- [x] 新增v4独立fixture/解码测试，拒绝未知版本、内部字段、错配目标/来源、伪造完成与提前文本。

~~~typescript
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {checkPlannerLoopMetadata} from '../src/services/plannerLoop.ts'

test('awaiting confirmation cannot be displayed as resolved', () => {
  const value = makeAwaitingConfirmationMetadata()
  value.termination.resolved = true
  assert.throws(() => checkPlannerLoopMetadata(value))
})
~~~

makeAwaitingConfirmationMetadata在本测试文件构造Task 1完整合法v4，先断言未篡改版本能通过，再验证反例，避免因fixture本身不合法而假通过。

- [x] 实现v4事件状态机，约束批次/任务/步骤先后、终态不复活、合并后才发文本；现有测试未穷举全部事件排列。
- [x] store测试正常终态与断流后GET恢复且POST仅一次；沿用业务面板逐项独立确认和幂等协议。
- [x] 真实SFC编译渲染测试验证批次、步骤、失败、缺信息、保存预览提示和HTML转义；来源按task/evidence映射。
- [x] 前端42项测试与vue-tsc/生产构建通过；没有将组件测试当作浏览器端到端验收。

## Task 8：集成、回归与文档交接

- [x] 真实SDK HTTP替身+实际Planner/ReAct/业务工具+Alembic SQL+ASGI SSE验证两批依赖任务；RAG多检索另由运行时测试验证。
- [x] 本轮集成覆盖可用性与账单并行、条件预览/条件不成立、局部失败、compose降级、预览回答失败、未知提交及断线；其他组合保留补验清单。
- [x] 断言聊天不创建Reservation/Bill、未知prepare响应后调用次数仍为1、GET零执行；权限与结构化输出反例沿用新旧回归。
- [x] 使用已有Linux依赖镜像只读挂载源码、禁网运行本轮后端全量；前端测试/构建及差异空白检查见实施记录。
- [x] 新增implementation-planner-react.md并同步设计/PRD/ROADMAP/HANDOFF/README，记录迁移、开关、实际文件差异及限制。
- [x] 将真实模型、专用MySQL/Redis、浏览器和交付镜像列为未运行项目，不拼接M1历史成绩。

| 位置 | 必需验证命令 | 范围 |
| --- | --- | --- |
| backend | D:/condaenv/campus-smart/python.exe -s -m pytest tests/test_planner_loop_contracts.py tests/test_agent_results.py tests/test_agent_steps.py tests/test_react_runtime.py tests/test_planner_loop_service.py tests/test_planner_loop_orchestration.py tests/test_planner_loop_integration.py -q | 新协议/行为/集成 |
| backend | D:/condaenv/campus-smart/python.exe -s -m pytest tests/test_migrations.py -q | 临时SQLite升降级及MySQL离线DDL |
| backend | D:/condaenv/campus-smart/python.exe -s -m pytest -q | 后端全量 |
| frontend | npm test | 前端交互与组件 |
| frontend | npm run build | 类型和生产构建 |
| 根目录 | git -c core.whitespace=cr-at-eol -c core.safecrlf=false diff --check | 差异空白 |

## 实施与补验状态

本计划8项代码任务已实现，上述清单按实际文件与证据重写；接口草图和示例fixture名称为原设计说明。未把示例的所有组合都算作已验证。测试命令/实际结果使用本轮证据，保留工作区，不提交、推送、重启或付费调用；本机开发库迁移由后续用户单独授权并完成。


以下为独立补验，不表示已执行；用户后续已开启M2a并简单试用，但这些结构化验收仍待安排：

- [ ] 穷举第三批/第八任务、动作/模型满额度、父deadline与失败并发组合，以及跨run绑定的专门反例。实际开发库旧行迁移前后哈希保留验证已完成。
- [ ] 增加资料检索+业务两批闭环的完整HTTP集成、全部子任务失败/lease恢复/父metadata未知提交的v4组合测试。
- [ ] 扩展前端多批事件排列、两个预览独立确认、切换会话/迟到事件与RESULT_PERSIST_FAILED的v4交互组合。
- [ ] 在专用MySQL/Redis和真实供应商上抽样验证目标理解、语义充分性与引用；浏览器端到端和交付镜像重建单列。
