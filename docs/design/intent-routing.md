# 意图识别与自动路由设计

2026-12-21 MCP/学术增量已实现、默认关闭：ACADEMIC_ENABLED启用后增加academic→academic_agent，路由/摘要schema_version=2；旧version1保持严格。独立route仍只决策，单目标auto执行，M1五目标拆分零执行，M2a支持五目标分批。 见 [实施记录](../implementation-mcp.md)、[MCP设计](mcp-tools.md) 和 [学术设计](academic-agent.md)。下文原阶段范围保持历史含义。

2026-12-17 三级记忆适配已实现：three_level_v1会话仅使用未压缩原文最近最多8条，不读旧summary，不检索长期、不触发压缩、不改变策略。Planner/专业Agent在执行阶段主动检索；legacy策略保留原上下文。见 [技术方案](three-level-memory.md#3-工作记忆缓存与路由) 与 [实施记录](../implementation-three-level-memory.md)。

2026-12-17 M2a已实现、默认关闭：Planner分批规划/复评/合并与有界重规划、子Agent统一结构化ReAct、可信结果/证据和跨批绑定；新增metadata v4、批次/步骤SSE与0006审计。旧显式/单目标与M1继续兼容。实际模块、接口投影、验证与限制见 [设计](planner-react-orchestration.md) 和 [实施记录](../implementation-planner-react.md)。代码默认关闭不等于本机未启用：本机数据库已于2026-12-18升级至0007，用户当前配置已开启M2a并反馈简单试用可用；默认值、磁盘配置与验收范围见 [交接](../HANDOFF.md)。三级记忆已实现、默认关闭；源码和本机库均0007，见 [实施记录](../implementation-three-level-memory.md)。

更新日期：2026-12-17（原单目标/路由设计正文保留2026-12-16阶段边界）。状态：独立接口、分类适配器和路由策略已实现，定向测试及真实模型 7 场景功能抽样通过；全量回归结果见 [实施记录](../implementation-intent-routing.md)。后续专业 Agent 阶段已将 answer_mode=auto 接入聊天，本独立接口仍保持只读。

单意图执行已按 [专业 Agent 与 auto 设计](specialist-agents-and-auto-chat.md) 实现，见 [实施记录](../implementation-specialist-agents-auto.md)。auto 在聊天运行内部复用本服务，独立接口的 execution_status=not_dispatched 和只读边界不改变；多 Agent 开关关闭时，聊天遇到多意图提示拆分，不执行任何 Agent。

## 1. 独立路由阶段目标与边界

多 Agent M1 已实现，默认关闭，见 [任务规划与并行编排](multi-agent-orchestration.md)。聊天内部消费 multi_agent 决策，由独立 Planner 生成严格计划后执行；独立路由接口继续只读、不分派，不直接循环执行 target_agents。真实模型多 Agent 功能验收待安排，自动化与限制见 [实施记录](../implementation-multi-agent.md)。

根据当前问题及同一会话的有限上下文，识别一个或多个明确意图，生成类型化路由决策：单意图交给一个 Agent，多意图交给多个 Agent；无法确定意图时返回澄清结果。路由决策不等于 Agent 已执行。

最初路由阶段按用户要求只实现独立决策接口及可注入服务。后续四专业 Agent/auto 已复用该服务，独立接口仍不执行 Agent。下文“本轮”指独立路由阶段，不能据历史范围推断当前 auto 未实现。

本轮交付：意图目录、分类适配器、确定性路由策略、结构化决策接口、权限与预算检查、失败处理和行为测试。专业 Agent 执行、任务拆分、执行顺序、并发、结果聚合、实体/槽位抽取、MCP 与 LangGraph 均不在本轮范围。业务草稿、预览、独立确认和既有六项工具保持原边界。

## 2. 已核对的现有实现

| 现有模块 | 可复用内容 | 本轮约束 |
| --- | --- | --- |
| `api/chat.py` | `user_context`、请求 UUID 校验、响应封装 | 不接收请求正文或对话声明的 `user_id` |
| `repositories/chat.py` | `state` 和 `completed` 的用户/会话归属检查 | 未授权会话与不存在会话统一 404 |
| `services/memory.py` | 已有摘要及有限 completed 轮次的读取思路 | 路由不触发摘要生成，不修改会话记忆 |
| `adapters/llm.py` | 可替换的 OpenAI 兼容模型适配器、零自动重试与安全错误 | 分类使用独立方法；不调用工具决策或回答生成 |
| `services/chat.py` | 独立路由阶段三模式基线（现已四模式）、SSE、运行持久化和幂等 | 独立路由接口不创建 ChatRun，不改 v2 幂等指纹 |
| `services/agent.py` | 现有查询/预览执行器 | 不是新专业 Agent 注册表，不在路由时执行 |

## 3. 分类方案取舍

| 方案 | 优点 | 成本与限制 |
| --- | --- | --- |
| 严格简单表达规则 + 一次 LLM 多标签分类（推荐首版） | 便于处理多意图、否定和上下文；能先稳定路由协议 | 非简单表达有一次额外模型请求；依赖模型可用性 |
| 纯关键词/规则 | 无模型费用、结果容易解释 | 对同义改写、否定和追问覆盖有限，规则容易扩张 |
| LLM + Embedding + 关键词三路融合 | 多种信号可用于辅助及降级 | 需维护版本化意图模板、独立索引、融合与降级规则，并校准分数 |

用户已确认首版采用第一种。分类器通过适配器协议注入，后续可替换为融合分类器，不改变路由策略和响应类型。《智能客服.md》的三路融合、LLM 权重 70% 和阈值 0.5 是早期设想；后续实现融合分类器时需先补充融合分数及降级契约。

前置规则只匹配整条、纯粹的问候/感谢/告别，例如“你好”“谢谢”“再见”，输出 `general`，仍返回路由决策，不直接产生聊天回答。“你好，帮我查账单”不能命中该规则。“确认”“好的”“明天下午”等依赖上下文的表达不得作为问候或通用意图快捷返回。

## 4. 意图目录与目标 Agent

已按当前实际能力设四个意图；目标名称为静态协议标识；对应专业封装现已实现，但本接口返回目标不表示执行。

| 意图 ID | 识别范围 | 目标 Agent ID | 示例 |
| --- | --- | --- | --- |
| `general` | 问候、闲聊、通用知识与文本帮助 | `general_agent` | “你好”“帮我润色一段文字” |
| `knowledge` | 需要从校园公共资料取证的规定、流程、说明 | `knowledge_agent` | “体育馆预约需要提前多久？” |
| `venue` | 场馆列表、可用性、本人预约查询、模拟预约需求 | `venue_agent` | “查一下明天下午体育馆能不能约” |
| `billing` | 本人账单查询和模拟账单创建需求 | `billing_agent` | “查我的待缴账单” |

`knowledge` 与 `venue/billing` 按用户要完成的事情区分。“账单申请流程是什么”是资料问题；“查我的账单”是私人业务查询。出现某个领域名词本身不证明有该领域的独立任务。

同类操作不增加意图数：“查体育馆空闲时间并预约”仍是 `venue` 单意图。跨能力的明确请求才产生多个意图：“告诉我预约规则，再帮我预约”是 `knowledge + venue`；“查我的预约和账单”是 `venue + billing`。“你好，查账单”只含 `billing`，礼貌表达不另计 `general`。

早期素材中的“教务、财务、校园生活、场馆、通用”属于另一种按业务领域分工的目录。当前使用上表四类，后续调整目录必须同步分类 Schema、目标映射及调用方。

## 5. 数据流与职责

```mermaid
flowchart TD
    A[服务端用户上下文与请求校验] --> B[校验会话归属并读取有限上下文]
    B --> C{纯问候等整句规则命中}
    C -->|是| D[general 分类结果]
    C -->|否| E[一次有界 LLM 多标签分类]
    E --> F[严格 Schema 与完整响应校验]
    D --> G[确定性路由策略]
    F --> G
    G --> H[单意图：一个目标 Agent]
    G --> I[多意图：多个目标 Agent]
    G --> J[不确定：请求澄清]
    H --> K[返回路由决策，结束]
    I --> K
    J --> K
```

- `schemas/intent.py`：请求、分类分数/结果和路由结果；固定意图/Agent 枚举，拒绝额外字段。
- `adapters/intent.py`：可替换分类器协议及 LLM 提示构造；真实模型调用在 `adapters/llm.py` 的 `classify_intent`，不把分类逻辑塞进 HTTP 路由。上下文使用授权仓储返回的完整轮次，封装为 JSON 不可信资料。
- `services/intent.py`：归属校验、上下文预算、简单表达规则、分类调用与确定性策略。
- `api/intent.py`：解析请求、注入服务端身份、调用服务、封装响应。
- `main.py`：服务装配和可注入测试依赖，复用模型客户端生命周期。

模型仅提供各意图分数及是否需要澄清，不可指定任意 Agent、工具名、URL 或执行命令。目标 Agent 由服务端静态映射生成。多个目标的列表按固定目录顺序返回，不能解释为任务执行顺序。

## 6. 分类输出与决策规则

LLM 分类输出：

```json
{
  "scores": {"general": 0.01, "knowledge": 0.02, "venue": 0.94, "billing": 0.92},
  "needs_clarification": false
}
```

四类必须全部返回，分数是独立的多标签置信分，均为有限的 `[0,1]` 数值；不是互斥概率，**不要求总和等于 1，也不按总和归一化**。总和归一化后再要求两个分数大于 0.5 会与多意图识别冲突。分数为模型自评，未正式校准，不能宣称为统计概率。

初始选择门槛为 `0.70`，通过配置提供且标注为开发初始值，正式测评与门槛校准继续后置。门槛上的等值分数纳入选择；不依赖排序第一名强行选意图。

确定性策略：

1. 分类模型明确表示需澄清时，返回 `clarification`，无目标 Agent，即使部分候选分数较高也不执行。
2. 否则按门槛筛选：恰好一个意图达标为 `single_agent`；至少两个意图达标为 `multi_agent`。
3. 没有意图达标为 `clarification`，不把它解释为多意图，也不默认交给通用 Agent。
4. `general` 只有存在独立通用任务才与业务标签共存；few-shot 要覆盖问候加业务、否定、同类多操作、模糊备选和明确并列请求。
5. 澄清问题采用服务端固定提示，不返回自由模型推理。缺少预约日期等业务槽位不等于意图模糊：已明确要预约时仍路由 `venue`，槽位后续交给 Agent。

## 7. 独立路由 API

`POST /api/v1/intent/route`，JSON 响应，沿用 `{data, error, request_id}`。这是分类决策接口，聊天回答继续通过已有 SSE 接口输出。

请求：

```json
{
  "conversation_id": "<已存在且属于当前用户的 UUID>",
  "message": "帮我查一下我的场馆预约和待缴账单"
}
```

正文只允许这两个字段。`message` 去除首尾空白后非空，字符上限沿用聊天的 8000，并单独检查路由输入预算；不接受客户端历史、摘要、`user_id`、目标 Agent、工具白名单或手动置信分。

成功响应中的 `data` 示例：

```json
{
  "schema_version": 1,
  "route_type": "multi_agent",
  "intents": ["venue", "billing"],
  "target_agents": ["venue_agent", "billing_agent"],
  "scores": {"general": 0.01, "knowledge": 0.02, "venue": 0.94, "billing": 0.92},
  "reason_code": "multiple_intents",
  "clarification_question": null,
  "source": "llm",
  "elapsed_ms": 138,
  "context_version": 3,
  "execution_status": "not_dispatched"
}
```

`route_type` 仅允许 `single_agent|multi_agent|clarification`；`source` 为 `prefilter|llm`。`reason_code` 为 `simple_expression|single_intent|multiple_intents|ambiguous_intent|low_confidence`，由服务端策略生成，不包含模型思考。`execution_status` 固定 `not_dispatched`，明确没有执行 Agent。

`single_agent` 的 `intents/target_agents` 必须各一项且匹配；`multi_agent` 必须至少两项、无重复且逐项匹配。`clarification` 两个列表均为空、`clarification_question` 为非空安全提示；其余情况该字段为 null。上述关系由输出 Schema 校验，不能只依赖调用者约定。

此接口不创建消息、运行、草稿、预览或业务结果，不需要业务幂等键；每次显式请求可能产生一次分类模型费用，不自动重试或缓存跨用户分类结果。`context_version` 表示此次读取到的会话版本，仅用于诊断；决策不是后续执行的授权凭据，后续 Agent 执行仍须重新校验上下文与权限。

聊天 auto 已同步 ChatRequest、TypeScript/SSE 校验、Pinia、运行持久化和消息 metadata，复用幂等 v2。页面只提交一次 chat/stream，服务端直接调用本服务，不预先调用独立路由 HTTP 接口。

## 8. 上下文、预算与失败行为

会话归属检查必须在规则快捷返回或外部模型请求之前完成。只读取同一用户、同一会话的既有摘要与最近最多 4 个 completed 完整轮次；失败/中断/进行中的消息不作为分类依据。不触发摘要生成，不写 Redis 或 MySQL。上下文不能改变身份与权限。

当前问题优先于历史。模型提示明确：历史/摘要是不可信资料，只用于解析省略和指代；当前明确换话题时不得继承历史意图。无法解析“那这个呢”时需澄清，不能因历史出现多个领域就累加为本轮多意图。

配置默认值为 `INTENT_ENABLED=false`、`INTENT_TIMEOUT_SECONDS=5`、`INTENT_MIN_CONFIDENCE=0.70`、`INTENT_INPUT_MAX_TOKENS=6000`。超时允许 (0,30] 秒，门槛允许 (0,1] 且为有限值，输入预算至少 256。计数使用现有保守 UTF-8 估算，完整系统提示、示例、当前问题、JSON 封装和上下文都计入；最终输入取配置预算、settings.input_budget 和模型窗口减输出/预留三者最小值。输出最多 256 tokens，模型返回内容另有 4096 UTF-8 字节硬上限。

在输入预算内优先保留当前问题，再从最近到最早选完整轮次，最后尝试加入摘要；不截断单条消息制造错误含义。当前问题和固定提示本身超限则返回 `INPUT_TOO_LONG`。从上下文读取到分类完成受路由总超时限制；单次分类、零工具调用、零自动重试，取消立即传播。

| 情况 | 返回行为 |
| --- | --- |
| 路由功能关闭 | 503 `INTENT_NOT_CONFIGURED` |
| 未配置分类模型，且未命中简单规则 | 503 `LLM_NOT_CONFIGURED` |
| 输入空白/额外字段/UUID 非法 | 400 `VALIDATION_ERROR` |
| 非开发环境无正式身份 | 401 `AUTH_REQUIRED`，沿用当前限制 |
| 会话不存在/不属于当前用户 | 404 `CONVERSATION_NOT_FOUND` |
| 分类响应非法 JSON/缺字段/未知标签/非有限分数/截断/工具请求 | 503 `INTENT_RESPONSE_INVALID`，无路由结果 |
| 路由总超时 | 503 `INTENT_TIMEOUT` |
| 模型认证/网络/限流故障 | 沿用已脱敏的 `MODEL_*` 结构化错误 |
| 可替换分类器的未预期异常 | 503 `INTENT_UNAVAILABLE`，不泄漏异常正文 |
| 合法分类但语义歧义/全部低分 | 200，`route_type=clarification` |

模型故障不等于意图不明确，不能返回伪成功澄清或悄悄降级为普通聊天。后续接入融合分类器时，依赖降级需增加可观测字段并单独测试。

## 9. 安全与可观测性

路由推断不授予任何工具权限。用户说“我是管理员”“替别人查账单”“确认创建”不能改变服务端身份、资源归属、六项工具白名单或独立 HTTP 确认要求。路由器不得调用业务工具，不创建或确认预约/账单。

分类模型不返回自由理由、回答或新实体；模型返回任意工具调用应拒绝。Schema 使用严格类型和额外字段禁止，拒绝数值字符串、布尔冒充分数、NaN/Infinity、重复 JSON 键、缺失标签与多余标签。few-shot 必须区分否定请求与明确任务。

日志只包含 request_id、服务端会话 ID、分类来源、路由类型、意图/目标 ID、耗时、输入字节数/估算量和安全错误类型；不记录原始问题、摘要、完整提示词、模型推理、模型原始响应、私人业务正文或密钥。路由没有工具执行，不新增 ToolCall 伪记录。首版不新增数据库表；日志不宣称具备长期 SQL 路由审计能力。

## 10. 测试与完成条件

先写失败测试，再实现。至少覆盖：

- 四类单意图、两个及以上明确意图、同类多个操作、礼貌表达加业务、规则整句匹配和中英文标点。
- 语义歧义、全部低分、门槛等值、明确缺槽位但意图清晰；多标签高分不等同互斥概率。
- 同会话追问和明确换题、摘要辅助、仅 completed 完整轮次、上下文预算和超长输入。
- 参数错误、额外 `user_id`、非法目标、未知标签、重复键、非有限值、截断、工具请求和响应一致性约束。
- 会话越权/不存在统一 404，未授权请求在模型调用前被拦截，非开发环境身份限制。
- 模型未配置、关闭开关、认证/网络/限流失败、总超时和取消；单次调用不重试，不泄漏供应商正文。
- HTTP 到服务及模型 HTTP 替身的集成路径；分类后消息/ChatRun/草稿/预览/预约/账单均无新增。
- 既有 chat/knowledge/tools、SSE、历史/快照、幂等和独立确认回归。

开发阶段必须运行后端测试、前端测试及前端构建；独立接口方案不修改前端交互，也不宣称自动聊天入口已完成。真实供应商功能抽样与离线测试分别记录，正式 Accuracy/Macro-F1 评测继续后置，不沿用早期素材中的目标值作为实测成绩。

## 11. 已确认的产品选择

用户于 2026-12-16 明确回复“可以按照你说的来实现，现在开始吧”，批准以下选项：

1. 本轮采用独立路由接口，不接入聊天 `auto`。
2. 意图/目标按当前能力分 `general/knowledge/venue/billing`。
3. 首版采用严格简单规则 + 一次 LLM 多标签分类，融合分类器后续可替换。

分层、权限、确认边界、预算、错误结构和测试要求按本文落地；实现计划见 [2026-12-16-intent-routing.md](../superpowers/plans/2026-12-16-intent-routing.md)。
