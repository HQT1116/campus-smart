# RAG 实施与运行记录

> 阶段记录说明（2026-12-21收尾更新）：正文中的“本轮”、开关/迁移状态、测试数量及待办属于对应历史阶段。当前代码、最近验证和下一模块以 [交接](HANDOFF.md) 与 [路线图](ROADMAP.md) 为准；三级记忆及统一检索已收尾；MCP 工具已在后续增量实现，当前入口见 MCP 实施记录，记忆质量/规模优化暂缓。

更新日期：2026-12-15。3A/3B/3C 功能已实现；真实在线改写、混合检索/本地重排和重启后新检索已通过，见 [在线验收](implementation-online.md)。专用 MySQL/Redis 测试及默认 Docker 交付已通过，见 [交付记录](implementation-delivery.md)。正式质量测评与优化后置。第 1–6 节保留 3A 历史，PDF 见第 7 节，增强与在线结果见第 8 节；历史待办不可当作当前进度。

## 1. 3A 当时实现（历史）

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

以下命令从项目根目录执行。维护资料前停止所有使用同一持久化索引的后端进程，完成后再启动；当前未验收多进程共享同一目录。Windows 本地重排使用无 --reload 的单进程命令。MySQL 使用本机实例，Redis 复用已有可达服务，当前工作区是已有 Docker Redis，地址以 REDIS_URL 为准。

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

### 4.1 批量检索评测准备（历史，按用户决定后置）

以下为早期本机资料和脚本记录，均位于忽略目录，不随仓库克隆交付，也不由 CLI 导入自动触发评测。当前可交付虚构资料在 demo/knowledge，两套资料内容及片段数不应混为一套。需要正式测评时先核对资料、标注与脚本口径，再显式运行；当前保持后置。早期资料及 source_key：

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

2026-12-08 历史状态：早期 demo 资料曾发布且各 10 块，当时未启用 RAG。当前本机已启用 RAG，显式功能门槛为 0.7，正式检索测评/门槛校准仍未执行。2026-12-15 在线验收使用可交付 demo/knowledge 两份资料、每份 3 块，验收库已清理；不能把早期片段数和临时 UUID 当作当前开发库事实。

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

## 6. 3A 当时的待验收与限制（历史）

- 在线 Embedding 已真实调用成功（demo 资料导入/发布完成），但正式验收尚未执行：回答模型、专用 MySQL/Redis、检索召回率、引用忠实度、延迟和费用都还没有验收记录。本次实现没有修改真实 `.env`、没有向回答模型发送请求、没有操作业务数据库。
- 前端验证覆盖 API/store 的模式、SSE、来源恢复和错误处理，未执行浏览器自动化或页面视觉验收。来源通过可展开卡片查看，回答正文中的 `[S1]` 暂为纯文本。
- 当前按 UTF-8 估算预算；长标题、长段落或保守的证据预算可能使完整片段放不下，需要根据真实资料调整切片与预算。
- 本机 `%APPDATA%\Python\Python311\site-packages` 存在旧版 `protobuf`/`pydantic`/`fastapi`，会排在 Conda 环境之前覆盖依赖。后端进程必须用 `-s` 或 `PYTHONNOUSERSITE=1` 启动，否则 Chroma 加载 gRPC 时抛 protobuf `VersionError`，对外表现为 `VECTOR_STORE_UNAVAILABLE`。
- 本次支持源码本地运行；Docker 全栈的 RAG 配置、持久化目录和多进程部署尚未联调。日志已记录基础耗时和错误，完整评测报表与监控指标仍待建设。
- 向量与 Embedding 适配器在依赖失败时各记录一行结构化诊断日志（`vector_store_call_failed`、`embedding_call_failed`），含错误类型、截断后的错误消息与底层 cause，便于定位 `VECTOR_STORE_UNAVAILABLE`、`EMBEDDING_*` 的真实来源；日志不记录向量、片段正文或密钥。
- 本节为 2026-12-08 的历史限制。当时仅保存前后片段 ID，尚未执行扩展召回。PDF/MinerU 的后续进展见第 7 节；多轮查询改写、BM25/RRF、重排及相邻片段的实现见第 8 节，章节摘要仍为可选后续项。

## 7. 3B PDF/MinerU（2026-12-14）

### 7.1 实现范围

PDF 继续通过维护者离线 CLI 导入，使用独立 MinerU 3.4.5 `pipeline` 环境、中文 `auto` 解析。新增标准化解析契约、物理页码、标题/列表/表格/公式转换和独立进程预检。已有 SQL 页码列、来源 API、聊天 metadata 和前端来源卡片直接复用，无数据库结构变更。

主环境使用 pypdf 6.x 仅检查 PDF 容器、加密和 200 页限制；实际正文由 MinerU 解析，不用纯文本提取绕过 OCR。文件仍限制 20 MiB，正文 200 万字符，单版本 5000 片段。不可读正文、表格和公式、乱码及页码异常均阻止发布。单次解析 300 秒；超时或取消终止进程树。

原始 PDF、MinerU 结构化产物和统一 `parsed.json`/`parsed.txt` 保存在 `.data/rag/versions/{version_id}`，重复导入跳过解析和 Embedding，失败保留已发布旧版。切片不跨 PDF 页合并，行号为空；页码是从 1 开始的物理页码。

### 7.2 安装和配置

从项目根目录运行，安装解析环境不需要启动或停止现有聊天服务：

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m pip install -r backend/requirements.txt
& 'D:/condaenv/campus-smart/python.exe' -s -m venv D:/condaenv/campus-mineru
& 'D:/condaenv/campus-mineru/Scripts/python.exe' -s -m pip install -r backend/requirements-pdf.txt
```

Windows 上独立解析环境必须使用纯英文路径。MinerU 的 FastText 原生依赖无法从含中文的环境目录加载语言模型；资料和模型缓存仍可位于当前项目的中文路径。`six` 是 OCR 算子实际需要但上游未完整声明的依赖，已加入可选依赖清单。

首次使用前单独下载模型，避免把下载时间计入导入的 300 秒解析上限。以下路径与适配器默认缓存约定一致；若修改 `RAG_DATA_DIR`，同步替换 `.data/rag`：

```powershell
$env:PYTHONNOUSERSITE = '1'
New-Item -ItemType Directory -Force '.data/rag' | Out-Null
$env:MINERU_TOOLS_CONFIG_JSON = Join-Path (Get-Location) '.data/rag/mineru-config.json'
$env:MODELSCOPE_CACHE = Join-Path (Get-Location) '.data/rag/model-cache'
& 'D:/condaenv/campus-mineru/Scripts/python.exe' -s -m mineru.cli.models_download --source modelscope --model_type pipeline
```

在本地 `.env` 增加（本机已追加以下四项，原有连接、密钥和 RAG 参数原样保留）：

```dotenv
MINERU_PYTHON=D:/condaenv/campus-mineru/Scripts/python.exe
MINERU_TIMEOUT_SECONDS=300
MINERU_MODEL_SOURCE=local
MINERU_MODEL_REVISION=local-v1
```

预下载后使用 `local`，解析时直接读取本地资源；也支持 `modelscope`/`huggingface`。MinerU 是重型可选环境，不加入 FastAPI 镜像和基础依赖。更换本地模型资源时更新 `MINERU_MODEL_REVISION`，让新版本重新解析。更换 MinerU 大版本需要更新适配器及内容结构回归，不能直接升级。

维护前停止后端，把 PDF 放入导入根目录，然后：

```powershell
$env:PYTHONPATH = 'backend'
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.knowledge import --file '.data/rag/import/policy.pdf' --source-key 'campus/pdf-policy' --title '校园规则 PDF'
& 'D:/condaenv/campus-smart/python.exe' -s -m app.cli.knowledge status --source-key 'campus/pdf-policy'
```

PDF 的 `rebuild`、`disable` 和 `recover` 与文本相同。`PDF_PARSER_NOT_CONFIGURED` 表示未设置独立环境；`PDF_PARSER_UNAVAILABLE` 表示依赖、版本、模型资源或解析进程异常；`PDF_INVALID`/`PDF_ENCRYPTED` 表示输入格式不满足要求；`PDF_PARSE_INVALID` 表示输出结构异常；`PDF_PARSE_QUALITY_FAILED` 表示有不可读内容；`DOCUMENT_PARSE_TIMEOUT` 表示超时。日志不回显原始 PDF、OCR 正文或完整子进程输出。

### 7.3 本轮验证

行为测试使用临时 SQL/Chroma、真实 PDF 容器、MinerU 输出样例及模型替身；覆盖页码/标题/表格/公式、重复导入、旧版保留、路径权限、无效输入、外部依赖失败、超时/取消，以及检索→聊天 SSE→来源恢复→更新→停用。真实样例还发现 MinerU 标题可能从二级开始，现以实际层级维护标题栈，避免同级标题被错误嵌套；该行为已先验证失败测试再修复。

真实解析环境：Windows、Python 3.11.18，独立环境 `D:/condaenv/campus-mineru`，MinerU 3.4.5 pipeline/auto/ch、PyTorch 2.15.0 CPU，已预下载本地 pipeline 模型。`pip check` 通过。两份样例为本地生成的虚构校园规则：

| 样例 | 输入特征 | 真实 MinerU 解析 | 导入与检索冒烟 |
| --- | --- | --- | --- |
| `text-policy.pdf` | 2 页、嵌入中文字体、每页可提取 50 字符 | 6 个标准块，物理页码 1/2 正确，44.38 秒 | 4 个片段，发布 ready，检索保留页码，重复导入 unchanged；49.91 秒 |
| `scan-policy.pdf` | 同样的 2 页全部栅格化，每页可提取文本为 0 | 真实 OCR 得到 6 个标准块，物理页码 1/2 正确，41.74 秒 | 4 个片段，发布 ready，检索保留页码，重复导入 unchanged；44.52 秒 |

导入冒烟使用真实 MinerU、独立临时 SQLite 和真实本地 Chroma；仅在线 Embedding 使用 HTTP 替身，没有调用付费服务，也未修改业务 MySQL 或既有 Chroma。验证完成后仅向本机 `.env` 追加第 7.2 节的四项解析配置，未改原有设置；配置读取检查通过。它验证功能、发布流程和位置传递，不代表语义检索质量或复杂版式解析质量已验收。运行脚本与产物位于忽略目录 `.data/rag/pdf-smoke/`：`run_smoke.py`、`smoke-result.json`、`run_pipeline.py`、`pipeline-result.json` 以及各 PDF/标准化正文；这些是本机验证产物，不随仓库提交。

本地运行命令：

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --basetemp .data/test-tmp/full-pdf-heading-final --tb=short
npm --prefix frontend test
npm --prefix frontend run build
& 'D:/condaenv/campus-smart/python.exe' -s .data/rag/pdf-smoke/run_smoke.py
& 'D:/condaenv/campus-smart/python.exe' -s .data/rag/pdf-smoke/run_pipeline.py
```

真实 PDF 运行脚本需先完成第 7.2 节的环境和模型准备，脚本使用本机的绝对环境路径。CPU 耗时仅代表上述两页样例；复杂文档可能达到超时或质量边界。

2026-12-14 最终自动化结果：

| 检查 | 结果 |
| --- | --- |
| 后端全量测试 | 167 passed、3 skipped、5 warnings，218.30 秒 |
| 前端测试 | 11 passed、0 failed |
| TypeScript 检查及生产构建 | 成功，Vite 构建 6.96 秒 |

跳过项为未配置专用真实 MySQL/Redis 的两项集成测试，以及本机无创建符号链接权限的一项越界输出链接测试。权限边界的其余路径检查已通过。5 条 warning 为故意构造非法 Embedding 响应的一条序列化提示及 Chroma 的 4 条旧配置兼容提示；前端保留既有大于 500 kB 的 bundle 提示。

3B 轮次未执行 Recall/MRR、回答质量测评或门槛优化。本节为 3B 历史记录；后续 3C 混合检索与重排的实现见第 8 节。

## 8. 3C 检索增强（2026-12-15）

### 8.1 实现与边界

查询链路为“已授权会话历史 → 一次 JSON 改写 → Dense/BM25 并行 → RRF → 已过门槛候选 Cross-Encoder 重排 → 同版本同章节邻块 → 最终证据预算 → 引用回答”。四项能力有独立开关，关闭时保留 3A/3B 行为，无新端点或数据库迁移，既有 demo 向量无需重建。

- 改写复用回答模型适配器的独立方法。只读已校验归属的 completed 轮次，最多 4 轮及已有摘要，受 3000 估算 token/半输入预算约束；当前问题保持原文。JSON 严格校验，新增英数编号/日期拒绝，3 秒上限，无重试；失败用原问题，需澄清时直接追问。提示词约束不新增实体，但中文实体的语义忠实性仍待正式测评，不能把 Schema 校验等同于语义保证。
- BM25 使用固定 cjk-bigram-v1、Okapi k1=1.5/b=0.75，按 revision/profile/活动版本构建内存索引。SQL 仅取启用的 ready 活动版本；上限 5 万块/2000 万字符，超过明确降级。构建/评分由单线程有界执行器处理，关闭应用释放；重启后从 SQL 重建。
- 两路各最多 20 条，RRF(k=60) 按 chunk_id 融合，不相加原始分数。Dense 距离、BM25 分数与词覆盖率分别过门槛；重排只改变合格候选顺序。BM25 的 1.0/0.5 为功能联调值，尚未质量校准。
- 重排最多 30 块，支持独立 HTTP /rerank 或离线 BAAI/bge-reranker-base。HTTP 有 3 秒总上限，无重试，校验结果索引完整唯一及分数有限。本地常驻隔离进程在应用启动时加载，60 秒上限；请求评分 3 秒，超时/取消终止进程树，后续回退融合排序。工作进程失败后需重启后端重新预热，不在请求中反复加载。
- 每轮最多 5 个种子，前后各扩 1 块，总数最多 10。邻块需同文档、同活动版本、相同标题路径、连续 chunk_index，校验哈希，不继承种子分数、不递归扩展。种子未装入最终上下文时，其邻块不会独立装入。
- 单路外部依赖故障且另一路有合格证据才返回降级答案，否则报技术错误。权限/数据库/索引损坏不掩盖成资料不足。重排失败回退融合顺序；改写失败回退原问题。revision 变化最多整体重查一次，改写不重复调用。SSE/metadata 保留固定 degraded_steps，需澄清可附 needs_clarification，不向前端暴露正文分数或完整改写过程。
- 检索诊断记录改写、Dense、BM25、重排、邻块及总耗时；日志记录步骤状态、错误类型/代码、revision、候选和来源数量及降级标记，不记录完整问题、历史或资料正文。revision 重查的步骤耗时累计在同一请求内。

### 8.2 安装与配置

基础 BM25 无新增第三方依赖。HTTP 重排填写独立地址、模型及可选密钥；端点由 RERANK_BASE_URL 追加 /rerank，支持 results[index,relevance_score] 协议。密钥只放本机 .env。

本地重排使用独立 Python 环境，参考：

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m venv D:/condaenv/campus-rerank
& 'D:/condaenv/campus-rerank/Scripts/python.exe' -s -m pip install -r backend/requirements-rerank.txt
& 'D:/condaenv/campus-rerank/Scripts/modelscope.exe' download --model BAAI/bge-reranker-base --local_dir .data/rag/reranker-model --exclude '*.bin' '*.onnx' 'onnx/*' '*.msgpack' '*.h5'
```

本机已具备 MinerU 独立环境及同版本 Transformers/PyTorch，可供重排工作进程复用；本轮真实验证使用 D:/condaenv/campus-mineru/Scripts/python.exe，未向 FastAPI 环境安装 torch。模型已下载到 .data/rag/reranker-model。配置示例：

```dotenv
RAG_REWRITE_ENABLED=true
RAG_REWRITE_TIMEOUT_SECONDS=3
RAG_BM25_ENABLED=true
RAG_BM25_TOP_N=20
RAG_BM25_MIN_SCORE=1.0
RAG_BM25_MIN_COVERAGE=0.5
RAG_BM25_TIMEOUT_SECONDS=3
RAG_RERANK_ENABLED=true
RAG_RERANK_TOP_N=30
RERANK_PROVIDER=local
RERANK_PYTHON=D:/condaenv/campus-mineru/Scripts/python.exe
RERANK_MODEL_PATH=.data/rag/reranker-model
RERANK_TIMEOUT_SECONDS=3
RERANK_STARTUP_TIMEOUT_SECONDS=60
RAG_NEIGHBORS_ENABLED=true
RAG_NEIGHBOR_MAX_CHUNKS=10
```

保持原 RAG_ENABLED、Embedding 和 cosine 门槛配置；重启后端后生效。本地首次启动会额外加载约 1.1 GB 模型权重，CPU/RAM 耗时取决于机器。HTTP 模式改用 RERANK_PROVIDER=http，填写 RERANK_BASE_URL、RERANK_MODEL、RERANK_API_KEY，无需本地模型。

本机 .env 已追加以上 16 项增强设置，模型目录使用绝对路径；已有密钥、连接、基础检索参数和 PDF 设置均保留，配置加载检查通过。.env 与模型文件不提交。

### 8.3 验证记录

2026-12-15 真实本地模型冒烟：Windows/Python 3.11.18、Transformers 4.57.6、PyTorch 2.15.0 CPU，BAAI/bge-reranker-base。两条中文句对评分为 -5.3534、7.8939，预约资料排在无关图书馆资料前；启动 8.94 秒，评分 0.11 秒。分数为模型原始 logits，不是置信度或已校准证据门槛。

完整增强检索冒烟使用独立 SQLite、真实本地 Chroma、真实 BM25 和真实本地重排；改写 HTTP 与 Embedding HTTP 使用受控替身，不触碰业务库/既有索引。已验证原问题保留、改写用于召回、分路与 RRF 分数、重排、种子及邻块、资料更新和停用。最终复验模型预热 8.44 秒，检索 0.19 秒，得到 1 个种子和 1 个邻块，无降级。产物 .data/rag/3c-smoke/result.json，脚本 run_smoke.py；均为忽略的本机产物，不是质量评测报告。

3C 开发当时的在线改写探针 2.73 秒返回 MODEL_AUTH_ERROR，记录 .data/rag/3c-smoke/online-rewrite.json；未修改凭据或自动重试，运行时按 rewrite_unavailable 回退原问题。后续真实在线改写已经通过，见 8.4；此失败保留为历史证据。

最终验证命令与结果：

```powershell
& 'D:/condaenv/campus-smart/python.exe' -s -m pytest backend/tests -q --basetemp .data/test-tmp/full3c-final2 --tb=short
npm --prefix frontend test
npm --prefix frontend run build
& 'D:/condaenv/campus-smart/python.exe' -s .data/rag/3c-smoke/run_smoke.py
```

后端 204 passed、3 skipped、7 warnings，234.69 秒；前端 12 passed，TypeScript 检查/生产构建成功，Vite 5.83 秒。跳过原因与第 7 节相同：真实 MySQL/Redis 两项及 Windows 符号链接一项。warning 为故意非法 Embedding 响应的一条序列化提示和 Chroma 的 6 条旧配置提示；前端保留既有 bundle 大小提示。新增测试覆盖正常、参数、权限、依赖、超时杀进程、revision 变化、来源恢复、预算约束和不记录正文的检索审计。

本轮不做 Recall/MRR、门槛调优或回答质量比较。章节摘要索引仍为可选后续项；当前完成固定 RAG 流程，不包含下一阶段 Agent 受控工具调用。

### 8.4 2026-12-15 真实在线联调增量

真实在线改写已成功，首轮将“那借阅期限呢？”改为明确的图书馆借阅期限问题，1.062 秒。两份虚构资料通过真实 Embedding 导入独立 MySQL/Chroma，真实检索/BM25/本地重排后回答最多 5 本与 30 天，来源正文可回查，degraded_steps 为空。期间因账户欠费返回 HTTP 402；用户充值后完整复验通过，追问改写 2.078 秒，三次真实检索（含后端重启后的新问题）均无降级。运行计数为查询 Embedding 3、BM25 3、本地重排 3，资料导入另有 Embedding 2 批。正式质量测评仍后置，见 [在线实施记录](implementation-online.md)。此前 MODEL_AUTH_ERROR 和 402 保留为历史结果。
