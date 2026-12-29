from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator


class UploadMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source_key: str = Field(min_length=1, max_length=191, pattern=r"^[A-Za-z0-9][A-Za-z0-9/_.-]*$")
    title: str = Field(min_length=1, max_length=200)
    source_url: str | None = Field(default=None, max_length=2000)

    @field_validator("source_url")
    @classmethod
    def public_url(cls, value):
        if value is None or value == "":
            return None
        try:
            parsed = urlsplit(value)
            if (parsed.scheme not in ("http", "https") or not parsed.hostname
                    or parsed.username or parsed.password):
                raise ValueError
            parsed.port
        except (ValueError, UnicodeError) as exc:
            raise ValueError("source_url must be an HTTP(S) URL without credentials") from exc
        return value


class KnowledgeDocumentStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str | None = None
    version_id: str | None = None
    version: int | None = None
    source_key: str
    title: str
    source_url: str | None = None
    status: str
    chunk_count: int = Field(ge=0)
    error_code: str | None = None
    enabled: bool = True
    active: bool = False


class KnowledgeDocumentList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    knowledge_base_revision: int = Field(ge=0)
    items: list[KnowledgeDocumentStatus]


class KnowledgeImportStatus(KnowledgeDocumentStatus):
    import_id: str
    idempotency_key: str
