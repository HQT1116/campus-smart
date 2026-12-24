# MCP 基础与场馆账单实施计划

> 执行状态（2026-12-21）：用户已授权应用开发，代码已实现、默认关闭，当前进度以本表为准。未提交/部署，未启用子代理。完整证据及启用方式见 [实施记录](../../implementation-mcp.md)。

**Goal:** 建立可验证的MCP Client、四域注册契约、应用内网关及场馆/账单Server，保持业务确认与恢复。

**Architecture:** ToolExecutor委托ToolGateway；Server直接调用已有领域服务。审计仍由平台创建一次，Server预览与准确tool_call_id同事务关联。

**Tech Stack:** Python 3.11、官方mcp SDK、Pydantic、现有SQL/Redis及业务服务。

**Spec:** [MCP设计](../../design/mcp-tools.md)第2–8、10–11节；[总计划](2026-12-21-mcp-tools.md)全局约束全部适用。

## 实际交付与证据映射

| 任务 | 状态 | 实际证据 |
| --- | --- | --- |
| A1 依赖/静态契约 | 已实现 | mcp==1.30.0；test_mcp_contracts/config；pip check |
| A2 Client/发现 | 已实现 | test_mcp_client/loopback；独立会话、漂移隔离、有界协议 |
| A3 票据/授权/关联 | 已实现 | test_mcp_context/redis_live/business；准确tool_call_id、多条审计、丢响应 |
| A4 网关/业务Server | 已实现 | test_tool_gateway/mcp_business及旧业务回归；重复取消结算另1项通过 |
| A5 生命周期/交接 | 自动化完成 | test_mcp_bootstrap；后端842/前端59/构建；真实TCP期限/连续取消已覆盖，未部署 |

- [x] 本阶段代码与自动化回归完成，SDK/SQL/HTTP/SSE使用真实实现，上游和模型用替身。
- [x] 启动、配置、默认关闭、未迁移/未重启等边界写入实施记录。
- [ ] 真实arXiv/LLM语义质量、浏览器和新Linux镜像/四进程负载验收（本轮未执行）。

下面保留原计划的详细验收矩阵与示例；未勾选表示没有逐项按该示例/命令完成同名测试，不能用整套全测通过替代每一条断言。实际测试文件已按上表整合，部分原拟文件名未创建。它们是后续补强清单，不代表上述已实现模块尚未编码。

## 文件与接口基线

新增schemas/mcp.py、services/tool_registry.py、services/tool_gateway.py、adapters/mcp_client.py、adapters/mcp_context.py、mcp_servers/common.py、venue.py、billing.py、cli/mcp.py、bootstrap/mcp.py；业务服务继续使用services/business.py和workflow.py。

计划类型：GatewayCallContext包含已有ToolContext或RuntimeToolContext、可信agent_id/purpose、projection_mode、deadline、budget、action_reserved；ToolContract含server_id/name/input_type/output_type/effects/version/timeout/max_bytes；GatewayResult含data/tool_call_id/cache_status。McpClientAdapter负责discover(server_id)和call(server_id,name,args,ticket,deadline)，返回已解析协议响应；ToolGateway.invoke(context,request,emit,policy)返回GatewayResult。精确SDK构造封装在适配器中，平台不依赖SDK对象。

测试辅助文件backend/tests/mcp_helpers.py只构造独立官方Server/Client、临时SQL/Redis和活动聊天运行，不导入生产main.app。测试使用可控时间/上游计数器；命令均在backend目录运行。

## Task A1：依赖兼容与静态契约

**Files:** 修改backend/requirements.txt、backend/requirements-linux.lock.txt、backend/app/core/config.py、.env.example；新增backend/app/schemas/mcp.py、backend/app/services/tool_registry.py、backend/tests/test_mcp_contracts.py、backend/tests/test_mcp_config.py。

**Interfaces:** 产出ToolContract、GatewayCallContext和GatewayResult；静态清单预留九工具域映射，A仅注册六业务完整Schema，B/C按阶段补检索/论文类型，不导入尚未创建的Paper类型。

- [ ] 查询官方SDK发布/协议兼容和Python3.11依赖，在隔离环境验证与现有httpx/Pydantic/FastAPI共存；锁定同一发布版并记录理由，不改真实Conda依赖或.env。
- [ ] 写失败测试，断言九项清单域映射和六项当前可执行契约、confirm不在注册表、preview.effects=preview、伪造身份参数拒绝、关闭默认值及缺服务凭据错误。

```python
def test_preview_is_stateful_and_confirmation_is_not_registered():
    from app.services.tool_registry import contracts
    assert contracts['preview_bill'].server_id == 'billing'
    assert contracts['preview_bill'].effects == 'preview'
    assert 'confirm_bill' not in contracts
    assert 'confirm_reservation' not in contracts

def test_identity_cannot_be_model_arguments():
    import pytest
    from pydantic import ValidationError
    from app.schemas.tools import EmptyArguments
    with pytest.raises(ValidationError):
        EmptyArguments.model_validate({'user_id': 'someone_else'})
```

- [ ] 运行 -m pytest tests/test_mcp_contracts.py tests/test_mcp_config.py -q，确认新增能力缺失导致失败，保留失败证据。
- [ ] 实现严格类型与配置；新功能默认false，启用时按域验证凭据/URL，禁止用户参数改端点；保留原Schema。
- [ ] 同命令转绿，检查锁文件与配置默认值一致。

## Task A2：真实协议Client与发现准入

**Files:** 新增backend/app/adapters/mcp_client.py、backend/tests/mcp_helpers.py、backend/tests/test_mcp_client.py；修改tool_registry.py。

**Interfaces:** 消费A1契约；产出McpClientAdapter.discover/call/close及每调用隔离会话，网关的discover_allowed(server_id)返回本地校验后的可执行工具清单。协议端点/服务身份属于配置，invocation_ticket属于单次请求。

- [ ] 测试辅助启动回环临时端口的官方SDK Server，返回空参/有参/结构化成功/工具错误，记录initialize/tools/list/tools/call次数；不只mock内部函数。
- [ ] 写失败测试：未知远端工具不开放、关键Schema漂移拒绝、描述变化不误伤、错误通道不当成功、输出/输入消息过大、断线/超时/取消及会话关闭。

```python
async def test_remote_discovery_does_not_grant_capability(mcp_pair):
    # mcp_pair在mcp_helpers.py构造含额外confirm_bill的隔离官方Server。
    approved = await mcp_pair.gateway.discover_allowed('billing')
    assert set(approved) == {'list_bills', 'preview_bill'}
    assert mcp_pair.server.confirm_calls == 0
```

- [ ] 运行 -m pytest tests/test_mcp_client.py -q，确认失败，再实现适配器/规范化Schema准入与300秒发现缓存。
- [ ] 验证并发请求使用独立会话/调用头，Client不重试tools/call；重连只发现，不重发动作。
- [ ] 同命令转绿，关闭Server确认只影响该域，记录真实SDK协议版本和测试方式。

## Task A3：可信票据、资源授权与预览关联

**Files:** 新增backend/app/adapters/mcp_context.py、backend/app/mcp_servers/common.py、backend/tests/test_mcp_context.py；修改backend/app/schemas/tools.py、backend/app/services/workflow.py、backend/app/repositories/tools.py、backend/tests/test_business_tools.py。

**Interfaces:** McpInvocationStore.issue/claim/cancel以Redis原子操作维护issued→claimed；authorize_invocation(server_id,name,args,ticket)返回ValidatedInvocation。新可信上下文显式包含tool_call_id；私密票据不属于模型Schema。

- [ ] 写失败测试覆盖错域、过期、参数替换、重复领取、无服务身份、Redis失败、运行结束、任务/步骤不匹配和不同用户并发。使用隔离Redis适配测试，并另列真实Redis原子并发用例。

```python
async def test_ticket_can_be_claimed_only_once(invocation_store):
    import pytest
    from app.core.errors import AppError
    ticket = await invocation_store.issue_for_test(server='billing', name='list_bills', args={})
    await invocation_store.claim_for_test(ticket, server='billing', name='list_bills', args={})
    with pytest.raises(AppError) as error:
        await invocation_store.claim_for_test(ticket, server='billing', name='list_bills', args={})
    assert error.value.code == 'MCP_INVOCATION_REPLAY'
```

- [ ] 运行 -m pytest tests/test_mcp_context.py tests/test_business_tools.py -q，确认新测试失败。
- [ ] 实现45秒票据、持有者/参数/期限校验、最终SQL授权；initialize/list不消耗call票据，真实用户只从平台上下文进入。请求头不保存到日志。
- [ ] 将预览和准确tool_call_id的preview_committed关联放同事务，兼容旧路径；测试同run/step多条记录时不能串关联。
- [ ] 模拟SQL提交成功而响应丢失，断言只有一份预览和一条准确关联；运行上述测试转绿。

## Task A4：应用内网关与两业务Server

**Files:** 新增backend/app/services/tool_gateway.py、backend/app/bootstrap/mcp.py、backend/app/mcp_servers/venue.py、billing.py、backend/app/cli/mcp.py、backend/tests/test_mcp_business.py、backend/tests/test_tool_gateway.py；修改services/tools.py、agent.py、react_runtime.py、run_budget.py、main.py及repositories/tools.py。

**Interfaces:** Server直接调用BusinessQueryService/BusinessWorkflowService；Gateway.invoke产出旧工具result和原tool_start/tool_result。ToolExecutor.execute保留现有签名，按开关委托网关。

- [ ] 写失败测试：场馆四工具/账单两工具实际调用，旧/运行时金额投影一致、仅本人列表、参数/绑定错误不执行、审计失败不执行、缓存不代替授权、超时/取消结算。

```python
async def test_lost_preview_response_is_not_replayed(business_mcp):
    await business_mcp.prepare_with_dropped_response()
    restored = await business_mcp.restore_from_sql()
    assert restored['status'] == 'pending_confirmation'
    assert business_mcp.prepare_calls == 1
    assert await business_mcp.reservation_count() == 0
    assert await business_mcp.correlated_preview_count() == 1

async def test_one_action_has_one_budget_charge(business_mcp):
    await business_mcp.call('list_venues', {})
    assert business_mcp.budget.action_calls == 1
    assert len(await business_mcp.tool_audit_rows()) == 1
```

- [ ] 运行 -m pytest tests/test_mcp_business.py tests/test_tool_gateway.py -q确认失败。
- [ ] 实现无副作用领域工厂与两个独立入口，Server不导入main.py、不生成第二条平台工具审计。
- [ ] 将父动作/只读尝试/预览额度收敛到网关，action_reserved确保旧调用者迁移时不重复扣费；查询失败仅按原模式重试规则，prepare无重试。
- [ ] 验证server权限和SQL锁顺序、返回前归属、工具结果容量；Server失联不静默进程内回退，原HTTP确认独立可用。
- [ ] 上述测试及test_tools.py/test_tools_chat.py/test_business_tools.py/test_specialist_tools.py/test_multi_tools.py/test_react_runtime.py转绿。

## Task A5：阶段回归、生命周期与交接

**Files:** 修改README.md、docs/deployment.md、docs/troubleshooting.md、docs/HANDOFF.md、docs/ROADMAP.md；新增实际完成后才创建的docs/implementation-mcp.md；前端仅在工具安全错误/状态需要变化时调整现有测试。

- [ ] 增补真实协议API→网关→业务Server→SQL→SSE→GET恢复集成用例，含断线/审计结算失败和用户按钮确认幂等；GET计数器证明不重放。
- [ ] 验证关闭时释放会话/连接，独立CLI只启动指定领域；MCP关闭时原六工具路径可用。
- [ ] 在backend运行全量pytest，在frontend运行npm test和npm run build；保存命令、结果、跳过和限制。
- [ ] 写已实际验证的安装/启动/凭据/端点/关闭步骤，不将后续知识库与学术能力标记完成。阶段状态更新为实际结果。

## 后续依赖

阶段B复用A1契约、A2Client、A3票据、A4网关。阶段C复用同一网关与身份体系，不另造调用执行器。任何结构/API偏离设计先同步文档；本计划不要求自动提交、迁移业务库或开启真实配置。
