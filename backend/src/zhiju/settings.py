from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """读取并校验当前 API 所需的配置。"""

    model_config = SettingsConfigDict(
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_env: Literal["development", "test", "production"] = "development"
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)

    postgres_host: str = Field(default="127.0.0.1", min_length=1)
    postgres_port: int = Field(default=5432, ge=1, le=65535)
    postgres_db: str = Field(min_length=1)
    postgres_user: str = Field(min_length=1)
    postgres_password: SecretStr = Field(min_length=1, repr=False)
    session_ttl_seconds: int = Field(default=28800, ge=60, le=604800)
    data_root: Path = Path("../.local/development")
    redis_host: str = "127.0.0.1"
    redis_port: int = Field(default=6379, ge=1, le=65535)
    redis_db: int = Field(default=0, ge=0, le=15)
    redis_password: SecretStr = Field(default=SecretStr(""), repr=False)
    upload_max_bytes: int = Field(default=20 * 1024 * 1024, ge=1, le=100 * 1024 * 1024)
    upload_batch_limit: int = Field(default=20, ge=1, le=20)
    url_allowed_hosts: list[str] = Field(default_factory=list)
    url_max_bytes: int = Field(default=2 * 1024 * 1024, ge=1024, le=10 * 1024 * 1024)
    url_timeout_seconds: float = Field(default=15, ge=1, le=45)
    url_max_redirects: int = Field(default=3, ge=0, le=5)
    ocr_enabled: bool = False
    ocr_model_dir: Path | None = None
    ocr_min_native_chars: int = Field(default=20, ge=1, le=1000)
    ocr_low_score: float = Field(default=0.85, ge=0, le=1)
    ocr_force: bool = False
    llm_base_url: str = ""
    llm_api_key: SecretStr = Field(default=SecretStr(""), repr=False)
    llm_model: str = ""
    llm_reasoning_effort: Literal["off", "low", "high"] = "off"
    # 候选双阶段目标核验，真实质量验收前默认关闭；用户明确选择对象仍走绑定回答。
    target_guard_enabled: bool = False
    # 全部计费入口共用的保守token预留；未知费用/取消不返还，不是人民币封顶。
    model_request_token_budget: int = Field(default=2000000, ge=0, le=20000000)
    model_daily_token_budget: int = Field(default=10000000, ge=0, le=2000000000)
    chat_max_concurrent: int = Field(default=5, ge=1, le=32)
    deep_request_token_budget: int = Field(default=131072, ge=0, le=2000000)
    deep_daily_token_budget: int = Field(default=1000000, ge=0, le=2000000000)
    llm_timeout_seconds: float = Field(default=60, gt=0, le=300)
    # 推理和正文共用供应商的输出上限。只调整默认值，显式配置始终优先。
    llm_max_output_tokens: int = Field(
        default_factory=lambda data: {"off": 1024, "low": 2048, "high": 4096}[
            data.get("llm_reasoning_effort", "off")
        ],
        ge=128,
        le=8192,
    )
    llm_proxy_url: SecretStr | None = Field(default=None, repr=False)
    embedding_base_url: str = ""
    embedding_api_key: SecretStr = Field(default=SecretStr(""), repr=False)
    embedding_model: str = ""
    embedding_dimensions: int | None = Field(default=1024, ge=1, le=4096)
    embedding_timeout_seconds: float = Field(default=30, gt=0, le=120)
    embedding_proxy_url: SecretStr | None = Field(default=None, repr=False)
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_api_key: SecretStr = Field(default=SecretStr(""), repr=False)
    qdrant_timeout_seconds: int = Field(default=15, ge=1, le=60)
    index_chunk_size: int = Field(default=1000, ge=100, le=4096)
    index_chunk_overlap: int = Field(default=100, ge=0, le=500)
    index_lease_seconds: int = Field(default=180, ge=150, le=3600)
    retrieval_mode: Literal["vector", "keyword", "hybrid"] = "vector"
    rerank_enabled: bool = False
    rerank_base_url: str = ""
    rerank_api_key: SecretStr = Field(default=SecretStr(""), repr=False)
    rerank_model: str = ""
    rerank_timeout_seconds: float = Field(default=5, gt=0, le=30)
    rerank_proxy_url: SecretStr | None = Field(default=None, repr=False)
    rerank_candidate_count: int = Field(default=20, ge=5, le=50)
    context_expand_enabled: bool = False
    context_expansion_characters: int = Field(default=3000, ge=1000, le=6000)
    context_max_tokens: int = Field(default=4096, ge=128, le=16384)
    context_window_tokens: int = Field(default=16384, ge=2048, le=131072)
    context_tokenizer_path: Path | None = None

    @field_validator("context_tokenizer_path", mode="before")
    @classmethod
    def resolve_tokenizer_path(cls, value: object) -> Path | None:
        """模型数据同样按项目根目录解析；留空使用明确标记的保守估算。"""
        if value is None or value == "":
            return None
        if not isinstance(value, str | Path):
            raise ValueError("tokenizer路径无效")
        return (Path(__file__).resolve().parents[3] / Path(value)).resolve()

    @field_validator("embedding_dimensions", mode="before")
    @classmethod
    def allow_unconfigured_embedding_dimensions(cls, value: object) -> object:
        """公开样例允许留空；只有实际调用嵌入时才要求配置完整。"""
        return None if value == "" else value

    @field_validator("data_root", mode="after")
    @classmethod
    def resolve_data_root(cls, value: Path) -> Path:
        """相对运行路径以项目根目录为准，容器必须明确传入绝对路径。"""
        project_root = Path(__file__).resolve().parents[3]
        return (project_root / value).resolve()
