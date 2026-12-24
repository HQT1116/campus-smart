# 论文检索 MCP 与学术 Agent 实施计划

> 执行状态（2026-12-21）：用户已授权应用开发，代码已实现、默认关闭，当前进度以本表为准。未提交/部署，未启用子代理。完整证据及启用方式见 [实施记录](../../implementation-mcp.md)。

**Goal:** 新增academic_server和academic_agent，完成论文检索、摘要阅读/比较、五类路由及可恢复引用。

**Architecture:** arXiv由可替换PaperProvider封装，Server拥有结果缓存/共享限流；Agent通过统一网关取证。旧metadata严格保留，新增v5及路由v2承载学术来源和五目标。

**Tech Stack:** 阶段A的MCP基础、现有HTTP/Redis、Pydantic与Planner/ReAct、Vue/TypeScript。

**Spec:** [学术设计](../../design/academic-agent.md)、[MCP设计](../../design/mcp-tools.md)；[总计划](2026-12-21-mcp-tools.md)约束全部适用。

## 实际交付与证据映射

| 任务 | 状态 | 实际证据 |
| --- | --- | --- |
| C1 论文契约/适配 | 已实现 | test_papers/paper_service；ID月份、实际版本、Atom分页/单篇数量、容量 |
| C2 缓存/限流/Server | 已实现 | test_mcp_academic/paper_cache/mcp_redis_live；全实例单请求/3秒间隔 |
| C3 路由/v5 | 已实现 | test_academic_contracts及旧intent/metadata回归；新旧类型分离 |
| C4 学术运行时 | 已实现 | test_academic_runtime/integration；真实来源、两篇比较、预算、记忆、取消/finish结算 |
| C5 M1/M2a/SQL | 已实现 | test_academic_orchestration/mixed/sql；五目标、有界批次、部分失败、租约恢复 |
| C6 前端/回归/交接 | 自动化完成 | frontend academic/component-render；后端842/前端59/构建；工作历史/输入裁剪已覆盖，真实质量待验 |

- [x] 本阶段代码与自动化回归完成，SDK/SQL/HTTP/SSE使用真实实现，上游和模型用替身。
- [x] 启动、配置、默认关闭、未迁移/未重启等边界写入实施记录。
- [ ] 真实arXiv/LLM语义质量、浏览器和新Linux镜像/四进程负载验收（本轮未执行）。

下面保留原计划的详细验收矩阵与示例；未勾选表示没有逐项按该示例/命令完成同名测试，不能用整套全测通过替代每一条断言。实际测试文件已按上表整合，部分原拟文件名未创建。它们是后续补强清单，不代表上述已实现模块尚未编码。

## 模块与接口

PaperProvider.search(args:PaperSearchArgs)->PaperSearchResult和get(args:PaperGetArgs)->PaperGetResult由adapters/papers.py定义；ArxivProvider实现。PaperService.search/get封装缓存、限流、投影和错误，academic_server仅验证票据再调用服务。AcademicRuntime执行有界动作，AcademicAgent.stream适配既有专业Agent接口。

新增schemas/papers.py、academic_runtime.py、chat_metadata_v5.py、orchestration_v5.py、planner_loop_v5.py；adapters/papers.py、arxiv.py、paper_cache.py；services/papers.py、academic_runtime.py、agents/academic.py；mcp_servers/academic.py。前端新增services/academic.ts、components/AcademicSources.vue。

测试辅助mcp_helpers.py增加paper_mcp（官方协议+HTTP上游替身）、academic_chat（结构化模型替身+隔离SQL+SSE）、paper_clock（可控时钟+共享限流存储）。辅助方法在各任务定义并独立测试，不调用开发库或真实付费模型。

## Task C1：论文类型、arXiv适配和投影

**Files:** 新增schemas/papers.py、adapters/papers.py、adapters/arxiv.py、backend/tests/test_paper_contracts.py、test_arxiv_provider.py。

**Interfaces:** PaperSearchArgs、PaperGetArgs、PaperRecord和两个Result；PaperProvider.search/get；所有字段和上限按学术设计第2节。

- [ ] 写失败测试：关键词/作者/分类/日期转换，ID新旧格式/版本、空结果、Atom错误/缺字段、网络失败、恶意链接、页容量/摘要截断及正确next_offset。

```python
def test_search_window_and_identity_are_strict():
    import pytest
    from pydantic import ValidationError
    from app.schemas.papers import PaperSearchArgs
    with pytest.raises(ValidationError):
        PaperSearchArgs(query='retrieval', offset=40, limit=11)
    with pytest.raises(ValidationError):
        PaperSearchArgs(query='retrieval', user_id='someone_else')

async def test_version_is_taken_from_upstream(arxiv_provider):
    paper = (await arxiv_provider.get_paper_fixture(version=3)).paper
    assert paper.version == 3
    assert paper.abstract
    assert paper.abs_url.endswith('v3')
```

- [ ] 运行 -m pytest tests/test_paper_contracts.py tests/test_arxiv_provider.py -q确认新增能力缺失导致失败。
- [ ] 实现类型与适配器，固定上游域名，构造/转义查询，单次请求无自动重试；只读取有界响应，不下载PDF。
- [ ] 实现12000字节投影，完整/片段/作者省略标记；页游标按真实交付条数推进，技术失败不当无结果。
- [ ] 测试转绿，记录API手册依据和未验证的真实连通性。

## Task C2：缓存、共享限流与学术Server

**Files:** 新增adapters/paper_cache.py、services/papers.py、mcp_servers/academic.py、backend/tests/test_paper_service.py、test_mcp_academic.py；修改bootstrap/mcp.py、cli/mcp.py、core/config.py、.env.example。

**Interfaces:** PaperService.search/get，消费PaperProvider和共享Redis；官方MCP输出遵守阶段A协议，Server只接受两工具及学术票据。

- [ ] 写失败测试：缓存键含全部筛选/分页/版本，错误不缓存，空结果60秒，latest与明确版本TTL区分，缓存命中仍执行票据/审计；两实例共享限流且无并发上游。

```python
async def test_cache_does_not_bypass_audit(paper_mcp):
    await paper_mcp.call('search_papers', {'query': 'RAG'})
    await paper_mcp.call_in_new_run('search_papers', {'query': 'RAG'})
    assert paper_mcp.upstream_calls == 1
    assert len(await paper_mcp.tool_audit_rows()) == 2

async def test_shared_arxiv_limit(paper_clock):
    await paper_clock.run_two_instances()
    assert paper_clock.max_upstream_in_flight == 1
    starts = paper_clock.upstream_started_at
    assert all(b - a >= 3 for a, b in zip(starts, starts[1:]))
```

- [ ] 运行 -m pytest tests/test_paper_service.py tests/test_mcp_academic.py -q确认失败，再实现共享锁/间隔、TTL/故障策略和独立Server。
- [ ] 验证Redis/上游失败、取消等待、锁过期持有者校验、限流期限、参数/票据越权、安全错误；学术票据不含私人数据。
- [ ] 测试转绿；用真实官方Client验证发现只有两工具，不开放任意网络/文件读取。

## Task C3：五类路由与v5严格契约

**Files:** 新增schemas/academic_runtime.py、chat_metadata_v5.py、orchestration_v5.py、planner_loop_v5.py、backend/tests/test_academic_contracts.py、test_chat_metadata_v5.py；修改schemas/intent.py、agent.py、agent_runtime.py、chat_metadata.py、services/intent.py、adapters/intent.py、core/config.py。

**Interfaces:** 路由v2含academic、第五Score；AcademicToolAction为带严格参数的判别联合；v5按single/independent_parallel/planner_loop分别解码，新GoalId=g1–g5、最多5目标，任务仍t1–t8。旧类型不放宽。

- [ ] 写失败测试：启用/禁用学术、学术与校园混合意图、只解释概念、路由接口零执行；v1–v4历史照旧严格校验，v5非法字段/引用/超过目标任务上限拒绝。

```python
def test_fifth_goal_belongs_to_new_contract_only(metadata_fixtures):
    import pytest
    from app.schemas.chat_metadata import decode_chat_metadata
    value = decode_chat_metadata(metadata_fixtures.v5_with_five_goals())
    assert value.schema_version == 5
    with pytest.raises(ValueError):
        decode_chat_metadata(metadata_fixtures.v4_with_fifth_goal())
```

- [ ] 运行 -m pytest tests/test_academic_contracts.py tests/test_chat_metadata_v5.py tests/test_intent.py tests/test_intent_api.py -q确认失败。
- [ ] 实现新类型与版本分派；保持显式chat/knowledge/tools、旧路由摘要、开关关闭后的v5历史读取；不增加answer_mode。
- [ ] 对ACADEMIC_ENABLED要求MCP/INTENT，未就绪明确能力错误；分类不授予工具执行权。上述测试转绿。

## Task C4：学术单目标运行时、证据和引用

**Files:** 新增services/academic_runtime.py、services/agents/academic.py、backend/tests/test_academic_runtime.py、test_academic_agent.py；修改adapters/agent_runtime.py、services/tool_gateway.py、dispatch.py、services/agent_results.py、schemas/agent.py、main.py。

**Interfaces:** AcademicRuntime.run按4步/3工具/60秒执行AcademicToolAction/finish，AcademicAgent.stream输出文本、工具安全状态、academic_result和完成结果；PaperEvidence按实际ID/版本/交付摘要登记。

- [ ] 写失败测试：搜索→读取→finish、两篇比较、空/单篇/片段、未知引用/编造ID、工具越权、最后一步只能finish、父预算/超时/取消/上游失败。

```python
async def test_comparison_requires_real_sources(academic_chat):
    result = await academic_chat.compare_two_fixture_papers()
    assert len(result.academic.sources) == 2
    assert set(result.academic.cited_source_ids) <= {s.source_id for s in result.academic.sources}
    assert result.academic.basis == 'abstract'
    assert academic_chat.budget.action_calls <= 3

async def test_invented_get_id_is_blocked(academic_chat):
    await academic_chat.propose_unobserved_paper_id()
    assert academic_chat.last_error == 'TASK_BINDING_INVALID'
    assert academic_chat.get_paper_calls == 0
```

- [ ] 运行 -m pytest tests/test_academic_runtime.py tests/test_academic_agent.py -q确认失败。
- [ ] 实现共用学术循环与Agent，准入两工具并通过同一网关；get ID必须来自原文/本任务结果，硬筛选不得覆盖。
- [ ] 实现PaperEvidence/AcademicMetadata与引用校验；答复明确摘要依据，缺实验细节不造数，私人记忆不混成论文证据。
- [ ] 测试转绿；dispatch不再仅允许业务Agent发送工具状态，改为认可能力表校验，同时保留旧Agent权限。

## Task C5：M1/M2a、持久化与部分成功

**Files:** 修改services/planner.py、planner_loop.py、planner_loop_orchestration.py、planner_loop_state.py、orchestration.py、react_runtime.py、agent_results.py、schemas/planner_public.py、repositories/chat.py、repositories/tools.py、repositories/agent_steps.py、services/workflow.py；新增backend/tests/test_academic_orchestration.py、test_academic_integration.py。

**Interfaces:** research_papers映射academic_agent；新版本paper_evidence输出不能进入业务绑定；v5持久化/公开投影保留五目标与论文来源，GET零重放。

- [ ] 写失败测试：M1四任务含academic成功、五目标needs_split零执行；M2a五目标分批覆盖且每批≤4，总预算不升；学术失败保留场馆/账单成功预览。

```python
async def test_five_goals_use_bounded_batches(academic_chat):
    snapshot = await academic_chat.run_five_goal_planner_fixture()
    assert len(snapshot.state.goals) == 5
    assert all(len(batch.task_ids) <= 4 for batch in snapshot.state.rounds)
    assert len(snapshot.state.tasks) <= 8
    assert academic_chat.budget.action_calls <= 16

async def test_restore_does_not_call_paper_server(academic_chat):
    await academic_chat.complete_academic_run()
    before = academic_chat.paper_calls
    restored = await academic_chat.get_run_and_history()
    assert restored.schema_version == 5
    assert academic_chat.paper_calls == before
```

- [ ] 运行 -m pytest tests/test_academic_orchestration.py tests/test_academic_integration.py -q确认失败。
- [ ] 将paper观测/报告/来源融入Planner评估和合并；原有限重规划/取消/目标覆盖检查保持，不能只扩枚举而漏g5/来源类型。
- [ ] 写入v5并加入public_metadata安全投影，不向公开历史泄露完整输入绑定、观测摘要或工具参数；恢复只读存量。
- [ ] 为ToolRepository/AgentStepRepository、聊天终态/状态转换/恢复增加版本感知授权视图；academic_tool按SQL tool步骤存储，preview检查显式限制业务Agent，测试v5未授权任务不能执行、终态不可回退、崩溃恢复只结算不重放。
- [ ] 测试转绿，补旧v1–v4路由/业务/RAG回归，保证新开关关闭也能读v5历史。

## Task C6：前端、最终回归与运行文档

**Files:** 新增frontend/src/services/academic.ts、frontend/src/components/AcademicSources.vue、frontend/tests/academic.test.ts；修改services/api.ts、multi.ts、plannerLoop.ts、stores/chat.ts、views/WorkbenchView.vue、AgentStatus.vue、MultiAgentStatus.vue、PlannerLoopStatus.vue；同步PRD/设计/部署/HANDOFF/ROADMAP及implementation-mcp。

- [ ] 先写失败测试：路由v2/v5三形态、P/E引用映射、来源显示、部分成功、刷新恢复、非法来源URL、API/上游错误；旧版本仍严格读取。
- [ ] 在frontend运行npm test确认新用例失败，再实现来源组件/类型分派与SSE处理；保持不新增显式学术模式。
- [ ] 验证工具状态不包含查询/摘要，论文卡显示版本/作者/日期/短摘录/摘要依据；按钮确认仍逐项HTTP且独立幂等。
- [ ] 在backend运行全量pytest，在frontend运行npm test和npm run build；检查四Server配置、协议集合、迁移head及文档链接/diff。
- [ ] 按实际结果更新implementation-mcp和交接。真实arXiv连通性/模型语义/浏览器端到端经后续授权分别记录，不拿替身成功声明真实质量。

## 阶段完成条件

本阶段所有任务转绿，四Server协议链路及旧路径回归通过，v1–v5恢复无执行，保留权限/预算/预览/幂等与部分成功；记录真实上游/模型未验范围。没有新增论文SQL库或全文解析，未授权的迁移/配置/提交操作不得随计划自动执行。
