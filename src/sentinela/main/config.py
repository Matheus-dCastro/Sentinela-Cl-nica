"""Configuração central do ambiente (.env) compartilhada entre execução local e Colab.

Alinhada com o repositório irmão `BioPose` para coexistência simultânea sem colisão
de portas locais nem desperdício de VRAM / Compute Units no Google Colab Pro:
- Sentinela-Cl-nica: Postgres 5432 | API 8000 | Streamlit 8501 | Colab Worker 8010
- BioPose:           Postgres 5433 | API 8001 | Gradio 7860 / Streamlit 8502 | Colab Worker 8020
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _descobrir_raiz_projeto() -> Path:
    """Resolve a raiz do repositório `Sentinela-Cl-nica` de forma determinística."""
    atual = Path(__file__).resolve()
    for parent in atual.parents:
        if (parent / "pyproject.toml").exists() or (parent / "data" / "normas").exists():
            return parent
    return atual.parents[3]


PROJECT_ROOT = _descobrir_raiz_projeto()


class SentinelaSettings(BaseSettings):
    """Configurações tipadas carregadas de variáveis de ambiente ou arquivo `.env`."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- LLM / VLM (Google Gemini SDK google-genai >= 3.5) ---
    google_api_key: str = Field(default="", alias="GOOGLE_API_KEY")
    gemini_model: str = Field(default="gemini-4-hydrogen", alias="GEMINI_MODEL")
    gemini_store_interactions: bool = Field(
        default=False,
        alias="GEMINI_STORE_INTERACTIONS",
        description="Desativa retenção remota por padrão (conformidade LGPD em saúde).",
    )

    # --- Portas locais (isoladas sem colisão com outros serviços locais, ex.: BioPose) ---
    postgres_user: str = Field(default="sentinela", alias="POSTGRES_USER")
    postgres_password: str = Field(default="sentinela", alias="POSTGRES_PASSWORD")
    postgres_db: str = Field(default="sentinela", alias="POSTGRES_DB")
    postgres_port: int = Field(default=5432, alias="POSTGRES_PORT")
    api_port: int = Field(default=8000, alias="API_PORT")
    streamlit_port: int = Field(default=8501, alias="STREAMLIT_PORT")
    database_url: str = Field(
        default="postgresql+psycopg://sentinela:sentinela@localhost:5432/sentinela",
        alias="DATABASE_URL",
    )

    # --- Worker Stateless no Google Colab Pro (GPU T4 / Túnel HTTPS) ---
    colab_worker_url: str = Field(default="", alias="COLAB_WORKER_URL")
    colab_api_key: str = Field(default="", alias="COLAB_API_KEY")
    colab_worker_port: int = Field(
        default=8010,
        alias="COLAB_WORKER_PORT",
        description="Porta 8010 dedicada ao Sentinela no Colab (coexiste com BioPose :8020).",
    )
    colab_tunnel_provider: Literal["cloudflared", "ngrok"] = Field(
        default="cloudflared",
        alias="COLAB_TUNNEL_PROVIDER",
    )
    colab_timeout_seconds: float = Field(default=90.0, alias="COLAB_TIMEOUT_SECONDS")
    colab_enable_vision_preprocess: bool = Field(
        default=False,
        alias="COLAB_ENABLE_VISION_PREPROCESS",
    )

    # --- RAG Normativo (PostgreSQL + pgvector + BAAI/bge-m3 1024d) ---
    rag_embedding_model: str = Field(default="BAAI/bge-m3", alias="RAG_EMBEDDING_MODEL")
    rag_embedding_dim: int = Field(default=1024, alias="RAG_EMBEDDING_DIM")
    rag_top_k: int = Field(default=5, alias="RAG_TOP_K")
    rag_chunk_size: int = Field(default=1200, alias="RAG_CHUNK_SIZE")
    rag_chunk_overlap: int = Field(default=180, alias="RAG_CHUNK_OVERLAP")
    rag_table_name: str = Field(default="rag_normative_chunks", alias="RAG_TABLE_NAME")
    normas_dir: Path = Field(default=PROJECT_ROOT / "data" / "normas", alias="NORMAS_DIR")

    @property
    def rag_normas_dir(self) -> Path:
        """Alias para compatibilidade com scripts de ingestão."""
        return Path(self.normas_dir)

    @property
    def psycopg_dsn(self) -> str:
        """Normaliza `postgresql+psycopg://` (estilo SQLAlchemy) para `postgresql://` nativo."""
        dsn = self.database_url.strip()
        if dsn.startswith("postgresql+psycopg://"):
            return "postgresql://" + dsn.removeprefix("postgresql+psycopg://")
        if dsn.startswith("postgres://"):
            return "postgresql://" + dsn.removeprefix("postgres://")
        return dsn

    @property
    def manchester_dir(self) -> Path:
        """Diretório dos protocolos Markdown do Sistema Manchester."""
        return Path(self.normas_dir) / "manchester"

    @property
    def bulario_dir(self) -> Path:
        """Diretório das diretrizes clínicas, interações e bulário em Markdown."""
        return Path(self.normas_dir) / "bulario_diretrizes"


def load_settings() -> SentinelaSettings:
    """Carrega configurações sob demanda (sem efeito colateral em tempo de importação)."""
    return SentinelaSettings()
