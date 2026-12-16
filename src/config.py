from pathlib import Path
from typing import Literal

from pydantic import Field, HttpUrl, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    data_dir: Path = Path("data/processed")
    qdrant_url: str = ""
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    reranker_model: str = "BAAI/bge-reranker-base"
    llm_provider: Literal["gemini", "ollama", "openrouter", "groq"] = "gemini"
    llm_model: str = ""
    google_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    cloud_source_editions: set[str] = Field(default_factory=set)
    ollama_url: HttpUrl = HttpUrl("http://127.0.0.1:11434")
    ollama_source_editions: set[str] = Field(default_factory=set)
    app_env: str = "local"
    fault_lab_enabled: bool = False

    @field_validator("ollama_url")
    @classmethod
    def loopback_ollama(cls, url: HttpUrl) -> HttpUrl:
        if (url.scheme != "http" or url.host not in {"127.0.0.1", "localhost", "[::1]"}
                or url.path not in {None, "/"} or url.query or url.fragment or url.username or url.password):
            raise ValueError("OLLAMA_URL must be a loopback HTTP origin")
        return url

    @property
    def provider_api_key(self) -> SecretStr | None:
        return {"gemini": self.google_api_key, "openrouter": self.openrouter_api_key,
                "groq": self.groq_api_key}.get(self.llm_provider)

    @property
    def generation_configured(self) -> bool:
        return bool(self.llm_model and (self.llm_provider == "ollama" or self.provider_api_key))

    @property
    def local_model_editions(self) -> frozenset[str]:
        return frozenset(self.ollama_source_editions) if self.llm_provider == "ollama" else frozenset()

    @property
    def configured_model_editions(self) -> frozenset[str]:
        if self.llm_provider == "ollama":
            return self.local_model_editions
        return frozenset(self.cloud_source_editions)

    @property
    def allow_faults(self) -> bool:
        return self.app_env in {"development", "demo"} and self.fault_lab_enabled
