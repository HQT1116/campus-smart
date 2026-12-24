# 知识库 MCP 接入实施计划

> 执行状态（2026-12-21）：用户已授权应用开发，代码已实现、默认关闭，当前进度以本表为准。未提交/部署，未启用子代理。完整证据及启用方式见 [实施记录](../../implementation-mcp.md)。

**Goal:** 让所有在线公共检索通过knowledge_server执行，保持证据、改写、原文读取与历史恢复。

**Architecture:** 复用RagService，knowledge_server独占公共Chroma/重排；后端注入RemoteRagService而非再创建公共索引实例。模型预算、最终证据装配和SSE仍由平台控制。

**Tech Stack:** 阶段A的官方MCP/网关/票据、现有RAG和SQL、Pydantic、Vue来源组件。

**Spec:** [MCP设计](../../design/mcp-tools.md)第2、4–11节；[RAG设计](../../design/rag.md)现有检索及引用契约；[总计划](2026-12-21-mcp-tools.md)全局约束。

## 实际交付与证据映射

| 任务 | 状态 | 实际证据 |
| --- | --- | --- |
| B1 类型/独立Server | 已实现 | test_mcp_knowledge；严格来源正文/哈希，错误通道 |
| B2 远程接入/改写 | 已实现 | test_mcp_rag_chat四路径×三结果12组合；改写必须父预算 |
| B3 原文/生命周期 | 已实现 | test_mcp_knowledge_lifecycle/bootstrap；原文不重检；失败释放已构造资源 |
| B4 来源/回归 | 自动化完成 | SQL/SSE/GET零重放、部分失败保留预览；后端842/前端59/构建 |

- [x] 本阶段代码与自动化回归完成，SDK/SQL/HTTP/SSE使用真实实现，上游和模型用替身。
- [x] 启动、配置、默认关闭、未迁移/未重启等边界写入实施记录。
- [ ] 真实arXiv/LLM语义质量、浏览器和新Linux镜像/四进程负载验收（本轮未执行）。

下面保留原计划的详细验收矩阵与示例；未勾选表示没有逐项按该示例/命令完成同名测试，不能用整套全测通过替代每一条断言。实际测试文件已按上表整合，部分原拟文件名未创建。它们是后续补强清单，不代表上述已实现模块尚未编码。

## 文件与接口

新增backend/app/mcp_servers/knowledge.py、backend/app/adapters/remote_rag.py、backend/app/bootstrap/rag.py、backend/tests/test_mcp_knowledge.py、test_remote_rag.py；修改schemas/mcp.py、services/tool_registry.py、services/tool_gateway.py、main.py、services/react_runtime.py、api/knowledge.py。保留services/rag.py领域流程，不在Server复制Dense/BM25/RRF/重排实现。

RemoteRagService.retrieve(query,context_budget=None,*,history=None)返回当前调用者所需的已验证dict；source(chunk_id)返回原公共片段视图。网关的knowledge_search仍是单一模型工具；history/用户上下文从可信票据传入，不放模型Schema。原source读取经专用内部HTTP接口，不注册成第十个模型工具。

测试辅助backend/tests/mcp_helpers.py增加knowledge_mcp：临时SQL/Chroma或可控向量替身、官方MCP端、Embedding/重排/模型请求计数器和histories_seen；remote_rag指向该端，restore_history只调用应用GET。

## Task B1：知识库类型与独立Server

**Files:** 新增knowledge.py、bootstrap/rag.py、test_mcp_knowledge.py；修改schemas/mcp.py、tool_registry.py。

**Interfaces:** KnowledgeSearchArgs、KnowledgeSearchResult及create_knowledge_server，消费阶段A的ValidatedInvocation；Server调用现有RagService.retrieve。

- [ ] 写失败测试：正常证据/无证据/澄清/降级，源与正文版本/哈希匹配，非法query/预算、假票据/终态run、Embedding/SQL/索引失败。

```python
async def test_knowledge_payload_contains_actual_evidence(knowledge_mcp):
    result = await knowledge_mcp.call('knowledge_search', {'query': '体育馆规则'})
    assert result['status'] == 'matched'
    items = {item['id']: item for item in result['items']}
    for source in result['sources']:
        item = items[source['chunk_id']]
        assert item['content']
        assert item['content_hash'] == source['content_hash']
        assert item['version_id'] == source['version_id']
```

- [ ] 运行 -m pytest tests/test_mcp_knowledge.py -q确认新测试失败。
- [ ] 实现独立领域工厂/Server；选择有界真实证据后再序列化，sources与items一一匹配，知识data≤32768且完整协议≤65536。
- [ ] 最终模型预算仍按原RAG装配，不静默截JSON/来源；协议容量失败和no_evidence分别断言，运行测试转绿。

## Task B2：远程RAG兼容与改写额度

**Files:** 新增adapters/remote_rag.py、test_remote_rag.py；修改main.py、services/react_runtime.py、services/chat.py、services/agents/knowledge.py、services/tool_gateway.py、services/run_budget.py。

**Interfaces:** 注入与旧rag接口兼容的RemoteRagService，消费GatewayCallContext；预占改写模型请求一次，通过票据授权Server使用。

- [ ] 写失败测试：显式knowledge、单目标、M1和M2a均经MCP；工作快照有限投影可用于改写，无长期记忆/完整提示词；改写一次父模型额度，检索一次父动作，不重复扣费。

```python
async def test_remote_rewrite_uses_parent_budget_once(knowledge_mcp):
    await knowledge_mcp.retrieve_with_history()
    assert knowledge_mcp.budget.action_calls == 1
    assert knowledge_mcp.budget.llm_calls == 1
    assert knowledge_mcp.rewrite_calls == 1
    assert len(knowledge_mcp.histories_seen[0]) <= 8

async def test_history_get_never_retrieves_again(knowledge_mcp):
    await knowledge_mcp.complete_chat()
    before = knowledge_mcp.retrieval_calls
    await knowledge_mcp.restore_history()
    assert knowledge_mcp.retrieval_calls == before
```

- [ ] 运行 -m pytest tests/test_remote_rag.py tests/test_mcp_knowledge.py -q确认失败。
- [ ] 接入RemoteRagService，旧显式/单目标检索在没有父多任务budget时仍检查运行期限和本路径额度；M2a已有预占标志移交网关。
- [ ] history按8条/4000字节投影，仅票据中保存；父额度不足禁止远端改写，无history不调用改写模型；改写失败沿原规则降级，不能额外模型重试。
- [ ] 单工具状态按路径兼容：显式/旧单目标保留retrieval_result，M2a保留原步骤/证据，SQL可记录knowledge_search审计但不重复广播与旧协议不兼容事件。
- [ ] 上述测试及test_rag.py/test_rag_chat.py/test_specialist_answers.py/test_react_runtime.py转绿。

## Task B3：原文代理、实例所有权与关闭

**Files:** 修改api/knowledge.py、main.py、mcp_servers/knowledge.py、bootstrap/rag.py、cli/mcp.py；新增backend/tests/test_mcp_knowledge_lifecycle.py。

**Interfaces:** source_read专用票据与POST内部chunks/read；RemoteRagService.source不触发检索，不是模型工具。

- [ ] 写失败测试：MCP启用后后端公共vector/reranker构造次数为0，knowledge_server为1；私人记忆实例未被错误关闭。MCP关闭时原路径保持。
- [ ] 测试现有GET /knowledge/chunks/{id}的登录环境限制、未知/禁用版本、正确原文及Server失败映射；内部接口无凭据/过期票据/错误operation失败。
- [ ] 运行 -m pytest tests/test_mcp_knowledge_lifecycle.py -q确认失败，再实现无重复加载的装配和内部代理。
- [ ] 验证启动失败只标记knowledge不可用、关闭释放公共模型/索引；维护CLI不与运行Server竞争同目录。
- [ ] 加入source代理不调用Embedding/改写/重检的计数断言，测试转绿。

## Task B4：来源回归与阶段交付

**Files:** 按需要修改frontend/tests的来源/API错误用例；同步docs/deployment.md、docs/troubleshooting.md、docs/implementation-mcp.md、HANDOFF/ROADMAP。

- [ ] 协议集成覆盖真实SDK→检索服务→来源SSE→SQL→GET快照，模拟版本变化/断线/输出限额，历史来源仍指原版，不重新检索。
- [ ] 验证前端既有KnowledgeSources和原文错误显示，确认MCP错误未泄露路径、查询或票据。
- [ ] 在backend运行全量pytest；在frontend运行npm test和npm run build，记录实际结果。
- [ ] 更新启动顺序：公共目录只由knowledge_server占用；写清回退需关闭开关并重新装配，运行中故障不会自动双写/重检。未执行的真实模型/浏览器质量单列。
