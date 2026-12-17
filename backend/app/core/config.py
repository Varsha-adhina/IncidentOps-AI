"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """Central settings for the AI Incident Response Agent."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AI Incident Response Agent"
    app_env: str = "development"
    backend_host: str = "127.0.0.1"
    backend_port: int = 8000
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Database
    database_url: str = f"sqlite:///{(PROJECT_ROOT / 'data' / 'incident_agent.db').as_posix()}"

    # Groq LLM API
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    groq_fallback_model: str = "openai/gpt-oss-20b"
    groq_timeout_seconds: int = 30

    # Optional local Ollama fallback
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"

    # Hindsight Long-Term Memory
    hindsight_mode: str = "auto"  # auto | remote | embedded | fallback
    hindsight_base_url: str = "http://localhost:8888"
    hindsight_api_key: str = ""
    hindsight_bank_id: str = "incident-response-kb"
    hindsight_embedded_llm_provider: str = "groq"
    hindsight_embedded_llm_model: str = "openai/gpt-oss-20b"

    # Open-source embeddings
    embedding_model: str = "BAAI/bge-small-en-v1.5"

    # HDFS_v1 dataset settings
    hdfs_raw_dir: str = str(PROJECT_ROOT / "data" / "raw" / "HDFS_v1")
    hdfs_processed_dir: str = str(PROJECT_ROOT / "data" / "processed")
    hdfs_subset_blocks: int = 600
    hdfs_anomaly_ratio: float = 0.25
    hdfs_max_raw_lines: int = 200000

    @property
    def cors_origin_list(self) -> List[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def knowledge_base_dir(self) -> Path:
        return PROJECT_ROOT / "data" / "knowledge_base"


@lru_cache
def get_settings() -> Settings:
    return Settings()
