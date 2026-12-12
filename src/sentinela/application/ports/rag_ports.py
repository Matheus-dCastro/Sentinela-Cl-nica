"""Portas (Protocols) de RAG, Embeddings (BAAI/bge-m3 no Colab) e Pré-processamento Visual."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from sentinela.domain.entities import TrechoNormativo
from sentinela.domain.value_objects import EscopoManchester, TemaBulario


@runtime_checkable
class EmbeddingProviderPort(Protocol):
    """Porta de vetorização de textos (1024d com BAAI/bge-m3 via Worker Colab ou fake de teste)."""

    def embed_query(self, text: str) -> list[float]:
        """Vetoriza uma consulta única em vetor denso normalizado (1024 dimensões)."""
        ...

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Vetoriza uma lista de textos/chunks em lote."""
        ...

    def health_check(self) -> dict[str, object]:
        """Verifica conectividade, modelo ativo e dispositivo (GPU/CPU) no worker."""
        ...


@runtime_checkable
class ColabVisionPreprocessPort(Protocol):
    """Porta opcional de pré-processamento de imagem e OCR determinístico no Worker Colab."""

    def preprocess_or_ocr(
        self,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
    ) -> dict[str, object]:
        """Realiza normalização visual / OCR auxiliar no worker GPU stateless."""
        ...


@runtime_checkable
class NormativeRagPort(Protocol):
    """Porta de recuperação normativa com pré-filtragem SQL estrita no pgvector."""

    def buscar_protocolo_manchester(
        self,
        consulta: str,
        escopo: EscopoManchester | None = None,
        k: int = 5,
        incluir_geral: bool = True,
    ) -> list[TrechoNormativo]:
        """Recupera fluxogramas e discriminadores exclusivamente da coleção manchester."""
        ...

    def buscar_diretrizes_bulario(
        self,
        consulta: str,
        tema: TemaBulario | None = None,
        k: int = 5,
    ) -> list[TrechoNormativo]:
        """Recupera interações, alergias, contraindicações e monografias de bulario_diretrizes."""
        ...
