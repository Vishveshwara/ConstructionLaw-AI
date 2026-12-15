from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    data_dir: Path = Path("data/processed")
    qdrant_url: str = ""
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    reranker_model: str = "BAAI/bge-reranker-base"
    llm_model: str = ""
    google_api_key: SecretStr | None = None
    app_env: str = "local"
    fault_lab_enabled: bool = False

    @property
    def allow_faults(self) -> bool:
        return self.app_env in {"development", "demo"} and self.fault_lab_enabled
