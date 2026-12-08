# 场馆与账单工具设计

工具分为查询和写入。查询可有限超时/重试；写入必须经过 preview/confirm、权限检查、业务校验和幂等键，不得无条件重试。

场馆工具提供 list_venues、check_availability、preview_reservation、confirm_reservation；账单工具提供 list_bills、preview_bill、confirm_bill。所有调用记录工具名、参数摘要、耗时、状态和错误类型。

首版数据为模拟存储，接口和服务层不依赖前端页面，后续可替换为真实校园系统适配器。

实现状态（2026-12-08）：`list_venues`、`check_availability`、`preview_reservation`、`confirm_reservation`、`list_bills`、`preview_bill`、`confirm_bill` 这些 Agent 工具尚未实现。当前只有 `backend/app/api/demo.py` 中的内存 HTTP 接口（`/venues`、`/venues/{id}/availability`、`/reservations/preview|confirm`、`/bills`、`/bills/preview|confirm`），无持久化、无 Agent 调用、无审计记录，且 `GET /reservations` 不存在。
