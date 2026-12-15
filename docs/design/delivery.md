# 交付与运行验收设计

更新日期：2026-12-15。对应 ROADMAP 阶段 6。

## 范围

源码开发继续使用本机 Python/Node/MySQL 和已有 Redis。Docker Compose 是演示、交接及干净数据卷复现的可选方式；本阶段不增加公开部署、正式登录、MCP 或质量测评。真实供应商认证失败时独立记录，不把替身验收视为在线模型通过。

## 配置与存储契约

Compose 显式传递 Settings 的模型、聊天预算、Agent、Embedding、RAG、改写与重排设置。数据库及缓存使用容器服务名；容器内资料、Chroma、解释器和模型路径与 Windows 源码配置分开。镜像不复制 .env、本地数据或模型权重。

MySQL、Redis 和 RAG 使用项目隔离的命名卷。RAG 原件、版本正文和 Chroma 必须一起保存；资料输入目录只读挂载。重排权重单独只读挂载。恢复或迁移时停止后端及离线维护任务，同时备份 SQL 与 RAG 卷，不能只复制向量索引。

默认后端镜像支持文本资料、真实 Chroma、在线 Embedding 与 HTTP 重排。可选本地 RAG 镜像在独立虚拟环境安装 MinerU/Transformers/PyTorch，通过独立进程运行；不把这些包混入 Web Python 环境。PDF 模型需在交付环境预下载，Windows 的解释器和 MinerU 配置不可直接复制到 Linux 使用。

## 启动与迁移

固定顺序：构建镜像 → 启动 MySQL/Redis 并等待就绪 → 一次性容器执行 Alembic upgrade head → 启动 backend/frontend 并等待健康 → 功能验收。应用不自动建表。升级重复同样的迁移步骤；迁移失败时不能宣告启动成功。

健康接口维持现有存活语义，不承诺模型或数据库可用。验收另检查迁移版本、真实 API、Redis、SSE 代理与持久化；不为健康探针发送付费模型请求。

## 验收边界

验收使用独立 Compose 项目、空卷、独立端口与专用配置文件，不加载业务 .env。用可追踪的 HTTP 模型/Embedding/重排替身验证部署连通性、流式代理和工具协议；使用真实 MySQL、Redis、Chroma 和应用。覆盖聊天历史、检索来源、工具状态、预览/明确确认/幂等、资源权限、非法参数、外部依赖失败，以及容器重建后的恢复。

专用 MySQL/Redis 集成测试使用验收数据库（名称以 _test 结尾）与 Redis 的独立 DB。不得用开发业务库运行这些测试，不使用 FLUSHALL。验证后停止验收栈，保留或删除仅属于该验收项目的卷，记录清理结果。

验收记录区分实际运行、仅提供配置及尚未验收；真实供应商另由 [在线验收](../implementation-online.md) 记录，目前 9 组功能场景通过。Docker 干净卷复现不等同于已经在另一台实体机器执行；可选 local-rag Linux 镜像仍待构建和真实运行验收。
