"""Fixed whitelist with strict boundaries, ownership, timeout and durable audit."""
import asyncio
import json
import logging
from time import monotonic

from pydantic import ValidationError

from app.core.errors import AppError
from app.schemas.tools import EmptyArguments, AvailabilityArguments
from app.schemas.business import ReservationSlots, BillSlots, BusinessPreviewResult, ClarificationResult
from app.services.tool_recovery import retry_read
from app.services.run_budget import current_budget
from app.services.agent_results import canonical

log = logging.getLogger(__name__)
REGISTRY = {
    'list_venues': (EmptyArguments, '查询模拟校园场馆列表和编号。'),
    'check_availability': (AvailabilityArguments, '查询指定场馆和明确日期的模拟空闲时间；缺参数先追问。'),
    'list_bills': (EmptyArguments, '仅查询当前用户自己的模拟账单，不接受身份参数。'),
    'list_reservations': (EmptyArguments, '仅查询当前用户自己的模拟预约。'),
    'preview_reservation': (ReservationSlots, '保存模拟预约草稿并补全槽位；缺字段返回 missing_fields，齐全时生成待用户按钮确认的预览。支持 gym-a/court-b，单个时段 18:00-19:00 或 19:00-20:00。新预约用 reset=true。不能执行预约。'),
    'preview_bill': (BillSlots, '保存模拟账单草稿并补全槽位；齐全生成待用户按钮确认的预览。类型 facility_fee/utilities/other，金额最多两位小数，截止日期不得早于当天。新账单用 reset=true。不能创建账单。'),
}


class ToolExecutor:
    def __init__(self, business, audit, settings, workflow=None, gateway=None):
        self.business, self.audit, self.settings = business, audit, settings
        self.workflow = workflow
        self.gateway = gateway

    def definitions(self, policy=None):
        return [{'type': 'function', 'function': {'name': name, 'description': description,
                 'parameters': schema.model_json_schema()}} for name, (schema, description) in REGISTRY.items()
                if policy is None or name in policy.allowed_tools]

    async def execute(self, context, request, emit, *, policy=None, quota=None, gateway_context=None, read_reserved=False):
        if self.gateway is not None:
            from app.schemas.mcp import GatewayCallContext
            budget = current_budget.get()
            call = gateway_context or GatewayCallContext(context, min(monotonic()+self.settings.tool_timeout_seconds,
                budget.deadline if budget else float('inf')), budget=budget)
            return (await self.gateway.invoke(call, request, emit, policy=policy, quota=quota)).data
        if quota is not None:
            await quota.reserve()
        name = request.name if request.name in REGISTRY else 'unregistered'
        permitted = set(REGISTRY[request.name][0].model_fields) if request.name in REGISTRY else set()
        summary = {'fields': sorted(set(request.arguments) & permitted),
                   'bytes': len(json.dumps(request.arguments, ensure_ascii=False).encode('utf-8'))}
        try:
            row = await self.audit.start(context, name, summary)  # Never query if audit/authorization fails.
        except AppError:
            raise
        except Exception:
            raise AppError('TOOL_AUDIT_UNAVAILABLE','工具审计暂时不可用，本轮已停止。',503) from None
        started = monotonic()
        status, code, error_type, result_summary = 'failed', None, None, None
        failure, result = None, None
        try:
            await emit('tool_start', row)
            if request.name not in REGISTRY or (policy is not None and request.name not in policy.allowed_tools):
                raise AppError('TOOL_NOT_ALLOWED', '该工具未开放。', 400)
            try:
                arguments = REGISTRY[request.name][0].model_validate(request.arguments)
            except ValidationError:
                raise AppError('TOOL_ARGUMENTS_INVALID', '工具参数不符合要求，请补充场馆和有效日期。', 400) from None
            async def operation():
                if request.name == 'list_venues':
                    return await self.business.list_venues()
                if request.name == 'check_availability':
                    return await self.business.check_availability(arguments.venue_id, arguments.date)
                if request.name == 'list_bills':
                    return await (self.business.runtime_bills(context.user_id) if getattr(context,'step_no',None) is not None
                                  else self.business.list_bills(context.user_id))
                if request.name == 'list_reservations':
                    return await (self.business.runtime_reservations(context.user_id) if getattr(context,'step_no',None) is not None
                                  else self.business.list_reservations(context.user_id))
                if self.workflow is None:
                    raise AppError('TOOL_DEPENDENCY_ERROR', '校园服务暂时不可用。', 503)
                value = await self.workflow.prepare(context.user_id,
                    'reservation' if request.name == 'preview_reservation' else 'bill',
                    arguments.model_dump(exclude={'reset'},exclude_none=True),context.conversation_id,
                    context=context, reset=arguments.reset)
                output = ClarificationResult if value.get('status') == 'needs_clarification' else BusinessPreviewResult
                return output.model_validate(value).model_dump()
            async with asyncio.timeout(self.settings.tool_timeout_seconds):
                if request.name.startswith('preview_'):
                    result = await operation()
                else:
                    budget = current_budget.get()
                    read_key = canonical([context.user_id, context.conversation_id, request.name, arguments.model_dump()]) if budget is not None else None
                    if read_key is not None and not read_reserved:
                        await budget.reserve_read(read_key)
                    async def reserve_physical_retry():
                        if read_key is not None:
                            await budget.reserve_read(read_key)

                    result, _ = await retry_read(operation, deadline=monotonic()+self.settings.tool_timeout_seconds,
                        max_attempts=self.settings.tool_retry_max_attempts,
                        backoff_seconds=self.settings.tool_retry_backoff_seconds,
                        before_retry=reserve_physical_retry if read_key is not None else None)
                    if read_key is not None:
                        await budget.finish_read(read_key, True)
            serialized = json.dumps(result, ensure_ascii=False, allow_nan=False)
            if len(serialized.encode('utf-8')) > self.settings.tool_result_max_bytes:
                raise AppError('TOOL_RESULT_LIMIT', '查询结果超过本轮容量，请缩小查询范围。', 503)
            result_summary = {'item_count': len(result.get('items', result.get('slots', [])))}
            if request.name in ('preview_reservation','preview_bill') and result.get('status') == 'pending_confirmation':
                result_summary['preview_id'] = result['preview_id']
            status = 'succeeded'
        except asyncio.CancelledError:
            status, code, error_type = 'interrupted', 'TOOL_INTERRUPTED', 'CancelledError'
            raise
        except Exception as exc:
            error_type = type(exc).__name__
            safe_errors = {
                'TOOL_NOT_ALLOWED': ('该工具未开放。', 400),
                'TOOL_ARGUMENTS_INVALID': ('工具参数不符合要求，请补充场馆和有效日期。', 400),
                'TOOL_RESULT_LIMIT': ('查询结果超过本轮容量，请缩小查询范围。', 503),
                'VENUE_NOT_FOUND': ('场馆不存在。', 404),
                'VALIDATION_ERROR': ('业务参数无效，请检查日期、开放时段、类型和金额。',400),
                'SLOT_UNAVAILABLE': ('该模拟时段已被预约，请选择其他时段。',409),
            }
            if isinstance(exc, AppError) and exc.code in safe_errors:
                message, http_status = safe_errors[exc.code]
                failure = AppError(exc.code, message, http_status)
            elif getattr(context,'step_no',None) is not None and isinstance(exc,AppError) and exc.code in ('RESOURCE_FORBIDDEN','RUN_EXPIRED','CONVERSATION_NOT_FOUND'):
                failure=exc
            else:
                failure = AppError('TOOL_TIMEOUT' if isinstance(exc, TimeoutError) else 'TOOL_DEPENDENCY_ERROR',
                    '工具查询超时。' if isinstance(exc, TimeoutError) else '校园模拟查询暂时不可用。', 503)
            code = failure.code
            status = 'blocked' if code in ('TOOL_NOT_ALLOWED', 'TOOL_ARGUMENTS_INVALID') else 'failed'
        finally:
            elapsed = round((monotonic() - started) * 1000)
            async def finish():
                async with asyncio.timeout(5):
                    return await self.audit.finish(context, row['tool_call_id'], status, elapsed,
                        code=code, error_type=error_type, result_summary=result_summary)
            cleanup = asyncio.create_task(finish())
            try:
                row = await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                await cleanup
                raise
            except Exception:
                raise AppError('TOOL_AUDIT_UNAVAILABLE','工具审计暂时不可用，本轮已停止。',503) from None
            log.info('tool_call run_id=%s tool_call_id=%s tool=%s status=%s elapsed_ms=%d error_code=%s error_type=%s',
                     context.run_id, row['tool_call_id'], name, status, elapsed, code, error_type)
        await emit('tool_result', row)
        if failure:
            raise failure
        return result
