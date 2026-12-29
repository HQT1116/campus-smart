# Vue 工作台与恢复规则

Vue3 + TypeScript + Pinia + Element Plus。唯一工作台路由 /workbench，预约、账单、知识库是页内分区，不是独立 URL。会话 ID 同步到 ?conversation= 并用 localStorage 恢复。入口 WorkbenchView.vue，聊天状态 stores/chat.ts，协议 services/api.ts；业务/知识/记忆/论文客户端分模块封装。

## 聊天和自动入口

页面只提供统一输入，不显示四模式下拉，固定 answer_mode=auto。发送前创建会话，逻辑发送生成 client_request_id；不先调用独立 intent/route。accepted 替换临时消息 ID 并绑定 run，routing_result 展示能力，agent_start 展示执行，message_delta 追加正文；只有 done 表示已持久化完成。

前端不提供 Agent/工具权限编辑。后端兼容 chat/knowledge/tools，不表示页面还可选择旧模式。意图澄清、缺槽位和等待确认是正常状态；任务失败保留安全原因，不能显示已完成。M1 任务按 ordinal，M2a 按批次/步骤恢复；状态卡不会将两个子文本交错到父正文。

## Markdown 与来源

助手正文（含流式残片）统一通过 utils/markdown.ts 的 markdown-it，支持段落、换行、标题、列表、引用、表格、行内及围栏代码。用户消息纯文本。html=false，链接 validateLink 只允许 http/https，新窗口带 noopener noreferrer nofollow；原始 HTML 被转义，危险协议不成为可点击链接。打字光标独立于正文渲染。

KnowledgeSources 按需 GET chunk 正文，以来源标题、行/物理页、版本和短摘录显示。retrieval_result 的候选不等于最终引用，done/metadata 中 cited_source_ids 才标记实际引用；[S1] 等正文标签当前仍为文本，来源卡片提供回查。历史版本可读时提示旧版，停用/不存在显示 API 错误，不换成新版本正文。

AcademicSources 展示 arXiv 标题/作者/日期/版本/链接/摘录和“依据摘要”。academic_result 与 metadata v5 严格校验，完整摘要/查询词不进入工具状态。M1 来源包含 task_id，M2a 使用证据 ID，避免不同任务 S1/P1 混用。

## 知识库分区

支持 .md/.txt/.pdf，上传 file/source_key/title/可选 source_url。source_key 空白时从文件名生成合法 ASCII；纯中文回退稳定 document-<hash>。标题和来源校验错误保留服务端安全信息，不显示路径/密钥。页面明确只有已发布活动 ready 版本可检索。

每次新上传生成 UUID Idempotency-Key。重复点击复用在途 key；网络异常先查同 key 导入状态，不自动重发 POST。成功后清表单/key并刷新列表；failed/状态未知保留上下文供查询。要在同 source_key 用新版流水线重新导入，先核定旧请求终止，再新建请求，不能复用成功收据的 key。

本地/MCP 统一入口；MCP 开启由后端代理上传给 Knowledge Server，用户不需切换模式。服务未启动、元数据、类型、大小、解析、Embedding 等错误应显示具体安全消息。当前没有 Word/HTML 上传、私人文档 ACL、删除/停用按钮或后台任务进度百分比。

## 业务卡片与长期记忆

BusinessPanel 支持场馆可用性、本人预约/账单、完整预览/确认/取消。预览通过有权限 API 读取；确认只发 preview_id/confirmed/idempotency_key。合并重复点击，切换会话用世代标记隔离迟到响应，刷新不自动确认。聊天失败但已保存预览仍可恢复，错误提示不能一律要求核对业务预览。

MemoryPanel 默认折叠，按当前 conversation_id 加载该会话情景与全局偏好；无会话时只请求偏好。可看详情/来源会话、更正偏好、删除，切会话重置分页和详情。自动学习不弹确认框；删除长期记录不删除聊天原文。开放偏好类别显示 key；每五批情景提取画像。

memory_status 与 memory_activity 只展示 activity_id/consumer/status/operation/数量/耗时/错误。retrieve=检索记忆，read_source=查看历史原文，profile=整理用户画像；拒绝查询条件、正文、来源ID、评分、游标等额外载荷。工具状态同样不广播参数/私人结果。

## SSE、JSON 与断线

fetch/ReadableStream 解析 POST SSE，支持分块 UTF-8、LF/CRLF、注释心跳和多行 data。事件名=JSON type，固定运行/会话字段和递增 event_seq。拒绝未知版本、错误状态转换、目标/意图不匹配、重复或缺失终态；不会把非法 payload 默认为成功。

元数据按 null、knowledge v1、auto v2、M1 v3、M2a v4、统一包装 v5 分支解码；v5 根据 execution_kind=single/independent_parallel/planner_loop 解析 state。关闭开关后仍能读新历史。tool_calls/memory_activity 从审计投影恢复，不靠浏览器缓存伪造执行记录。

没有 error/done 的 EOF 是异常。断线/刷新/停止后 GET 历史与 run 快照；必要时从 pending/streaming 消息找到 run_id，2秒轮询、最多360秒。超时待确认不等于失败或服务端取消，不自动重新 POST。新发送的主动重试才生成新 client_request_id。

AbortController 中断当前连接，后端尽力保存部分文本及 interrupted；已显示字符不保证全部落盘。新建/切换会话先中止旧流，run_id/世代标记防止迟到事件污染当前页面。恢复中的异步业务查询采用同样隔离。

JSON API 将空/截断/无效 envelope 转为 ApiError。非成功无合法错误时显示服务不可用，成功无 data/error 结构时报响应无效；不把空数据当成功，不暴露原始服务器正文。合法 code/message/details 保留供恢复与提示。

## 验证和限制

tests/auto、component-render、business、knowledge-upload、markdown、memory、mcp/academic 相关测试验证关键组件渲染、SSE/store 状态、链接安全、权限错误展示、重复提交及会话切换。npm test 为 Node 测试，npm run build 先 vue-tsc 再 Vite，不等于真实浏览器端到端。已有 >500kB bundle 提示；未实施本轮打包优化或移动端专项验收。
