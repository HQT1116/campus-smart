from pathlib import Path
from typing import Literal
import hashlib
import json
import math
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")
    app_env: str = "development"
    mysql_url: str = ""
    redis_url: str = ""
    llm_base_url: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = ""
    llm_context_window: int = Field(default=32768, ge=4096)
    llm_extra_body: dict = Field(default_factory=dict)
    memory_ttl_seconds: int = Field(default=1800, ge=1)
    memory_max_messages: int = Field(default=16, ge=2)
    memory_recent_turns: int = Field(default=4, ge=1)
    chat_input_token_budget: int = Field(default=8192, ge=256)
    chat_output_max_tokens: int = Field(default=2048, ge=1)
    chat_single_input_max_tokens: int = Field(default=4000, ge=1)
    chat_token_reserve: int = Field(default=1024, ge=128)
    memory_summary_trigger_tokens: int = Field(default=6000, ge=1)
    memory_summary_trigger_messages: int = Field(default=12, ge=2)
    memory_summary_max_tokens: int = Field(default=512, ge=1)
    memory_summary_timeout_seconds: float = Field(default=5, gt=0)
    three_level_memory_enabled: bool = False
    memory_compaction_trigger_messages: int = Field(default=15,ge=15,le=15)
    memory_compaction_batch_messages: int = Field(default=5,ge=5,le=5)
    memory_compaction_timeout_seconds: float = Field(default=12,gt=0,allow_inf_nan=False)
    memory_compaction_llm_timeout_seconds: float = Field(default=8,gt=0,allow_inf_nan=False)
    memory_compaction_input_max_tokens: int = Field(default=24000,ge=512)
    memory_compaction_output_max_tokens: int = Field(default=1536,ge=128)
    memory_episode_max_tokens: int = Field(default=512,ge=64)
    memory_max_preference_candidates: int = Field(default=3,ge=0,le=3)
    memory_search_timeout_seconds: float = Field(default=5,gt=0,allow_inf_nan=False)
    memory_search_max_calls_per_run: int = Field(default=8,ge=1,le=8)
    memory_search_per_consumer: int = Field(default=2,ge=1,le=2)
    memory_source_per_consumer: int = Field(default=2,ge=1,le=2)
    memory_source_max_calls_per_run: int = Field(default=4,ge=1,le=4)
    memory_source_max_tokens: int = Field(default=2400,ge=1024,le=4000)
    memory_source_timeout_seconds: float = Field(default=3,gt=0,le=5,allow_inf_nan=False)
    memory_history_per_consumer: int = Field(default=4,ge=1,le=4)
    memory_history_max_calls_per_run: int = Field(default=8,ge=1,le=8)
    memory_history_max_tokens: int = Field(default=8000,ge=1024,le=16000)
    memory_history_timeout_seconds: float = Field(default=3,gt=0,le=5,allow_inf_nan=False)
    memory_retrieval_per_consumer: int = Field(default=4,ge=1,le=4)
    memory_retrieval_max_calls_per_run: int = Field(default=8,ge=1,le=8)
    memory_retrieval_max_tokens: int = Field(default=8000,ge=1024,le=16000)
    memory_retrieval_timeout_seconds: float = Field(default=5,gt=0,le=10,allow_inf_nan=False)
    memory_recall_decision_timeout_seconds: float = Field(default=3,gt=0,allow_inf_nan=False)
    memory_recall_max_output_tokens: int = Field(default=768,ge=64)
    memory_search_top_k: int = Field(default=3,ge=1,le=3)
    memory_search_candidates: int = Field(default=12,ge=3,le=12)
    memory_search_max_tokens: int = Field(default=1200,ge=64)
    memory_max_cosine_distance: float = Field(default=.50,ge=0,le=2,allow_inf_nan=False)
    memory_preference_min_confidence: float = Field(default=.80,ge=0,le=1,allow_inf_nan=False)
    memory_episode_retention_days: int = Field(default=180,ge=1)
    memory_preference_retention_days: int = Field(default=365,ge=1)
    memory_chroma_persist_dir: Path = ROOT / '.data/memory/chroma'
    chat_total_timeout_seconds: float = Field(default=120, gt=0)
    run_lease_seconds: int = Field(default=150, ge=1)
    llm_connect_timeout_seconds: float = Field(default=5, gt=0)
    llm_read_timeout_seconds: float = Field(default=30, gt=0)
    redis_connect_timeout_seconds: float = Field(default=1, gt=0)
    redis_socket_timeout_seconds: float = Field(default=1, gt=0)
    checkpoint_interval_seconds: float = Field(default=1, gt=0)
    checkpoint_characters: int = Field(default=1024, ge=1)
    intent_enabled: bool = False
    intent_timeout_seconds: float = Field(default=5, gt=0, le=30, allow_inf_nan=False)
    intent_llm_timeout_seconds: float = Field(default=3.5, gt=0, le=20, allow_inf_nan=False)
    intent_semantic_timeout_seconds: float = Field(default=2, gt=0, le=10, allow_inf_nan=False)
    intent_min_confidence: float = Field(default=0.70, gt=0, le=1, allow_inf_nan=False)
    intent_input_max_tokens: int = Field(default=6000, ge=256)
    agent_enabled: bool = False
    multi_agent_enabled: bool = False
    planner_loop_enabled: bool = False
    runtime_input_max_tokens: int = Field(default=24000,ge=4096,le=96000)
    planner_max_rounds: int = Field(default=3,ge=1,le=3)
    planner_max_total_tasks: int = Field(default=8,ge=1,le=8)
    planner_max_tasks_per_round: int = Field(default=4,ge=1,le=4)
    planner_review_timeout_seconds: float = Field(default=8,gt=0,le=15,allow_inf_nan=False)
    planner_compose_timeout_seconds: float = Field(default=12,gt=0,le=20,allow_inf_nan=False)
    react_max_steps: int = Field(default=4,ge=1,le=5)
    react_max_retrievals: int = Field(default=2,ge=1,le=2)
    orchestration_max_tool_calls: int = Field(default=16,ge=1,le=16)
    orchestration_max_llm_calls: int = Field(default=40,ge=1,le=40)
    orchestration_finalize_reserve_seconds: float = Field(default=8,ge=5,allow_inf_nan=False)
    multi_agent_max_tasks: int = Field(default=4,ge=2,le=4)
    multi_agent_max_concurrency: int = Field(default=2,ge=1,le=4)
    planner_timeout_seconds: float = Field(default=8,gt=0,le=15,allow_inf_nan=False)
    planner_input_max_tokens: int = Field(default=6000,ge=256)
    planner_output_max_tokens: int = Field(default=2048,ge=256,le=4096)
    multi_agent_task_timeout_seconds: float = Field(default=35,gt=0,le=60,allow_inf_nan=False)
    multi_agent_max_tool_calls: int = Field(default=8,ge=1,le=16)
    multi_agent_finalize_reserve_seconds: float = Field(default=5,ge=2,allow_inf_nan=False)
    agent_max_steps: int = Field(default=3, ge=1, le=5)
    agent_max_tool_calls: int = Field(default=4, ge=1, le=8)
    agent_timeout_seconds: float = Field(default=30, gt=0, le=60)
    tool_timeout_seconds: float = Field(default=5, gt=0, le=10)
    tool_retry_max_attempts: int = Field(default=3, ge=1, le=4)
    tool_retry_backoff_seconds: float = Field(default=.5, ge=0, le=5, allow_inf_nan=False)
    tool_result_max_bytes: int = Field(default=12000, ge=256, le=32000)
    mcp_enabled: bool = False
    mcp_venue_url: str = 'http://127.0.0.1:8101/api/v1/mcp'
    mcp_billing_url: str = 'http://127.0.0.1:8102/api/v1/mcp'
    mcp_knowledge_url: str = 'http://127.0.0.1:8103/api/v1/mcp'
    mcp_academic_url: str = 'http://127.0.0.1:8104/api/v1/mcp'
    mcp_venue_service_token: SecretStr = Field(default=SecretStr(''), repr=False)
    mcp_billing_service_token: SecretStr = Field(default=SecretStr(''), repr=False)
    mcp_knowledge_service_token: SecretStr = Field(default=SecretStr(''), repr=False)
    mcp_academic_service_token: SecretStr = Field(default=SecretStr(''), repr=False)
    mcp_connect_timeout_seconds: float = Field(default=3, gt=0, le=10, allow_inf_nan=False)
    mcp_discovery_ttl_seconds: int = Field(default=300, ge=1, le=300)
    mcp_ticket_ttl_seconds: int = Field(default=45, ge=1, le=45)
    mcp_max_in_flight_per_server: int = Field(default=2, ge=1, le=2)
    mcp_server_max_in_flight: int = Field(default=8, ge=1, le=8)
    mcp_wire_max_bytes: int = Field(default=65536, ge=1024, le=65536)
    mcp_knowledge_timeout_seconds: float = Field(default=15, gt=0, le=20, allow_inf_nan=False)
    mcp_knowledge_import_max_bytes: int = Field(default=20 * 1024 * 1024, ge=1024, le=50 * 1024 * 1024)
    mcp_knowledge_import_timeout_seconds: float = Field(default=900, gt=0, le=1800, allow_inf_nan=False)
    academic_enabled: bool = False
    academic_tool_timeout_seconds: float = Field(default=20, gt=0, le=20, allow_inf_nan=False)
    academic_timeout_seconds: float = Field(default=60, gt=0, le=60, allow_inf_nan=False)
    academic_max_tool_calls: int = Field(default=3, ge=1, le=3)
    academic_result_max_bytes: int = Field(default=12000, ge=1024, le=12000)
    paper_search_cache_ttl_seconds: int = Field(default=900, ge=1, le=900)
    paper_version_cache_ttl_seconds: int = Field(default=86400, ge=1, le=86400)
    paper_latest_cache_ttl_seconds: int = Field(default=900, ge=1, le=900)
    paper_empty_cache_ttl_seconds: int = Field(default=60, ge=1, le=60)
    arxiv_min_interval_seconds: float = Field(default=3, ge=3, allow_inf_nan=False)
    arxiv_max_in_flight: Literal[1] = 1
    rag_enabled: bool = False
    rag_knowledge_base_id: str = "campus-public"
    rag_import_root: Path = ROOT / ".data/rag/import"
    rag_data_dir: Path = ROOT / ".data/rag"
    chroma_persist_dir: Path = ROOT / ".data/rag/chroma"
    embedding_provider: str = "openai_compatible"
    embedding_base_url: str = ""
    embedding_api_key: SecretStr = SecretStr("")
    embedding_model: str = ""
    embedding_dimensions: int = Field(default=1024, ge=1)
    embedding_send_dimensions: bool = False
    embedding_batch_size: int = Field(default=16, ge=1, le=128)
    embedding_timeout_seconds: float = Field(default=5, gt=0)
    rag_chunk_target_chars: int = Field(default=500, ge=20)
    rag_chunk_max_chars: int = Field(default=800, ge=20)
    rag_chunk_overlap_chars: int = Field(default=80, ge=0)
    rag_dense_top_n: int = Field(default=20, ge=1, le=100)
    rag_top_k: int = Field(default=5, ge=1, le=10)
    rag_max_cosine_distance: float | None = None
    rag_context_max_tokens: int = Field(default=2400, ge=64)
    rag_timeout_seconds: float = Field(default=12, gt=0)
    rag_import_timeout_seconds: float = Field(default=900, gt=0)
    rag_import_lease_seconds: int = Field(default=960, ge=1)
    rag_upload_max_bytes: int = Field(default=20 * 1024 * 1024, ge=1024, le=50 * 1024 * 1024)
    mineru_python: str = ''
    mineru_timeout_seconds: float = Field(default=300, gt=0)
    mineru_model_source: Literal['modelscope', 'huggingface', 'local'] = 'modelscope'
    mineru_model_revision: str = Field(default='local-v1', min_length=1, max_length=128)
    rag_rewrite_enabled: bool = False
    rag_rewrite_timeout_seconds: float = Field(default=3, gt=0, le=10)
    rag_bm25_enabled: bool = False
    rag_bm25_top_n: int = Field(default=20, ge=1, le=100)
    rag_bm25_min_score: float = Field(default=1.0, gt=0, allow_inf_nan=False)
    rag_bm25_min_coverage: float = Field(default=0.5, gt=0, le=1)
    rag_bm25_timeout_seconds: float = Field(default=3, gt=0, le=10)
    rag_rerank_enabled: bool = False
    rag_rerank_top_n: int = Field(default=30, ge=1, le=30)
    rerank_provider: Literal['http', 'local'] = 'http'
    rerank_base_url: str = ''
    rerank_api_key: SecretStr = SecretStr('')
    rerank_model: str = ''
    rerank_python: str = ''
    rerank_model_path: str = ''
    rerank_timeout_seconds: float = Field(default=3, gt=0, le=10)
    rerank_startup_timeout_seconds: float = Field(default=60, gt=0, le=120)
    rag_neighbors_enabled: bool = False
    rag_neighbor_max_chunks: int = Field(default=10, ge=1, le=10)
    knowledge_read_max_steps: int = Field(default=3, ge=1, le=3)
    knowledge_read_timeout_seconds: float = Field(default=12, gt=1, le=30, allow_inf_nan=False)
    knowledge_read_context_tokens: int = Field(default=4000, ge=512, le=12000)

    @field_validator('rag_import_root', 'rag_data_dir', 'chroma_persist_dir',
                     'memory_chroma_persist_dir', mode='before')
    @classmethod
    def resolve_project_paths(cls, value):
        """Resolve configured relative data paths from the repository root.

        The platform is commonly started from the project root while the
        Knowledge Server CLI is started from ``backend/``. Treating ``.data``
        as a process-current working directory made the two processes use
        different Chroma, MinerU config, and model-cache directories.
        """
        if value is None:
            return value
        path = Path(value)
        return path if path.is_absolute() else ROOT / path

    @field_validator('rag_max_cosine_distance', mode='before')
    @classmethod
    def optional_distance(cls, value):
        return None if value == '' else value

    @model_validator(mode="after")
    def validate_limits(self):
        from urllib.parse import urlsplit
        for domain in ('venue', 'billing', 'knowledge', 'academic'):
            endpoint = urlsplit(getattr(self, f'mcp_{domain}_url'))
            if (endpoint.scheme != 'http' or endpoint.hostname not in ('127.0.0.1', '::1', 'localhost')
                    or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment
                    or endpoint.path != '/api/v1/mcp'):
                raise ValueError('MCP endpoints require loopback HTTP /api/v1/mcp without credentials or query')
        if self.mcp_enabled:
            domains = ['venue', 'billing'] + (['knowledge'] if self.rag_enabled else []) + (['academic'] if self.academic_enabled else [])
            if not self.redis_url or any(not getattr(self, f'mcp_{domain}_service_token').get_secret_value() for domain in domains):
                raise ValueError('MCP requires Redis and independent per-domain service credentials')
            secrets = [getattr(self, f'mcp_{domain}_service_token').get_secret_value() for domain in domains]
            if len(set(secrets)) != len(secrets):
                raise ValueError('MCP service credentials must differ by domain')
        if self.academic_enabled and not (self.mcp_enabled and self.intent_enabled):
            raise ValueError('ACADEMIC_ENABLED requires MCP_ENABLED and INTENT_ENABLED')
        if self.three_level_memory_enabled:
            if not self.embedding_configured or not self.model_configured:
                raise ValueError('Three-level memory requires LLM and Embedding configuration')
            if self.memory_chroma_persist_dir.resolve() == self.chroma_persist_dir.resolve():
                raise ValueError('Private memory must use a separate index directory')
            if self.memory_compaction_llm_timeout_seconds >= self.memory_compaction_timeout_seconds:
                raise ValueError('Memory extraction must leave time for indexing')
            if self.memory_compaction_output_max_tokens+self.chat_token_reserve>=self.llm_context_window:
                raise ValueError('Memory extraction output exceeds context capacity')
            if self.memory_compaction_timeout_seconds+self.memory_recall_decision_timeout_seconds+self.memory_search_timeout_seconds>=self.chat_total_timeout_seconds:
                raise ValueError('Memory phases leave no time for answering')
        if self.planner_loop_enabled:
            if not self.intent_enabled or not self.multi_agent_enabled:
                raise ValueError('PLANNER_LOOP_ENABLED requires INTENT_ENABLED and MULTI_AGENT_ENABLED')
            required=(self.intent_timeout_seconds+self.memory_summary_timeout_seconds
                +(self.planner_max_rounds+2)*self.planner_review_timeout_seconds
                +self.tool_retry_backoff_seconds*1.2
                +self.planner_max_rounds*math.ceil(self.planner_max_tasks_per_round/self.multi_agent_max_concurrency)*self.multi_agent_task_timeout_seconds
                +self.planner_compose_timeout_seconds+self.orchestration_finalize_reserve_seconds)
            if required>self.chat_total_timeout_seconds or self.run_lease_seconds<self.chat_total_timeout_seconds+30:
                raise ValueError('Planner loop budgets exceed parent timeout or lease grace')
        if self.multi_agent_max_concurrency>self.multi_agent_max_tasks:
            raise ValueError('MULTI_AGENT_MAX_CONCURRENCY exceeds task limit')
        if self.multi_agent_enabled:
            required=(self.intent_timeout_seconds+self.memory_summary_timeout_seconds+self.planner_timeout_seconds
                +math.ceil(self.multi_agent_max_tasks/self.multi_agent_max_concurrency)*self.multi_agent_task_timeout_seconds
                +self.multi_agent_finalize_reserve_seconds)
            if required>self.chat_total_timeout_seconds:
                raise ValueError('Multi-agent budgets exceed CHAT_TOTAL_TIMEOUT_SECONDS')
        if self.run_lease_seconds < self.chat_total_timeout_seconds + 10:
            raise ValueError("RUN_LEASE_SECONDS must exceed CHAT_TOTAL_TIMEOUT_SECONDS by at least 10")
        if self.memory_max_messages % 2 or self.memory_max_messages < self.memory_recent_turns * 2:
            raise ValueError("MEMORY_MAX_MESSAGES must be even and retain MEMORY_RECENT_TURNS")
        if self.input_budget < 256:
            raise ValueError("Model context window leaves insufficient input capacity")
        if self.mysql_url and not self.mysql_url.startswith(("mysql+asyncmy://", "sqlite+aiosqlite://")):
            raise ValueError("MYSQL_URL must use mysql+asyncmy (SQLite is supported for tests)")
        if not 0 <= self.rag_chunk_overlap_chars < self.rag_chunk_target_chars <= self.rag_chunk_max_chars:
            raise ValueError("RAG chunk limits must satisfy overlap < target <= max")
        if self.rag_dense_top_n < self.rag_top_k:
            raise ValueError("RAG_DENSE_TOP_N must be >= RAG_TOP_K")
        if self.rag_import_lease_seconds <= self.rag_import_timeout_seconds:
            raise ValueError("RAG import lease must exceed task timeout")
        if self.mineru_timeout_seconds >= self.rag_import_timeout_seconds:
            raise ValueError('MINERU_TIMEOUT_SECONDS must be below RAG_IMPORT_TIMEOUT_SECONDS')
        if self.rag_rerank_top_n < min(5, self.rag_top_k):
            raise ValueError('RAG_RERANK_TOP_N must cover seed count')
        if self.rag_rerank_enabled:
            if self.rerank_provider == 'http' and not (self.rerank_base_url and self.rerank_model):
                raise ValueError('HTTP reranking requires RERANK_BASE_URL and RERANK_MODEL')
            if self.rerank_provider == 'local' and not (self.rerank_python and self.rerank_model_path):
                raise ValueError('Local reranking requires RERANK_PYTHON and RERANK_MODEL_PATH')
        if self.rag_max_cosine_distance is not None and (not math.isfinite(self.rag_max_cosine_distance) or not 0 <= self.rag_max_cosine_distance <= 2):
            raise ValueError("RAG_MAX_COSINE_DISTANCE must be finite in [0,2]")
        if self.rag_enabled and (not self.embedding_configured or self.rag_max_cosine_distance is None or self.rag_context_max_tokens >= self.input_budget):
            raise ValueError("Enabled RAG requires independent Embedding configuration, calibrated threshold and context budget")
        return self

    @property
    def embedding_configured(self):
        return bool(self.embedding_provider == "openai_compatible" and self.embedding_base_url and self.embedding_api_key.get_secret_value() and self.embedding_model)

    @property
    def embedding_profile(self):
        payload = {"provider": self.embedding_provider, "endpoint": self.embedding_base_url.rstrip("/"),
                   "model": self.embedding_model, "dimensions": self.embedding_dimensions,
                   "preprocessing": "title-heading-content-v1", "normalization": "provider"}
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    @property
    def input_budget(self):
        return min(self.chat_input_token_budget, self.llm_context_window - self.chat_output_max_tokens - self.chat_token_reserve)

    @property
    def model_configured(self):
        return bool(self.llm_base_url and self.llm_api_key.get_secret_value() and self.llm_model)

