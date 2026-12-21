# 用户画像聚合提取 Implementation Plan

> 按用户要求在当前工作区顺序执行，不启用子代理，不自动提交；保留已有暂存变更。

**Goal:** 每成功提交五次情景摘要自动提取一次开放类别画像。

**Architecture:** 情景摘要与持久化画像任务分离。SQL 用户锁负责五批分组和幂等，模型与向量适配器在事务外运行，最终 SQL 决定画像可见性。

**Tech Stack:** FastAPI、SQLAlchemy、Alembic、Pydantic、Vue 3、pytest。

**Spec:** [画像设计](../../design/profile-memory-cadence.md)。

## 全局约束

固定五批/二十五条；服务端身份；三次重试；不改真实 .env/业务数据、不调用付费模型。新增行为先失败测试再实现。

## 任务

- [x] 新增 backend/tests/test_memory_profiles.py：前四批无任务、第五批唯一任务、十批两组、跨会话、空结果和失败不影响摘要；首跑5 failed/4 passed，缺失行为已复现后实现。
- [x] backend/app/models/memory.py 与 migrations/versions/0008_profile_memory.py：新增画像任务及摘要/记录关联；隔离SQLite upgrade/downgrade/重入保留数据，MySQL离线SQL通过，未迁移现有业务库。
- [x] backend/app/repositories/memory_profiles.py：用户锁内固定五批、租约领取、来源归属/hash、草稿复用、向量阶段与最终偏好冲突复核；情景 commit_archive 调用 enqueue。
- [x] schemas/memory.py、services/memory_preferences.py、adapters/memory_extraction.py与profile_extraction.py：情景仅摘要，独立ProfileDraft，开放类别与25条来源，安全错误分类；真实SDK HTTP替身验证。
- [x] services/memory_profiles.py、services/chat.py、main.py、cli/memory.py：回答后画像维护，父预算、失败/取消恢复及process-profiles/dry-run；profile安全活动；CLI只读零依赖测试。
- [x] frontend/src/services/memory.ts、MemoryPanel.vue、MemoryActivity.vue：开放类别显示、更正/删除、活动解码；52项前端测试及生产构建通过。
- [x] 更新旧测试中的每批画像假设和历史迁移head；最终后端734 passed/8 skipped/13 warnings（238.19秒），前端52 passed及构建、Compose配置、源码head0008、17份本地文档链接/diff检查通过；PRD、技术方案、部署、实施记录及MCP交接已同步。真实模型质量、独立MySQL/Redis/浏览器验收未新增，业务库未迁移。
