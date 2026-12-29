# 故障排查

先记录 request_id、run_id/version_id、错误 code、阶段和时间，再看对应进程安全日志。页面一句“失败”不能确定根因，健康200也不能证明模型/数据库/检索可用。日志不贴密钥、完整提示词、私人正文或整份 .env。命令与进程依赖统一见 [运行手册](deployment.md)。

## 启动、网络与依赖

| 现象/错误 | 优先核查 | 处理 |
| --- | --- | --- |
| Vite ECONNREFUSED、空500/502、JSON响应无效 | 后端首个启动异常、8000监听及代理目标 | 等后端 startup complete；先解决后端错误再刷新，不重复业务POST |
| VECTOR_STORE_UNAVAILABLE + protobuf VersionError | sys.executable、包加载路径、是否带-s | 选定解释器用-s；核对环境依赖，不删除整个用户site-packages |
| Windows本地重排 NotImplementedError | 是否使用--reload/不支持子进程的事件循环 | 单进程不加reload启动；失败降级标记rerank_unavailable |
| DATABASE_UNAVAILABLE / unknown column | MYSQL_URL、网络、alembic current、源码head | 备份后迁移；health只检查存活 |
| MySQL认证公钥错误 | asyncmy/MySQL8认证与TLS配置 | 按本地隔离/正式TLS场景配置，不盲目放宽公网认证 |
| REDIS_UNAVAILABLE/MCP_CONTEXT_UNAVAILABLE | REDIS_URL、认证、DB、服务可达和票据领取 | 修复共享依赖；不flush已有Redis、不绕过权限 |
| MODEL_AUTH_ERROR / LLM_NOT_CONFIGURED | 当前进程读取的LLM配置、供应商认证 | 修复配置后重启读取方；鉴权不自动重试 |
| 镜像拉取/依赖下载失败 | 网络、镜像/包源、证书及锁文件 | 使用显式可达源，保留日志，不关闭TLS校验 |
| RAG卷不可写/模型目录不存在 | 路径基准、挂载存在性、UID10001 | 修正目标目录与权限，不以root掩盖错误 |

Python 包诊断用选定解释器与-s查看模块 __file__，而非只看 pip list。历史 protobuf 问题来自用户级旧包覆盖 Conda 环境；版本数字是当时证据，不应据此手工强装某个旧版本。Windows重排故障与供应商鉴权相互独立。

## 上传和解析

| 错误/现象 | 含义 | 下一步 |
| --- | --- | --- |
| “独立服务管理，暂不支持在此上传” | 当前代码仍有装配缺失时的保护分支；正常MCP装配已支持代理 | 核对平台是否加载新代码、knowledge_upload是否装配、knowledge Server是否同版本，不以关闭MCP作为默认方案 |
| DOCUMENT_METADATA_INVALID | source_key/title/source_url不合约 | 标识用ASCII允许字符，标题可中文；URL须HTTP(S)且无凭据；可清空标识让前端生成 |
| IDEMPOTENCY_KEY_REQUIRED / VALIDATION_ERROR | MCP缺少合法上传UUID key | 使用新版前端/客户端，不修改原请求key后盲发 |
| 导入超时/网络断开 | 不知道远端是否完成 | 先GET同key收据，核对version/status，禁止自动重新POST |
| key冲突 | 同key用于不同文件/元数据 | 查询原请求；明确新导入才生成新key |
| PDF_PARSER_NOT_CONFIGURED | 未配置解析解释器 | 安装独立MinerU并设置MINERU_PYTHON |
| PDF_PARSER_UNAVAILABLE | 子进程、依赖或模型加载失败 | 看knowledge Server解析日志、纯英文环境路径、six及模型配置/缓存 |
| PDF_PARSE_QUALITY_FAILED | 解析输出不满足正文/编码/页码质量 | 检查该version的parsed.json及MinerU产物；换清晰原件或修解析环境，不跳过真实质量校验 |
| DOCUMENT_STRUCTURE_INVALID | 结构不完整（如未闭合代码围栏） | 修正文档结构，再新请求导入 |
| DOCUMENT_CHUNK_CONFIG_INVALID / DOCUMENT_LIMIT_EXCEEDED | 切片参数或不可分结构超限 | 核对0≤overlap<target≤max和代码/表格行长度，不硬截公式/结构 |
| EMBEDDING_PROFILE_MISMATCH | 当前模型/端点/维度与已发布库不一致 | 恢复原profile或安排一致的重建，不能混合写入 |
| 上传完成但问不到 | 只有活动ready版本参与检索 | 看列表active/status/chunk_count，核对同source_key新版本与当前索引所有者 |

相对 .data 路径以项目根解析；平台根目录与backend启动的knowledge Server应使用同一数据配置。MCP模式只有Knowledge Server打开公共Chroma。前端读取上限和服务导入上限不完全相同，当前有效导入上限20MiB。

若PDF原件质量正常但parsed中有大量短块/目录，需要区分解析类型、结构切片、检索定位与证据预算。structured-v2会合并同章节短正文、保留代码/表格和跨页范围；已发布旧版本不自动变化，用新key、原source_key重传原件。不能从“回答只有片段”直接推断chunk长度，也不能把max无限调大。

## 路由、规划与回答

| 现象 | 定位 | 处理与边界 |
| --- | --- | --- |
| 明确说知识库仍去general | keyword保护、运行代码版本、intent_branches日志 | 用原始问题/近期上下文复现；语义弱相关不应扩大目标，目录不是证据 |
| “这篇/刚才”追问误路由 | 最近8条completed、引用焦点、多个候选资料 | 明确新任务优先；多资料歧义需澄清，不能随意继承旧业务参数 |
| 路由超时 | 单分支还是总体截止，哪些分支已完成 | 用可用分支融合；全部不可用才走fallback多Agent，不重放权限/存储失败 |
| 首规划失败，零任务 | planner_attempt_failed中的phase/attempt/error | 瞬态共享一次恢复；耗尽明确未启动子任务，不能提示已有业务待核对 |
| 批后复评失败 | 已提交TaskReport/预览和termination.error | 停新派发、确定性保留结果，不重新执行写入或请求额外合并模型 |
| 首字前模型限流/超时 | resilient_stream是否还有额度/deadline | 可额外一次有限恢复；鉴权/参数不重试 |
| 首字后断流 | 已持久化部分文本与run终态 | GET恢复，保留部分回答，不自动重新生成全文 |
| 资料只显示目录/片段 | retrieval_result、补读mode、has_more/truncated、最终证据裁剪 | 检查是否读章节/文档或限定document再检索；回答披露局部覆盖 |
| 无证据 | completed/insufficient_evidence还是failed | 无证据为正常资料不足；依赖故障必须保留错误，不能伪造结论 |
| 流无done就结束 | 网络/取消、保存状态 | GET历史/run，EOF不是成功，不自动重复POST |

普通工具读瞬态故障默认有限退避，参数问题交Agent修正；父运行同请求物理尝试最多2次，所有修正仍消耗步数。不能因“应重试”而无限循环或重放预览。未知/权限/审计错误不进入通用瞬态重试白名单。

M2a预算在启用时受Settings检查：默认全预算需要父时限至少280.6秒，常用300秒/330秒租约。用户体感3–4秒不能作为真实Planner超时证据，应看run与阶段日志。增大超时前先修误分派，避免简单问题被无谓交给全部Agent。

## 业务和记忆

| 现象 | 核查与处理 |
| --- | --- |
| 重复确认/网络丢响应 | GET原preview状态，复用同key；新key或重发业务字段不能恢复旧确认 |
| SLOT_UNAVAILABLE | 预览不锁时段，确认时可能竞争；查询新时段并新预览 |
| 预览过期/取消 | 不能直接确认，重新收集并预览；取消卡片不取消已预约结果 |
| 聊天失败但已有预览 | 保留卡片并独立读取；仅此时提示核对业务状态 |
| 记忆一直pending/blocked | 15条是单消息，核对阶段、租约、attempt和10/60秒退避；用维护CLI dry-run检查 |
| 长历史仍保留 | SQL原文按设计不删除，归档只影响工作输入；索引失败不推进边界 |
| 查询其他会话无结果 | 当前用户是否明确授权跨会话，scope是否被强制current |
| 画像没有新增 | 需5批成功情景、允许空偏好/同值去重；不是每轮都写画像 |
| 删除后向量仍存在 | SQL删除屏障先阻止交付，索引由有限补偿清理；不能仅凭向量残留断言泄漏 |
| 版本/幂等409 | 读取最新详情，确认人工修改意图，不能覆盖expected_version绕过并发 |

私人记忆原文回查要求同消费者/父run已成功检索授权，不能接受任意memory_id。老测试fixture缺少当前会话/跨会话授权时的失败应核查测试意图，不能修改产品权限来消除断言。

## MySQL0006部分DDL与升级

历史agent_steps外键3780来自被引用列排序规则不一致；MySQL可能已创建step_no/索引而版本仍0005。现有0006迁移会核对已创建对象并补齐，冲突明确拒绝。先备份、核对实际对象，再运行修复版迁移至当前head 0009_knowledge_import；不要stamp、删表或手改版本号。历史本机升级成功不能替代别的环境验证。

## 报告问题时保留什么

提供原始合成/脱敏问题、近期必要上下文、资料标题/活动版本、request_id/run_id/version_id、错误码、实际等待时间、相关进程和配置开关名（不含密钥）。区分路由、规划、检索、阅读、生成、保存阶段；附安全日志摘要与失败测试名。已有回归缺口和历史实测见 [验证记录](implementation.md)，不要只截最终“生成失败”一句。
