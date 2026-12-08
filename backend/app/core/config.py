from pathlib import Path
import hashlib
import json
import math
from pydantic import Field, SecretStr, model_validator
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
    chat_total_timeout_seconds: float = Field(default=120, gt=0)
    run_lease_seconds: int = Field(default=150, ge=1)
    llm_connect_timeout_seconds: float = Field(default=5, gt=0)
    llm_read_timeout_seconds: float = Field(default=30, gt=0)
    redis_connect_timeout_seconds: float = Field(default=1, gt=0)
    redis_socket_timeout_seconds: float = Field(default=1, gt=0)
    checkpoint_interval_seconds: float = Field(default=1, gt=0)
    checkpoint_characters: int = Field(default=1024, ge=1)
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

    @model_validator(mode="after")
    def validate_limits(self):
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

