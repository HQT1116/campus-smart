"""Independent online embedding adapter; never falls back to the chat model."""
import logging
import math

import httpx
from openai import AsyncOpenAI, APIStatusError, APIConnectionError, APITimeoutError
from app.core.errors import AppError

log = logging.getLogger(__name__)


def _cause(exc, depth=4):
    """Short cause-chain summary for diagnostics; never includes request payloads or secrets."""
    parts = []
    seen = 0
    cause = exc.__cause__ or exc.__context__
    while cause is not None and seen < depth:
        parts.append(f'cause_type={type(cause).__name__} cause_message={str(cause)[:300]}')
        cause = cause.__cause__ or cause.__context__
        seen += 1
    return ' '.join(parts) if parts else 'cause_type=None'


class OpenAIEmbedding:
    def __init__(self, settings, http_client=None):
        self.settings = settings
        if not settings.embedding_configured:
            raise AppError('RAG_NOT_CONFIGURED', '资料向量化服务尚未配置。', 503)
        kwargs = {'http_client': http_client} if http_client is not None else {}
        self.client = AsyncOpenAI(api_key=settings.embedding_api_key.get_secret_value(),
            base_url=settings.embedding_base_url, max_retries=0,
            timeout=httpx.Timeout(settings.embedding_timeout_seconds), **kwargs)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts or any(not isinstance(text, str) or not text.strip() for text in texts):
            raise AppError('EMBEDDING_INPUT_INVALID', '向量化输入必须是非空文本。', 422)
        result = []
        try:
            for start in range(0, len(texts), self.settings.embedding_batch_size):
                batch = texts[start:start + self.settings.embedding_batch_size]
                options = {'dimensions': self.settings.embedding_dimensions} if self.settings.embedding_send_dimensions else {}
                response = await self.client.embeddings.create(model=self.settings.embedding_model,
                    input=batch, encoding_format='float', **options)
                raw = response.model_dump()
                data = raw.get('data')
                if not isinstance(data, list) or len(data) != len(batch):
                    raise ValueError('Invalid result count')
                indexed = {}
                for item in data:
                    index, vector = item.get('index'), item.get('embedding')
                    if type(index) is not int or index not in range(len(batch)) or index in indexed:
                        raise ValueError('Invalid embedding index')
                    if (not isinstance(vector, list) or len(vector) != self.settings.embedding_dimensions or
                        any(type(value) not in (float, int) or not math.isfinite(value) for value in vector) or
                        not any(value != 0 for value in vector)):
                        raise ValueError('Invalid embedding values')
                    indexed[index] = [float(value) for value in vector]
                result.extend(indexed[index] for index in range(len(batch)))
        except APITimeoutError as exc:
            log.warning('embedding_call_failed code=EMBEDDING_TIMEOUT error_type=%s timeout_seconds=%s %s',
                        type(exc).__name__, self.settings.embedding_timeout_seconds, _cause(exc))
            raise AppError('EMBEDDING_TIMEOUT', '资料向量化服务响应超时。', 503) from None
        except APIConnectionError as exc:
            log.warning('embedding_call_failed code=EMBEDDING_UNAVAILABLE error_type=%s error_message=%s %s',
                        type(exc).__name__, str(exc)[:300], _cause(exc))
            raise AppError('EMBEDDING_UNAVAILABLE', '暂时无法连接资料向量化服务。', 503) from None
        except APIStatusError as exc:
            if exc.status_code in (401, 403):
                code = 'EMBEDDING_AUTH_ERROR'
            elif exc.status_code == 429:
                code = 'EMBEDDING_RATE_LIMITED'
            elif exc.status_code >= 500:
                code = 'EMBEDDING_UNAVAILABLE'
            else:
                code = 'EMBEDDING_REQUEST_REJECTED'
            log.warning('embedding_call_failed code=%s status_code=%s error_type=%s',
                        code, exc.status_code, type(exc).__name__)
            raise AppError(code, '资料向量化服务暂时不可用，请检查配置或稍后重试。', 503) from None
        except (ValueError, TypeError, AttributeError, KeyError) as exc:
            log.warning('embedding_call_failed code=EMBEDDING_RESPONSE_INVALID error_type=%s error_message=%s',
                        type(exc).__name__, str(exc)[:300])
            raise AppError('EMBEDDING_RESPONSE_INVALID', '资料向量化服务返回了无效响应。', 503) from None
        return result

    async def close(self):
        await self.client.close()
