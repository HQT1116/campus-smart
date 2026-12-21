# 三级记忆实现与技术方案核查

核查日期：2026-12-18，Asia/Shanghai。依据 [技术方案](design/three-level-memory.md)、[开发计划](superpowers/plans/2026-12-17-three-level-memory.md)、AGENTS.md 和用户最终要求。检查代码、Schema、数据库与真实私人 Chroma；本轮未修改真实 .env、重启后端、调用付费 LLM/Embedding、手动执行生产压缩或修改现有业务数据。

## 结论与本机存储证据

情景记忆已经在本机成功存储。只读复核得到 **3 批 committed、3 条 active episodic、0 条 preference**；工作归档游标依次为 **0→5→10→15**。第一批第 3 次尝试成功，之后两批各 1 次；此前的摘要提取失败是历史状态，不能再描述为始终没有生成记忆。没有偏好记录符合“允许为空”，但不证明模型偏好提取质量已验收。

逐条检查三条实际记录：

| 检查 | 结果 |
| --- | --- |
| 私人 Chroma document 与 SQL text 一致 | 3/3 |
| SQL 正文哈希、Chroma 元数据版本/hash/profile 一致 | 3/3 |
| 向量为当前配置的 1024 维 | 3/3 |
| 来源数为严格最早 5 条 | 3/3；压缩批次游标连续推进 |
| 使用已存向量查询并经过 SQL 归属/状态/版本回源 | 3/3 返回对应记录 |
| 本机 GET /api/v1/memories?kind=episodic | HTTP 200，当前演示用户可见 3 条 |

情景记忆保存在 `.data/memory/chroma` 的私人集合和 MySQL 中，**不进入校园公共资料知识库**。公共校园事实的 RAG 索引与私人经历是两种数据范围。检查没有在日志或文档输出实际摘要正文、用户标识、来源 ID 或连接密钥。

使用已存向量进行查询证明索引完整性与回源链路可用，不等同于自然语言检索质量或真实模型主动回忆验收。实际审计仍只有 10 条 MEMORY_RECALL_UNAVAILABLE 的 deferred 记录，尚无本机真实模型搜索成功证据。

## 需求与实现对照

| 约定 | 实现与证据 | 判定 |
| --- | --- | --- |
| 未压缩 completed 消息 >=15，严格取最早 5 条 | ChatRepository 成功终态同事务创建任务；MemoryRepository 固定来源 ID/hash，允许奇数边界；实际三批各 5 条 | 一致 |
| LLM 摘要入库后原文退出工作记忆 | staged→向量核验→indexed→SQL 激活并推进游标；MySQL 原聊天保留 | 一致；本次加强正文核验 |
| 正常压缩后工作原文约 10–15 条 | 16→11、15→10；每请求最多一批，失败或积压可暂时超过 15，模型请求仍独立受预算限制 | 有明确例外，不是任何时刻的硬上限 |
| 自动画像无需询问，允许为空，相同值不重复写 | 模型提示允许空列表；服务端来源/值域/置信度校验、规范化去重，已有相同值不建新版本、不做偏好 Embedding | 一致，已有回归覆盖 |
| Planner/专业 Agent 初始只见工作原文，主动检索长期 | PreparedMemory 不含长期正文；各消费者独立 RecallController 或 typed memory_search；无关键词强制检索 | 一致；长历史决策预算缺陷已修 |
| 私人数据隔离 | Chroma owner/profile 过滤，SQL 当前身份/状态/版本/revision 回源；不进入业务证据/参数绑定 | 一致，越权/删除回归覆盖 |
| 用户可查看与管理 | GET 列表/详情、偏好 PATCH、DELETE；服务端身份、版本和幂等键；右侧管理面板 | 一致；窄屏隐藏右栏是现有布局限制 |
| env 消息窗口与归档阈值 | MEMORY_MAX_MESSAGES 可调；COMPACTION_TRIGGER/BATCH 虽有环境字段，Schema 当前固定 15/5；旧 SUMMARY_* 仅 legacy_v1 | 文档已明确，未擅自改成任意可配置值 |

## 发现并修正的问题

1. **长工作历史导致主动检索决策直接降级。** 旧 MemoryRecallModel 把全部快照历史加上系统规则和 Schema 后直接检查容量，不裁剪可选旧历史；RecallController 又把异常统一吞成 MEMORY_RECALL_UNAVAILABLE。本机只读取出 13 条工作消息离线组装，同一测试问题得到 **9290 >8192**，供应商尚未调用就失败。修复后仅在请求副本移除最旧单条历史，9 条进入请求，容量 **8102 <=8192**；冻结快照仍为 13 条，归档游标不变。
2. **检索错误失去具体原因，与设计错误边界不符。** 现在保留结构化依赖码，分别记录截断、JSON、Schema、容量等安全分类；必需内容超预算及 401/403/404 权限/资源错误继续抛出，其他记忆依赖故障可降级，未知错误才用通用码。不保存供应商异常原文或模型内容。历史 10 条通用码无法反向确定原因，不能宣称均由容量触发。
3. **索引写后核验未比较 documents。** 旧核验只对元数据和向量，真实 Chroma 中正文缺失/被破坏时仍可错误地推进归档。补充逐字比较待提交 SQL 正文；真实 Chroma 故障测试证明现在保留全部 16 条原文，修复索引后复用草稿成功提交，工作原文变为 11 条。
4. **内部记忆标识可能误删当前输入。** attach_recall 清除旧 observation 时按文本前缀判断，当前问题恰好以同样前缀开头也会消失。现在保护当前问题边界；有/无召回结果均验证当前原文恰好保留一次。
5. **旧文档的当前状态与新方案冲突。** chat-and-memory.md 仍称跨会话/画像未实现、画像需要确认、情景库后续开发，且旧 12 条/完整轮次规则容易与新 15/5 混淆；已明确新旧策略范围。三级记忆方案的单 Agent observation 位置修正为实际插入位置；入口“尚未启用”和交接旧失败快照已更新，并保留历史日期边界。

## 验证与交付边界

先更新设计、编写回归，初次运行得到 **17 failed、13 passed、1 skipped**，失败分别复现上述预算、错误吞没、正文遗漏和当前输入缺失。实现后增加真实持久化 Chroma + SQL 的完整压缩/重新打开适配器/模型主动选择搜索/归属校验/删除即时失效链路测试。模型 HTTP 与 Embedding 使用替身，真实 Chroma/SQL 使用隔离临时目录，不访问付费服务。

最终后端全量 **603 passed、8 skipped、12 warnings，156.56 秒**。跳过为未配置 TEST_MYSQL_URL/TEST_REDIS_URL/TEST_MYSQL_MIGRATION_URL 的 7 项和 Windows 不支持符号链接 1 项；warning 为既有非法 Embedding 测试序列化提示与真实 Chroma 测试的配置弃用提示。`git diff --check` 通过。历史测试成绩不作为本轮通过证据。命令：

```powershell
$env:PYTHONUTF8='1'
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --tb=short -rs --basetemp=C:/codex-memory-tests/memory-audit-final
git -c core.safecrlf=false diff --check
```

frontend 目录分别执行 `npm test` 与 `npm run build`，本次 **46 passed**，vue-tsc/Vite 构建通过，保留现有大 chunk 提示。

本次没有重跑真实 MySQL/Redis 的迁移/并发测试，没有浏览器点击验收，也没有真实供应商的摘要忠实度、偏好准确率、自然语言召回率或所有角色组合验收。新修复需要运行后端加载后生效；开发者没有代为重启。默认检索决策 3 秒/256 输出 token、相似度 0.50、偏好置信度 0.80 尚未做真实质量校准，应依据新错误码定位后再调整。
