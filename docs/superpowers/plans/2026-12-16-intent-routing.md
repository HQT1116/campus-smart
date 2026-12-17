# Intent Routing Implementation Plan

> 历史计划提示（2026-12-17）：任务和授权文字属于当时阶段，不覆盖后续用户指令；状态见 [交接](../../HANDOFF.md)。M1/M2a已实现，本机库0006、当前配置已开启M2a且用户简单试用可用；三级记忆尚待详细设计。

> **For agentic workers:** Use superpowers:executing-plans in this session. 用户已确认方案并要求立即实现；保留当前工作区未提交改动，不启用子代理、不自动提交。

**Goal:** 提供只生成决策的 POST /api/v1/intent/route，区分单意图、多意图与澄清。

**Architecture:** 服务层读取有权限的有限上下文，纯简单表达用规则，其余调用一次可替换分类器。LLM 只提供四类独立分数和澄清标志，目标 Agent 由静态映射与确定性策略生成，不执行工具。

**Tech Stack:** 复用 FastAPI、Pydantic 2、SQLAlchemy、OpenAI 兼容客户端、pytest/httpx；无新依赖或迁移。

**Spec:** [已确认设计](../../design/intent-routing.md)，用户于 2026-12-16 批准全部推荐选项。

## Global Constraints

- 固定 general/knowledge/venue/billing 与对应 *_agent；single_agent/multi_agent/clarification。
- 单次分类、零工具调用、零自动重试；独立确认与业务幂等不变。
- INTENT_ENABLED=false、INTENT_TIMEOUT_SECONDS=5、INTENT_MIN_CONFIDENCE=0.70、INTENT_INPUT_MAX_TOKENS=6000；输出最多 256 tokens。
- 会话归属先于规则/外部请求；仅同会话摘要及最近最多 4 个 completed 完整轮次。
- 不新增消息/运行/草稿/预览/业务结果，不修改 .env，不接入聊天 auto。

## Task 1: 类型、决策与服务

**Files:** 新建 backend/app/schemas/intent.py、backend/app/adapters/intent.py、backend/app/services/intent.py、backend/tests/test_intent.py；修改 backend/app/core/config.py。

**Interfaces:** IntentRequest(conversation_id: UUID, message: str)；IntentClassification(scores: IntentScores, needs_clarification: bool)；IntentRoute 类型化响应；IntentClassifier.classify_intent(messages: list[dict[str,str]]) -> IntentClassification；IntentRoutingService(repo, classifier, settings).route(user: str, cid: str, text: str) -> IntentRoute。

- [x] 写参数化失败测试，四类单意图、跨域多意图、低分/歧义/门槛等值、输出映射一致性、非有限分数/额外字段、纯表达/混合业务。

```python
result = await service.route('demo-user', cid, '查我的预约和账单')
assert result.route_type == 'multi_agent'
assert result.target_agents == ['venue_agent', 'billing_agent']
assert result.execution_status == 'not_dispatched'
```

- [x] 在 backend 运行 D:/condaenv/campus-smart/python.exe -s -m pytest tests/test_intent.py -q，确认因功能缺失失败。
- [x] 实现严格 Schema、固定映射、门槛策略、整句规则、上下文裁剪、超时/取消和安全日志。完整提示与 JSON 封装计入 UTF-8 预算，优先当前问题、最近完整轮次、摘要；类型/协议失败为 INTENT_RESPONSE_INVALID。
- [x] 运行相同测试转绿；补权限在外部请求前、预算、上下文换题/追问、超时/取消、关闭开关/未配置模型/非法适配器输出的失败测试后实现。

## Task 2: 真实模型协议适配

**Files:** 修改 backend/app/adapters/llm.py；新建 backend/tests/test_intent_model.py。

**Interfaces:** OpenAIModel.classify_intent(messages) -> IntentClassification，满足 Task 1 的协议。

- [x] 使用现有 httpx.MockTransport 和 completion 测试帮助函数编写失败测试，验证真实客户端的解析、供应商错误、工具请求/截断/非法 JSON/重复键/非有限值/未知字段。

```python
with pytest.raises(AppError) as error:
    await model.classify_intent([{'role': 'user', 'content': 'query'}])
assert error.value.code == 'INTENT_RESPONSE_INVALID'
```

- [x] 运行 tests/test_intent_model.py 确认失败。
- [x] 使用现有非流式 chat.completions.create、max_tokens=256 与 model_errors；严格 JSON 解析和 Pydantic 校验，拒绝任何工具调用。无自动重试、不返回自由理由。
- [x] 运行 tests/test_intent_model.py tests/test_llm.py tests/test_tool_model.py，确认新旧协议通过。

## Task 3: HTTP 接入与状态边界

**Files:** 新建 backend/app/api/intent.py、backend/tests/test_intent_api.py；修改 backend/app/main.py、.env.example、docker-compose.yml。

**Interfaces:** POST /api/v1/intent/route，沿用 user_context、envelope；create_app 新增可选 intent_classifier 注入，默认复用模型客户端。

- [x] API 失败测试：200 决策、400 参数、401 身份、404 会话越权、503 依赖错误；用 SQL 实际统计确认无消息/运行/业务写入。

```python
response = await client.post('/api/v1/intent/route', json={'conversation_id': cid, 'message': '查账单'})
assert response.status_code == 200
assert response.json()['data']['target_agents'] == ['billing_agent']
```

- [x] 运行 tests/test_intent_api.py 确认当前端点缺失导致失败。
- [x] 实现薄路由和应用装配；输出也经 Schema 校验。模型只在应用结束关闭，不随请求关闭。配置样例及可选 Docker 路径同步四个 INTENT_* 变量。
- [x] API 测试转绿，增加模型 HTTP 替身端到端与已完成/失败历史读取测试；不修改用户现有业务库或 .env。

## Task 4: 回归与交付说明

**Files:** 更新 docs/design/intent-routing.md、docs/PRD.md、docs/ROADMAP.md、docs/HANDOFF.md、docs/README.md、docs/design/api-and-domain-model.md、README.md；新增 docs/implementation-intent-routing.md。

- [x] 运行后端全量：在 backend 执行 D:/condaenv/campus-smart/python.exe -s -m pytest -q；长时间命令后台轮询并保持进展沟通。
- [x] 在 frontend 执行 npm test、npm run build；新结果与历史数字分开记录。
- [x] 按 superpowers:verification-before-completion 复查差异、错误脱敏、无写副作用、请求/响应与文档一致性；运行 git diff --check。
- [x] 更新实施记录中的实际命令/结果/限制，不把替身分类结果当真实供应商质量验收；保持正式测评后置。
- [x] 所有改动留在工作区供用户审阅；不混入或提交已有改动。
