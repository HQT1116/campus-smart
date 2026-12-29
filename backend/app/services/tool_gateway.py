"""Platform execution policy and one durable audit per MCP invocation."""
import asyncio
import json
import logging
from time import monotonic, time
from uuid import uuid4
from pydantic import ValidationError
from app.core.errors import AppError, current_request_id
from app.schemas.mcp import GatewayResult, Invocation
from app.services.tool_registry import contracts
from app.adapters.mcp_context import arguments_digest
from app.services.tool_recovery import retry_read

log = logging.getLogger(__name__)


class ToolGateway:
    def __init__(self, client, store, audit, settings):
        self.client, self.store, self.audit, self.settings = client, store, audit, settings

    async def invoke(self, call, request, emit, *, policy=None, quota=None, history=None):
        context = call.context
        if quota is not None: await quota.reserve()
        contract = contracts.get(request.name)
        if call.budget is not None and not call.action_reserved:
            await call.budget.reserve_action()
        permitted = set(contract.input_type.model_fields) if contract else set()
        summary = {'fields': sorted(set(request.arguments) & permitted),
            'bytes':len(json.dumps(request.arguments, ensure_ascii=False).encode())}
        try:
            row = await self.audit.start(context, request.name if contract else 'unregistered', summary)
        except AppError: raise
        except Exception:
            raise AppError('TOOL_AUDIT_UNAVAILABLE', '工具审计暂时不可用。', 503) from None
        started = monotonic()
        status, code, error_type, result_summary = 'failed', None, None, None
        failure, data = None, None
        try:
            await emit('tool_start', row)
            if contract is None or (policy is not None and request.name not in policy.allowed_tools):
                raise AppError('TOOL_NOT_ALLOWED', '该工具未开放。', 400)
            if call.agent_id is not None:
                from app.schemas.agent import AGENT_TOOLS
                allowed = frozenset({'knowledge_search','knowledge_read'}) if call.agent_id == 'knowledge_agent' else frozenset({'search_papers','get_paper'}) if call.agent_id == 'academic_agent' else AGENT_TOOLS.get(call.agent_id, frozenset())
                if request.name not in allowed:
                    raise AppError('TOOL_NOT_ALLOWED', '该 Agent 没有对应工具权限。', 400)
            if call.purpose is not None:
                from app.schemas.agent_runtime import PURPOSES
                allowed = frozenset({'knowledge_search','knowledge_read'}) if call.purpose == 'retrieve_evidence' else frozenset({'search_papers','get_paper'}) if call.purpose == 'research_papers' else PURPOSES.get(call.purpose, (None, frozenset()))[1]
                if request.name not in allowed:
                    raise AppError('TOOL_NOT_ALLOWED', '该任务没有对应工具权限。', 400)
            try: arguments = contract.input_type.model_validate(request.arguments).model_dump()
            except ValidationError:
                raise AppError('TOOL_ARGUMENTS_INVALID', '工具参数不符合要求。', 400) from None
            projection = 'runtime_v1' if getattr(context, 'step_no', None) is not None else 'legacy_v1'
            read_key = None
            if call.budget is not None:
                if contract.effects == 'preview':
                    await call.budget.reserve_preview(request.name)
                else:
                    read_key = arguments_digest([context.user_id, context.conversation_id, request.name, arguments])
                    await call.budget.reserve_read(read_key)
            working_history = []
            if request.name == 'knowledge_search' and self.settings.rag_rewrite_enabled:
                working_history = [dict(role=row['role'], content=row['content']) for row in (history or [])
                    if isinstance(row, dict) and row.get('role') in ('user', 'assistant') and isinstance(row.get('content'), str)][-8:]
                while len(json.dumps(working_history, ensure_ascii=False).encode()) > 4000: working_history.pop(0)
            if working_history:
                if call.budget is None:
                    raise AppError('ORCHESTRATION_BUDGET_EXHAUSTED', '检索改写缺少父运行预算。', 503)
                await call.budget.reserve_llm()
            timeout = self.settings.mcp_knowledge_timeout_seconds if contract.server_id == 'knowledge' else self.settings.academic_tool_timeout_seconds if contract.server_id == 'academic' else self.settings.tool_timeout_seconds
            deadline = min(call.deadline, monotonic()+timeout)
            async with asyncio.timeout_at(deadline):
                await self.client.discover(contract.server_id, deadline=deadline)
                async def operation():
                    ticket = await self.store.issue(Invocation(server_id=contract.server_id, name=request.name,
                        arguments_digest=arguments_digest(arguments), context={} if contract.server_id == 'academic' else context.model_dump(),
                        tool_call_id=row['tool_call_id'], projection_mode=projection,
                        expires_at=time()+min(self.settings.mcp_ticket_ttl_seconds, max(0, deadline-monotonic())),
                        request_id=current_request_id.get() or str(uuid4()), working_history=working_history, rewrite_reserved=bool(working_history)))
                    try:
                        return await self.client.call(contract.server_id, request.name, arguments, ticket=ticket, deadline=deadline, projection=projection)
                    finally:
                        try:
                            await self.store.cancel(ticket)
                        except AppError:
                            log.warning('mcp_ticket_cleanup_unavailable tool_call_id=%s', row['tool_call_id'])
                if contract.effects == 'preview':
                    data = await operation()
                else:
                    async def reserve_physical_retry():
                        if read_key is not None:
                            await call.budget.reserve_read(read_key)

                    data, _ = await retry_read(operation, deadline=deadline,
                        # ReadAttemptLedger allows at most two executions of
                        # one normalized read in a parent run.
                        max_attempts=min(self.settings.tool_retry_max_attempts, 2 if read_key is not None else self.settings.tool_retry_max_attempts),
                        backoff_seconds=self.settings.tool_retry_backoff_seconds,
                        before_retry=reserve_physical_retry if read_key is not None else None)
                await self.audit.authorize_invocation(context, row['tool_call_id'], request.name)
                if read_key is not None: await call.budget.finish_read(read_key, True)
            result_summary = {'server_id':contract.server_id, 'contract_version':1, 'cache_status':'disabled',
                'item_count':len(data.get('items', data.get('slots', [])))}
            result_summary['cache_status'] = data.get('cache_status','disabled')
            if data.get('status') == 'pending_confirmation': result_summary['preview_id'] = data['preview_id']
            status = 'succeeded'
        except asyncio.CancelledError:
            status, code, error_type = 'interrupted', 'TOOL_INTERRUPTED', 'CancelledError'
            raise
        except Exception as exc:
            error_type = type(exc).__name__
            failure = exc if isinstance(exc, AppError) else AppError('TOOL_TIMEOUT' if isinstance(exc, TimeoutError) else 'TOOL_DEPENDENCY_ERROR',
                '工具查询超时。' if isinstance(exc, TimeoutError) else '领域工具处理失败。', 503)
            code = failure.code
            status = 'blocked' if code in ('TOOL_NOT_ALLOWED','TOOL_ARGUMENTS_INVALID') else 'failed'
        finally:
            async def settle():
                async with asyncio.timeout(5):
                    return await self.audit.finish(context, row['tool_call_id'], status, round((monotonic()-started)*1000),
                        code=code, error_type=error_type, result_summary=result_summary)
            cleanup = asyncio.create_task(settle())
            cancelled=False
            try:
                while not cleanup.done():
                    try: await asyncio.shield(cleanup)
                    except asyncio.CancelledError: cancelled=True
                row=cleanup.result()
            except Exception:
                raise AppError('TOOL_AUDIT_UNAVAILABLE', '工具审计暂时不可用。', 503) from None
            if cancelled: raise asyncio.CancelledError
        await emit('tool_result', row)
        if failure is not None: raise failure
        return GatewayResult(data, row['tool_call_id'])
