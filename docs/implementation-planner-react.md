# Planner 闭环与结构化 ReAct（M2a）实施记录

> 阶段记录说明（2026-12-21收尾更新）：正文中的“本轮”、开关/迁移状态、测试数量及待办属于对应历史阶段。当前代码、最近验证和下一模块以 [交接](HANDOFF.md) 与 [路线图](ROADMAP.md) 为准；三级记忆及统一检索已收尾；MCP 工具已在后续增量实现，当前入口见 MCP 实施记录，记忆质量/规模优化暂缓。

更新日期：2026-12-17。用户在设计完成后授权实现代码；新策略默认关闭。设计见 [Planner/ReAct](design/planner-react-orchestration.md)，原实施步骤与执行对照见 [计划](superpowers/plans/2026-12-17-planner-react-orchestration.md)。保留原有未提交改动；代码阶段未改运行环境。后续用户授权迁移，现已完成本机开发库备份与0006升级；真实.env未修改、原服务未重启、未调用付费模型、提交或推送。

## 已实现行为

- Planner执行首次规划、整批结束后的评估与追加规划，最后执行一次结构化合并。默认至多3批、8任务、同批每Agent一个、并发2。跨批可绑定已提交completed类型输出，条件由服务端求值；不支持同批任意DAG或同域多笔预览。
- 四类子Agent在M2a路径共享有界ReAct：每次决策返回tool/retrieve/finish，默认4步含finish、最后一步不能执行外部动作。general可直接回答；knowledge可至多两次检索并读取完整有界证据观测；venue/billing受purpose对应白名单约束。不索取、存储或展示完整思维链。显式模式、auto单目标及M1路径保留原行为。
- 输出由真实工具/检索观测生成，模型仅选择已有output_id。金额从SQL Decimal精确转分，账单/预约查询使用limit+1完整性标记；禁止从回答文字抽数字作为业务参数。证据使用整轮e1…e64，展示为[E1]，来源保持原chunk/版本且不与M1的[S1]混用。
- GoalSpec首次冻结且覆盖路由目标；报告分离执行终态与业务outcome，目标状态另外核验。已满足目标不倒退，预览不算目标已解决；最终回答附加未完成、缺字段和待确认提示。合并超时/无效只执行确定性降级，不重新执行子任务。
- 同一父run/assistant、单协调者写入metadata v4。候选与已提交快照分离，任务/证据追加、终态不可改写。每个子任务完成即提交，不必等待兄弟；Planner只在整批结算后复评。局部失败保留其他成功结果；父取消、权限、审计或存储错误停止整轮。GET及租约恢复不继续执行。
- 全局动作至多16、真实模型HTTP请求至多40，分类/摘要/改写/Planner/子Agent请求在传输前计数且不退款。worker为Planner复评和合并保留2个请求；同一成功查询不重放，失败读最多补试一次，预览每种每run仅预占一次。相同digest换任务ID不能算新进展。
- 业务只生成预览，不调用确认。预览ID和preview_committed标记与业务预览同事务记录到工具审计；prepare成功但响应丢失、投影失败或回答失败时仅从SQL恢复，不重复prepare。复评/合并前复验预览有效性；断线/租约恢复保留已保存预览。
- 新增0006_agent_steps：agent_steps步骤审计、唯一run/task/step、tool_calls可空step_no与索引，MySQL时间为DATETIME(6)。动作执行前核验当前用户/会话/run/活动任务并登记审计；旧迁移未改，旧工具记录仍可空。
- SSE、历史和运行GET使用统一公开投影：只给任务简述、步骤状态、报告答复、来源与预览引用，不发送input_bindings/resolved_inputs或outputs内部工具全文。内部metadata由严格Pydantic契约保存，事件先校验完整已提交状态再投影。前端v4独立解码与状态机、PlannerLoopStatus任务卡支持批次、步骤、错误、来源和独立预览确认；兼容v1–v3。

## 实现组织与计划差异

核心文件为services/planner_loop.py（decide/compose）、planner_loop_orchestration.py（单协调者）、react_runtime.py（专业循环）、agent_results.py（可信输出/绑定/证据/进展）、run_budget.py（共享额度）及planner_loop_state.py（持久化状态转换）。模型适配统一在adapters/agent_runtime.py，仍复用既有OpenAI兼容传输；未引入新框架或外部服务。

计划中的PlannerLoopState以已提交PlannerLoopMetadata和PlannerLoopRequest/CompositionRequest表达，decide(request,evidence)及compose(state,message,decision)是实际签名。FinalAnswer校验/降级位于PlannerLoopService，未移动旧M1 aggregation；知识输出构建在运行时完成。前端使用独立PlannerLoopStatus，不改旧MultiAgentStatus组件的协议。计划示例fixture/测试文件合并进现有新测试文件，未复制全部示例函数名或逐个复现所有组合。

原设计12000保守输入不足以同时容纳严格Schema与第二批真实报告；改为RUNTIME_INPUT_MAX_TOKENS=24000，仍取模型窗口扣除4096输出和预留后的较小值。请求压紧Schema并去除重复审计/绑定来源，超容量在模型发送前返回结构化错误，不静默截断目标或原问题。此项已同步配置示例、Compose和设计。

## 本轮验证

M2a编码收尾时后端：**535 passed、2 skipped、7 warnings，94.04秒**；后续迁移修正后的最终回归见下节。此处跳过的是未配置TEST_MYSQL_URL/TEST_REDIS_URL的专用依赖测试；警告来自既有Embedding反例与Chroma配置弃用。使用现有依赖镜像，无网络、源码只读，测试只用临时SQLite/Alembic及模型HTTP替身，没有连接开发服务。

~~~powershell
# 仓库根目录；复用已存在的依赖镜像，不重建交付镜像
$plannerBackendSource = (Resolve-Path backend).Path
docker run --rm --network none --mount "type=bind,source=$plannerBackendSource,target=/workspace/backend,readonly" --workdir /workspace/backend -e PYTHONDONTWRITEBYTECODE=1 campus-smart-backend python -m pytest -q --tb=short -p no:cacheprovider --basetemp=/tmp/planner-loop-final4
~~~

前端 **42 passed**，npm run build通过（包含vue-tsc）；保留既有Vite大chunk提示。组件测试编译/渲染真实组件，验证批次/步骤、失败、缺信息、预览提示和HTML转义；状态测试覆盖正常终止、未知版本/越界引用拒绝、断流后GET恢复且POST不重发。

~~~powershell
# frontend
npm test
npm run build
# 仓库根目录
git -c core.whitespace=cr-at-eol -c core.safecrlf=false diff --check
~~~

真实SDK+MockTransport+ASGI SSE+Alembic隔离SQL集成覆盖：查询可用性/账单并行、后批绑定时段准备预览、三次decide与一次compose、合并失败降级、子查询失败、预览后回答失败、提交后响应丢失且prepare仅一次、条件不成立零预览、预览后断线保留前批结果并结算步骤、GET零执行。迁移测试覆盖SQLite升降级及MySQL离线DDL；审计测试覆盖归属、唯一step与恢复。同步屏障验证并行及整批复评，不用耗时猜测并行。

TDD/调试记录：先观察缺少新模块的失败，再补具体反例断言；预算的成功读防重放、worker预留、否定预约授权等新增约束先出现断言失败再实现。集成发现上下文上限不足、候选快照别名、取消回执等待，以及最终partial计算过早读取半成品状态，均修正并重新回归。Windows本机测试受文件系统开销影响，曾出现5秒审计超限，全量中止后改用已有Linux镜像；未放宽生产审计预算来使测试通过。

收尾新增两项回归，先观察具体断言失败，再修复：结构化澄清问题必须进入可见答复；超容量合并缩短正文时仍保留失败、缺信息和独立确认提示。提示逐项有界、为正文预留剩余容量，完整事项报告仍保存在任务卡。定向service/integration共13项通过，再完成上述535项最终全量。检查工作区中26份变动Markdown的308个本地链接与代码块语法均通过，77份未跟踪文本文件无尾随空白；真实.env和0001–0005五份历史迁移与基线哈希一致。上述文件统计含前期保留改动，不代表本阶段新增数量。

## 迁移、启用和回退

代码head为0006_agent_steps，本机开发库已按用户后续授权从0005升级至0006，详情见下节。新ORM会读取step_no，即使开关关闭，其他环境启动新后端前也要先迁移。以下是其他环境的操作及启用指导；迁移操作当时仅做备份/升级，未改开关或重启。用户后续已开启并试用，见末尾补记：

1. 备份目标数据库，在仓库根目录运行D:/condaenv/campus-smart/python.exe -s -m alembic -c backend/alembic.ini upgrade head，再核对current为0006_agent_steps。
2. 部署同时支持v1–v4的前后端，配置可用LLM_*；需要业务/RAG时分别配置AGENT_ENABLED/RAG_ENABLED及其依赖。
3. INTENT_ENABLED=true、MULTI_AGENT_ENABLED=true、PLANNER_LOOP_ENABLED=true；使用默认执行预算时CHAT_TOTAL_TIMEOUT_SECONDS=300、RUN_LEASE_SECONDS至少330。参数交叉校验不满足会拒绝启动；真实.env不会由代码自动修改。
4. 重新启动目标新后端，在工作台选择“自动”。先做真实供应商功能抽样再扩大使用。关闭PLANNER_LOOP_ENABLED让新多目标运行回到M1，保留v4读取与0006列；不要直接回退为不能读取v4的旧客户端。

## 2026-12-17 本机实际迁移记录

用户后续要求代为迁移，授权范围由代码实现扩展为本机数据库备份、Alembic升级和检查。目标为已有.env配置的127.0.0.1:3306/campus_platform；执行前版本为0005_tool_task_id，活动聊天运行数为0，15张旧表均为InnoDB。

先用本机mysqldump执行一致性整库备份（含存储程序、事件、触发器），备份文件为.data/migrations/20261217-144030-before-0006/database.sql，共124041字节，SHA256为b513acd5c5cbc665a2c74be1e265abf53f7695363effb87aec64500bb55bbe44。该目录受Git忽略；manifest.json保存迁移前后行数、原字段数据哈希、备份哈希和.env哈希，不包含连接密钥或原始行内容。备份完整性标记和哈希已核对，未执行整库恢复演练。

首次upgrade在创建agent_steps外键时出现MySQL 3780：旧chat_runs由0001明确设为utf8mb4_bin，而新表未指定排序规则，继承了不同的数据库默认值。MySQL已提交tool_calls.step_no及其索引，Alembic版本仍为0005。未删除旧数据、重建数据库、修改旧表排序规则、关闭外键检查或手动stamp。

修正0006沿用旧表的InnoDB/utf8mb4/utf8mb4_bin，并对本迁移新增对象检查结构后继续创建缺失部分，支持非事务DDL中断后重入；结构冲突立即拒绝。0001–0005没有修改。先用两个独立临时MySQL库观察原迁移失败，再验证修复：不同默认排序规则下直接升级和部分DDL已提交后升级均通过，另验证降回0005再升级。测试库均已删除，测试没有操作开发库业务数据。

最终执行以下命令退出码均为0：

~~~powershell
# 仓库根目录，读取已有.env
D:/condaenv/campus-smart/python.exe -s -m alembic -c backend/alembic.ini upgrade head
D:/condaenv/campus-smart/python.exe -s -m alembic -c backend/alembic.ini current
# current 输出：0006_agent_steps (head)
~~~

实际开发库已核验step_no可空整数、两个新索引、agent_steps唯一键及复合外键、DATETIME(6)。新增agent_steps为空；15张旧表行数不变，14张业务/聊天/知识表的原字段数据哈希逐一相同（alembic_version仅更新版本内容）；旧10条工具审计保留。真实.env哈希与迁移前一致，PLANNER_LOOP_ENABLED仍为false，未重启后端或前端。

迁移修正后回归：后端最终 **540 passed、4 skipped、7 warnings，113.09秒**，使用前述只读禁网镜像命令，basetemp改为/tmp/planner-migration-full。4个跳过项为原有MySQL/Redis测试加两个需要TEST_MYSQL_MIGRATION_URL的MySQL迁移参数场景；后两项已在本机独立运行，结果 **2 passed，106.79秒**。新增SQLite测试覆盖列/索引/表已创建后继续、全部DDL完成但版本未更新，以及冲突列拒绝。前端再次运行 **42 passed**，vue-tsc/生产构建通过（保留大chunk提示）。

## 已知限制及后续

- M2b同批任意DAG、同域多笔预览/操作级草稿隔离、动态Agent/MCP/真实支付不在本轮范围。最大批次/任务/动作/模型请求/容量均有硬边界，不能无限“直到解决”。
- 原文连续片段、固定参数绑定、能力/权限/证据校验不能证明模型对自然语言条件、否定和答案充分性的理解正确。写意图使用保守规则，可能拒绝需要进一步说明的表达；真实模型语义/引用忠实度抽样尚未进行。
- 预览过期或被独立取消会停止本轮，不会悄悄生成替代预览；用户需核对业务面板状态并另起请求。相同输入成功读的刷新需新run。
- 严格Schema/有界状态超出配置输入容量时返回结构化错误；合并专用失败可降级。usage_breakdown.complete=false表示非完整token费用统计，不能把请求计数当费用。
- 未执行付费供应商、专用业务MySQL/Redis并发、浏览器端到端、交付镜像重建或正式RAG质量测评；SQLite/HTTP替身不代替这些验证。本机开发库已迁移并核验旧数据保留；迁移操作当时未启用，用户后续开启和试用见下节。

## 2026-12-17 用户启用后的文档交接补记

用户反馈简单试用“应该是没有问题的”，并选定下一模块为三级记忆。文档整理时只读检查确认，当前磁盘配置INTENT_ENABLED/AGENT_ENABLED/RAG_ENABLED/MULTI_AGENT_ENABLED/PLANNER_LOOP_ENABLED均为true，总超时/租约300/330秒，运行输入上限24000；alembic current为0006_agent_steps(head)。本轮没有修改.env、迁移、重启或调用模型，不从磁盘配置推断现有进程加载状态。

上述“未改配置”“默认关闭”分别属于编码/迁移当时事实及代码默认值，不表示用户当前没有启用。用户试用反馈没有结构化报告，不能替代上一节未执行的正式语义/来源、浏览器和业务依赖并发验收。最近代码回归仍为540/4、前端42/构建、独立MySQL迁移2项，不将本次文档检查算成新应用验收。下一会话见 [交接](HANDOFF.md) 与 [三级记忆准备](design/three-level-memory.md)。
