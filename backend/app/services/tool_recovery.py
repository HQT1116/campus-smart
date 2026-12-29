"""Shared classification and bounded retry policy for tool reads."""
import asyncio
from time import monotonic

from app.core.errors import AppError


# A logical tool call may retry these transient read failures. The caller still
# owns the run budget and deadline; this helper never extends either one.
TRANSIENT_READ_ERRORS = frozenset({
    'TOOL_TIMEOUT', 'TOOL_DEPENDENCY_ERROR', 'MCP_SERVER_UNAVAILABLE',
    'MCP_CONTEXT_UNAVAILABLE',
    'MCP_RESULT_INVALID', 'PAPER_RATE_LIMITED', 'PAPER_UPSTREAM_UNAVAILABLE',
    'PAPER_RESPONSE_INVALID', 'RAG_TIMEOUT', 'EMBEDDING_TIMEOUT',
    'EMBEDDING_UNAVAILABLE',
})

INVALID_INPUT_ERRORS = frozenset({
    'TOOL_ARGUMENTS_INVALID', 'PAPER_QUERY_INVALID', 'TASK_BINDING_INVALID',
    'PAPER_NOT_FOUND', 'VENUE_NOT_FOUND', 'VALIDATION_ERROR', 'SLOT_UNAVAILABLE',
    'PAPER_RESULT_LIMIT', 'TOOL_RESULT_LIMIT', 'MCP_RESULT_LIMIT',
})


def recoverability(code: str, *, write: bool = False) -> str:
    if code in INVALID_INPUT_ERRORS:
        return 'invalid_input'
    if write:
        return 'non_retryable'
    if code in TRANSIENT_READ_ERRORS:
        return 'retryable_read'
    return 'fatal'


def safe_error(exc: BaseException, *, attempts: int = 1, write: bool = False) -> dict[str, object]:
    code = exc.code if isinstance(exc, AppError) else (
        'TOOL_TIMEOUT' if isinstance(exc, TimeoutError) else 'TOOL_DEPENDENCY_ERROR')
    message = exc.message if isinstance(exc, AppError) else (
        '工具查询超时。' if isinstance(exc, TimeoutError) else '工具依赖暂时不可用。')
    details = getattr(exc, 'details', None)
    if isinstance(details, dict) and isinstance(details.get('attempts'), int):
        attempts = details['attempts']
    return {
        'code': code,
        'message': str(message)[:200],
        'recoverability': recoverability(code, write=write),
        'attempts': attempts,
    }


async def retry_read(operation, *, deadline: float, max_attempts: int, backoff_seconds: float, before_retry=None):
    """Run one read operation with bounded exponential backoff."""
    attempts = 0
    while True:
        attempts += 1
        try:
            return await operation(), attempts
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            code = exc.code if isinstance(exc, AppError) else (
                'TOOL_TIMEOUT' if isinstance(exc, TimeoutError) else 'TOOL_DEPENDENCY_ERROR')
            if code not in TRANSIENT_READ_ERRORS or attempts >= max_attempts:
                if isinstance(exc, AppError):
                    exc.details = {**(exc.details or {}), 'attempts': attempts}
                raise
            delay = backoff_seconds * (2 ** (attempts - 1))
            remaining = deadline - monotonic()
            if remaining <= delay:
                if isinstance(exc, AppError):
                    exc.details = {**(exc.details or {}), 'attempts': attempts}
                raise
            if before_retry is not None:
                try:
                    await before_retry()
                except Exception:
                    if isinstance(exc, AppError):
                        exc.details = {**(exc.details or {}), 'attempts': attempts}
                    raise exc
            await asyncio.sleep(delay)
