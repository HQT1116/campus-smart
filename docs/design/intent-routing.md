# 意图识别与自动路由

服务入口 services/intent.py，模板/语义适配在 intent_matchers.py，会话焦点在 intent_context.py，资料目录在 intent_catalog.py。路由只提出能力选择，实际工具权限由专业 Agent 与执行层固定白名单决定。工作台只 POST 一次 chat/stream；独立 POST /intent/route 不创建运行、不执行 Agent。

## 意图与任务划分

| 意图 | 目标 Agent | 范围 |
| --- | --- | --- |
| general | general_agent | 普通知识、技术解释、写作和闲聊 |
| knowledge | knowledge_agent | 已发布公共知识库、已上传技术资料、制度流程的内容取证 |
| venue | venue_agent | 场馆、可用性、本人预约查询和预约预览 |
| billing | billing_agent | 本人账单查询、模拟账单预览 |
| academic（可选） | academic_agent | 外部 arXiv 发现、摘要阅读和比较 |

“查文档中的预约规定”是资料任务；“查我的预约”是业务查询。“查空闲并预约”是一个 venue 意图；“解释预约规则，再准备预约”是 knowledge+venue。礼貌词不增加 general；上传论文的内容属于 knowledge，外部找论文才是 academic。技术概念中的名词本身不能证明需要业务或外部搜索。

ACADEMIC_ENABLED 关闭时固定四类/route schema_version=1；开启后固定五类/version=2。服务端静态映射目标，不接受模型指定任意 Agent、工具、URL、身份或代码。

## 三路并行与故障降级

完成用户/会话归属校验后，对纯问候、感谢、告别整句匹配；命中为 prefilter/general，不调用分类模型。带业务请求的问候不能命中。“确认”“好的”“明天下午”不作为简单表达。

其它问题同时启动三路：

| 分支 | 内容与依赖 | 默认期限/权重 |
| --- | --- | --- |
| LLM | 多标签 JSON 分类，复用 LLM 配置 | 3.5秒 / 0.75 |
| semantic | 逐条完整意图例句 Embedding，取每类最大余弦相似度 | 2秒 / 0.15 |
| keyword | 当前匹配文本分句、否定和模板识别，无外部服务 | 收集截止前 / 0.10 |

总预算默认5秒。从归属/上下文读取开始计时，到截止只保留完成且通过 Schema 的结果，取消慢分支并等待清理，为融合保留少量余量。父取消传播。LLM 失败时语义与关键词按原比例重新归一；语义也不可用时只用关键词。任意分支故障/超时/非法输出从融合剔除，不自动重试该分支。

语义使用原始余弦，负值截0、上界1，不能加0.5平移抬高弱相关。最高相似度低于 INTENT_MIN_CONFIDENCE 时整个分支为未匹配，不占融合权重；关键词无命中返回 None。模板向量在进程内懒加载，不是知识库检索，也没有单独持久化意图向量库。

所有分支都不可用或未匹配时返回 source=fallback、route_type=multi_agent、全部当前目录目标，由聊天层交编排。有效分支均低于门槛，或任一有效分类明确 needs_clarification，返回正常澄清。fallback 不表示各领域真实都有独立任务，仍需 Planner 校验范围。

融合后按独立分数 >=0.70 选类，恰好一类 single_agent，多类 multi_agent。分数是开发信号，不是互斥概率，不要求类别总分=1，未正式校准。只对可用分支权重归一，不能归一类别分数破坏多标签。

## 明确资料请求保护

当关键词分支成功且分句识别到有效的知识库/上传资料引用或校园规定问题，knowledge 至少保留该分支分数，避免高权重 general 抹掉检索要求。无独立通用任务时压低 general；独立写作、其它业务分句保留。不推广到所有领域，也不覆盖显式澄清。

“我的知识库里面有说具体解决方案吗”“根据上传文档解释长期记忆”触发资料能力；“写一份文档”“什么是知识库”“不要检索，解释这个概念”不能仅凭孤立词强制搜索。资料中出现预约或论文主题，不自动新增 venue/academic。“查规则，再帮我预约”保留两个任务。

保护依赖关键词分支实际成功；失败不得伪造分类。无资料引用且上下文不足的概念问题仍由融合判断，目录提示不能保证任意标题相关问题都正确路由。

## 连续对话与资料目录

从授权 routing_history 取同会话最近最多8条 completed 消息，允许跨工作归档边界；失败、进行中和中断消息排除。three_level_v1 不读旧摘要；legacy 可在预算允许时加入摘要/完整轮次。不触发长期检索、压缩或索引维护。

routing_context 只对不超过160字符且带“这个/那些/继续/再详细”等信号的短追问保守继承焦点。明确换题、新写作、否定和业务请求优先；最近证据涉及多个文档时不强行选一个。焦点由最近用户文本和已保存资料来源/执行域形成，旧版及 v5 单/多任务投影均兼容。历史回答只用于指代，不作事实或写入授权。

LLM 输入原问题、有限原文、焦点及公开活动资料目录；语义/关键词读取带焦点的 matching_text。目录只有 enabled+active+ready 的 document_id/version_id/title，最多20项、约2400字符，15秒缓存；读取独立最多0.3秒，失败忽略。本地从仓储投影，MCP 从内部 catalog 获取。不会注入全文或做预检索；标题不能授权工具。

当前问题优先，在完整 JSON 包装后核算 INTENT_INPUT_MAX_TOKENS、聊天输入和模型窗口预算。先保留最近历史，最后尝试摘要/目录；必要输入超限为 INPUT_TOO_LONG，不截断当前问题或消息。

## API、状态与错误

POST /api/v1/intent/route 仅接受 conversation_id(UUID) 和 message（trim后非空，最多8000字符）；拒绝 history/user_id/target_agents。成功封装 data/error/request_id，返回 schema_version、route_type、intents、target_agents、scores、reason_code、clarification_question、source、elapsed_ms、context_version、execution_status=not_dispatched。

single 的意图/目标各一项；multi 至少两项且逐一匹配；clarification 两数组为空并带服务端固定问题。reason_code 为 simple_expression/single_intent/multiple_intents/ambiguous_intent/low_confidence；source 为 prefilter/llm/fusion/fallback。不输出自由推理。

独立接口无消息/ChatRun/草稿写入，不缓存跨用户决策，不需业务幂等键。context_version 仅诊断，不是执行授权。auto 接受后调用同一服务，路由摘要先落库再发 routing_result，不将 scores 或模型原始输出写入公开 metadata。

| 条件 | 结果 |
| --- | --- |
| INTENT_ENABLED=false | 503 INTENT_NOT_CONFIGURED |
| 参数/UUID/额外字段错误 | 400 VALIDATION_ERROR；预算超限 INPUT_TOO_LONG |
| 会话不存在或归属不符 | 404 CONVERSATION_NOT_FOUND，外部调用前拒绝 |
| 分支故障/非法 JSON/Schema/超时 | 剔除分支；全无结果 fallback |
| 归属/上下文读取超时 | INTENT_TIMEOUT；不能以降级绕过权限/存储错误 |
| 有效分类但歧义或全低分 | 200 clarification |
| 非开发环境未启用正式身份 | 401 AUTH_REQUIRED |

严格 JSON 拒绝重复键、非有限数、字符串冒充分数、未知类别、工具调用和截断。intent_branches 日志仅 matched/unmatched/安全错误类型，intent_route 记 ID、来源、领域、耗时和字节数；不记正文、提示词或原始响应。

## 验证与限制

核心测试为 test_intent_fusion、test_intent、test_intent_model、test_intent_api、test_intent_catalog 和 auto 集成。覆盖并行/慢分支、两路融合/关键词兜底/全无结果、弱语义过滤、资料保护反例、跨归档追问/换题、多文档焦点、目录失败、权限先行及只读副作用。

“设计agent，如何设计长期记忆”曾在分支故障/弱语义条件下误分多域；已取消相似度平移并补通用设计模板。历史日志没有全部分支分数，不能反推实际值。回归证明功能规则，不代表真实 Accuracy/Macro-F1、连续对话质量或 P95 达标。
