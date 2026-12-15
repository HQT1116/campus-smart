# 隔离交付验收

从仓库根目录运行 python -s scripts/delivery/run.py；网络受限时添加 --registry-prefix public.ecr.aws/docker/library/，需要提速安装时在当前终端设置 PIP_INDEX_URL。已构建镜像可使用 --skip-build。主流程与限制见 [部署文档](../../docs/deployment.md)。

- acceptance.env 是可公开的假配置，与开发 .env 分离。
- provider.py 是无外部调用的 HTTP 模型/Embedding/重排替身，仅验收 overlay 启用。
- compose.acceptance.yml 增加替身服务，复用主 Compose 的真实应用和数据服务。
- run.py 分配随机项目名，验证迁移、导入、代理、业务和恢复，退出时仅清理本次项目。

默认使用端口 13317/16389/18017/18087，不改已有业务服务。运行结果位于忽略目录 .data/delivery/<project>/。如使用 --keep，手动清理必须带报告中的 -p 项目名、--env-file scripts/delivery/acceptance.env 和两个 -f 文件；不要清理 campus-smart 或无关 Redis。

HTTP 替身和二维以上的固定向量只验证功能与协议，不代表真实语义质量或在线供应商验收。
