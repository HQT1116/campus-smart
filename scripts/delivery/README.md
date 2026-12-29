# 隔离交付验收

根目录运行 `python -s scripts/delivery/run.py`；受限网络可加 `--registry-prefix public.ecr.aws/docker/library/`，已有镜像可加 `--skip-build`。安装/容器限制见 [运行手册](../../docs/deployment.md)，历史通过与未验项见 [验证记录](../../docs/implementation.md)。

| 文件 | 职责 |
| --- | --- |
| acceptance.env | 可公开假配置，与业务.env分离 |
| provider.py | 无外部调用的模型/Embedding/重排HTTP替身 |
| compose.acceptance.yml | 在主Compose上增加验收替身和隔离配置 |
| run.py | 随机campus-delivery-*项目、迁移/导入/代理/业务/恢复检查与清理 |

默认端口13317/16389/18017/18087，数据库为专用*_test，新命名卷。端口占用退出，不停用户服务。报告位于忽略目录.data/delivery/<project>/，含result.json和compose.log；默认清理自己创建的容器/网络/卷，保留报告。--keep保留独立栈供排查，后续清理须核对报告中的项目名，并携带同一env-file及两个-f配置，禁止清理无关项目。

覆盖干净/重复迁移、发布与来源、真实SQL/Redis/Chroma、nginx SSE、工具预览/明确确认/幂等/权限、应用重建和数据服务重启。固定向量/HTTP替身只验证协议与恢复，不代表真实语义质量/在线供应商。当前主Compose没有四个MCP Server，optional local-rag也有独立构建验收缺口；不能从旧默认栈通过推定新增能力全部可容器交付。
