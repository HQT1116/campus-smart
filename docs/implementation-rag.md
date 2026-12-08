# RAG 3A 实施与运行记录

更新日期：2026-12-08。对应 [RAG 技术设计](design/rag.md) 的 3A：Markdown/纯文本、在线 Embedding、本地 Chroma、带来源的资料问答。核心代码和本地自动化验证已落地；真实在线模型、专用 MySQL/Redis 和检索质量尚待联调，不将整个第三阶段标记完成。

## 1. 当前实现

| 模块 | 实际行为 | 主要位置 |
| --- | --- | --- |
| 配置 | 独立 Embedding 地址、密钥、模型、维度；默认关闭 RAG，启用时要求距离门槛 | `backend/app/core/config.py`、`.env.example` |
| 知识存储 | 文档、不可变版本、片段、活动版本和 revision；带租约发布，失败保留旧版 | `models/knowledge.py`、`repositories/knowledge.py` |
| 离线导入 | UTF-8 Markdown/TXT；路径、类型及大小检查；标题、段落、表格切片；保存原件与行号 | `services/ingestion.py`、`cli/knowledge.py` |
| 向量化与索引 | OpenAI 兼容协议；分批、顺序/数量/维度/数值校验；Chroma 显式向量和 cosine | `adapters/embedding.py`、`adapters/vector.py` |
| 检索 | 已启用版本过滤、正文哈希核验、去重、距离门槛、revision 复查 | `services/rag.py` |
| 上下文与回答 | 系统及当前问题优先；完整证据按实际包装预算选择 top_k，再加入完整历史轮次及摘要 | `services/memory.py`、`services/chat.py` |
| 协议与恢复 | `answer_mode`、`retrieval_result`、来源元数据持久化、引用校验、停止和快照恢复 | `api/chat.py`、`repositories/chat.py` |
| 来源读取与前端 | 登录上下文校验、公共发布边界、正文哈希校验；模式选择、来源卡片、原文和历史版本提示 | `api/knowledge.py`、`frontend/src/components/KnowledgeSources.vue` |

SQL 保存事实原文，Chroma 保存可重建索引。索引缺失或损坏返回技术错误；已配置但无相关证据返回明确的资料不足回答，不调用回答模型。长历史仍可能触发现有摘要流程。历史回答不作为下一轮校园事实的证据。

导入阶段仅对超时、连接故障、429、5xx 最多重试一次；认证、普通 4xx、维度和响应格式错误不重试。聊天查询没有自动重试 Embedding。失败版本的清理可重复执行，`recover` 会重新枚举 failed 版本，不会清理 ready/retired；该命令只清理向量，不删除历史 SQL 或本地归档文件。

## 2. 本地准备与迁移

以下命令从项目根目录执行。维护资料前停止后端，包括 uvicorn 的 reload 进程；当前只支持本机单进程使用持久化索引，未验收多个进程并发打开同一目录。MySQL 使用本机实例，Redis 使用已有虚拟机实例。

先按 README 安装依赖，然后执行迁移：

```powershell
& 'D:/condaenv/campus-smart/python.exe' -m pip install -r backend/requirements.txt
& 'D:/condaenv/campus-smart/python.exe' -s -m alembic -c backend/alembic.ini upgrade head
```

`0002_rag` 新增四张知识表和 `chat_runs.payload_hash_version`，保留旧聊天幂等指纹兼容。运行现有聊天服务也需要先升级数据库。本次只在临时 SQLite 执行迁移并生成 MySQL 离线 SQL，没有在业务 MySQL 执行迁移。

在已有 `.env` 中补充 `.env.example` 的 RAG 配置；不要覆盖原有连接和聊天配置：

- `EMBEDDING_BASE_URL`、`EMBEDDING_API_KEY`、`EMBEDDING_MODEL`：供应商实际提供的兼容接口，独立于 `LLM_*`。
- `EMBEDDING_DIMENSIONS`：与实际响应一致。模板的 1024 是初始值，不代表所选供应商一定输出 1024 维。
- `EMBEDDING_SEND_DIMENSIONS=false`：默认不发送维度参数；确认供应商支持后再开启。
- 先保持 `RAG_ENABLED=false`，仍可执行资料导入和校准。
- 相对目录以进程当前目录解析，务必在项目根目录执行；也可填写绝对路径。

已发布库绑定供应商、地址、模型、维度和预处理指纹。换密钥不改变指纹；更换模型/地址/维度会拒绝混用旧索引。当前 `rebuild` 用于重做同一配置下的失败导入，不支持原地切换整库模型；更换模型需另行安排全库迁移。

## 3. 导入公开资料

```powershell
New-Item -ItemType Directory -Force .data/rag/import
$env:PYTHONPATH = 'backend'
```

将真实的 UTF-8 校园资料放入 `.data/rag/import/policy.md`，然后执行（将标题和 source-key 改为实际资料）：

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.knowledge import --file '.data/rag/import/policy.md' --source-key 'sports/policy' --title '体育馆规则'
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.knowledge status --source-key 'sports/policy'
```

可选 `--source-url` 只保存可核对的 HTTP(S) 公开链接，不负责抓取网页。`source-key` 是稳定资料标识，不是文件路径；更新同一资料时继续使用原 key。

- 成功：`ready`，全部索引核验后才切换活动版本。
- 重复：内容与切片/标题/链接/模型配置一致时 `unchanged`，不重复调用 Embedding。
- 正在处理：`processing`，先查询状态，不重复创建任务。
- 失败：保留原活动版本；修正配置或资料后重新导入会创建新版本。

维护命令：

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.knowledge rebuild --file '.data/rag/import/policy.md' --source-key 'sports/policy' --title '体育馆规则'
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.knowledge recover
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.knowledge disable --source-key 'sports/policy'
```

`disable` 会停止新检索及历史正文读取；已经保存的回答来源摘要仍在聊天记录中。普通更新保留旧版供历史引用回查，展开时提示历史版本。导入限制：单文件 20 MiB、有效正文 200 万字符、5000 个片段、最多 100 份启用资料；超过切片上限的表格单行需先整理。

本地数据位置：原始导入文件 `.data/rag/import`，版本原件与解析产物 `.data/rag/versions/{version_id}`，向量索引 `.data/rag/chroma`；均由 `.gitignore` 排除。

## 4. 校准与启用

距离门槛没有通用默认值。先用有答案、无答案及范围外问题观察召回，再填写 `RAG_MAX_COSINE_DISTANCE`；距离只表示向量相近程度。以下诊断脚本不调用回答模型，但查询向量化会使用所配置的在线服务并产生相应费用，仅输出片段 ID 与距离：

```python
# 临时保存为项目根目录 calibrate_rag.py，在 PYTHONPATH=backend 的终端运行。
import asyncio
from app.core.config import Settings
from app.adapters.database import Database
from app.adapters.embedding import OpenAIEmbedding
from app.adapters.vector import ChromaVectorStore
from app.repositories.knowledge import KnowledgeRepository

async def main():
    config = Settings()  # 校准期间保持 RAG_ENABLED=false
    db = Database(config.mysql_url)
    embedding, vector = OpenAIEmbedding(config), ChromaVectorStore(config)
    try:
        snapshot = await KnowledgeRepository(db, config).snapshot()
        if snapshot['profile'] != config.embedding_profile:
            raise RuntimeError('当前配置与已发布索引不一致')
        query = input('评测问题：')
        values = (await embedding.embed([query]))[0]
        hits = await vector.query(values, snapshot['version_ids'], config.rag_dense_top_n)
        for hit in hits:
            print(hit['id'], hit['distance'])
    finally:
        await embedding.close()
        await vector.close()
        await db.close()

asyncio.run(main())
```

人工核对相应片段，按 [设计中的评测要求](design/rag.md#122-质量评测) 记录漏召回、错误召回和拒答。设定门槛后再启用 `RAG_ENABLED=true`，按 README 重启后端与前端，在工作台选择“校园资料”。核对有答案、无答案、引用原文、停止、刷新恢复、更新后历史引用、停用后无法回源等场景。

### 4.1 批量检索评测

单条试跑用上面的 `calibrate_rag.py`；批量校准用仓库内的 demo 资料与最小评测集，导入后自动跑检索并汇总指标。演示资料及 source_key：

- `.data/rag/import/library-policy.md` → `demo/library-policy`
- `.data/rag/import/venue-policy.md` → `demo/venue-policy`

先在项目根目录停止后端服务，保持 `RAG_ENABLED=false`。导入会调用在线 Embedding 并产生费用：

```powershell
$env:PYTHONPATH = 'backend'

& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.knowledge import --file '.data/rag/import/library-policy.md' --source-key 'demo/library-policy' --title '校园图书馆开放与借阅规则'
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.knowledge import --file '.data/rag/import/venue-policy.md' --source-key 'demo/venue-policy' --title '校园体育场馆开放与预约规则'
```

先做不连接数据库、不调用 Embedding 的解析自检，再执行真实检索：

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s '.data/rag/eval/run_retrieval_eval.py' --dry-run

$env:PYTHONPATH = 'backend'
& 'D:/condaenv/campus-smart/python.exe' -s '.data/rag/eval/run_retrieval_eval.py' --threshold 0.7 --show-content --json-out '.data/rag/eval/last-run.json'
```

常用参数：`--threshold` 临时覆盖 `RAG_MAX_COSINE_DISTANCE`；`--top-n`、`--top-k` 覆盖候选数与排名截断；`--print-hits` 控制每个问题展示条数；`--show-content` 打印片段摘要；`--json-out` 保存完整结果，便于比较不同门槛。`PASS`/`DROP` 与“疑似误召回”的判定口径见 [设计中的评测要求](design/rag.md#122-质量评测)，脚本用法另见 `.data/rag/eval/README.md`。

当前状态：评测集和脚本已准备好，两份 demo 资料（`demo/library-policy`、`demo/venue-policy`）已通过在线 Embedding 导入并发布，`status=ready`、各 10 个片段；但真实检索评测与门槛校准尚未执行（`.data/rag/eval/last-run.json` 尚未生成）。等跑出结果后再把 `RAG_MAX_COSINE_DISTANCE` 定下来，然后开启 `RAG_ENABLED=true`。

## 5. 自动化验证

执行环境为 `D:/condaenv/campus-smart/python.exe`，Chroma 固定 `1.5.9`。使用临时 SQLite/真实本地 Chroma、Embedding HTTP 替身及回答模型替身；没有向真实模型发送请求。测试覆盖导入→发布→检索→SSE→历史恢复→更新→停用，以及参数、权限和外部依赖故障。

验证命令：

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q
npm --prefix frontend test
npm --prefix frontend run build
```

2026-12-08 最终执行结果：

| 检查 | 结果 |
| --- | --- |
| 后端全量测试 | 136 passed、2 skipped，约 19 秒 |
| 前端测试 | 11 passed、0 failed |
| TypeScript 检查及生产构建 | 成功，Vite 构建约 6 秒 |

两项跳过为未配置 `TEST_MYSQL_URL`、`TEST_REDIS_URL` 的真实依赖测试。后端有 4 条 warning：一条来自故意构造非法向量响应的序列化，三条来自 Chroma collection 旧配置兼容提示。构建保留大于 500 kB 的 bundle 提示，当前未做打包优化。迁移测试覆盖 SQLite upgrade/downgrade 和 MySQL 离线建表 SQL，不能替代真实 MySQL 事务验收。

## 6. 待验收与限制

- 在线 Embedding 已真实调用成功（demo 资料导入/发布完成），但正式验收尚未执行：回答模型、专用 MySQL/Redis、检索召回率、引用忠实度、延迟和费用都还没有验收记录。本次实现没有修改真实 `.env`、没有向回答模型发送请求、没有操作业务数据库。
- 前端验证覆盖 API/store 的模式、SSE、来源恢复和错误处理，未执行浏览器自动化或页面视觉验收。来源通过可展开卡片查看，回答正文中的 `[S1]` 暂为纯文本。
- 当前按 UTF-8 估算预算；长标题、长段落或保守的证据预算可能使完整片段放不下，需要根据真实资料调整切片与预算。
- 本机 `%APPDATA%\Python\Python311\site-packages` 存在旧版 `protobuf`/`pydantic`/`fastapi`，会排在 Conda 环境之前覆盖依赖。后端进程必须用 `-s` 或 `PYTHONNOUSERSITE=1` 启动，否则 Chroma 加载 gRPC 时抛 protobuf `VersionError`，对外表现为 `VECTOR_STORE_UNAVAILABLE`。
- 本次支持源码本地运行；Docker 全栈的 RAG 配置、持久化目录和多进程部署尚未联调。日志已记录基础耗时和错误，完整评测报表与监控指标仍待建设。
- 向量与 Embedding 适配器在依赖失败时各记录一行结构化诊断日志（`vector_store_call_failed`、`embedding_call_failed`），含错误类型、截断后的错误消息与底层 cause，便于定位 `VECTOR_STORE_UNAVAILABLE`、`EMBEDDING_*` 的真实来源；日志不记录向量、片段正文或密钥。
- PDF/MinerU 属于 3B；多轮查询改写、BM25/RRF、重排、相邻片段与章节摘要属于 3C，目前均未实现。前后片段 ID 已保存，不能据此认为已执行扩展召回。
