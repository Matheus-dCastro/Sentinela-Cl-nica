"""Infraestrutura RAG do Sentinela Clínica (Chunking Markdown, Worker Colab e pgvector)."""

from __future__ import annotations

from sentinela.infrastructure.rag.chunking import (
    DocumentoNormativoChunk,
    NormativeMarkdownChunker,
    carregar_chunks_normativos,
    formatar_prefixo_contextual,
    fragmentar_documento_markdown,
    gerar_chunk_id,
    inferir_escopo_manchester,
    inferir_tema_bulario,
    listar_arquivos_markdown_colecao,
)
from sentinela.infrastructure.rag.colab_client import (
    DeterministicHashEmbeddingAdapter,
    HttpColabEmbeddingAdapter,
    HttpColabVisionPreprocessAdapter,
    ValidacaoClinicaError,
    WorkerColabIndisponivelError,
)
from sentinela.infrastructure.rag.ingest import (
    IngestaoRagStats,
    executar_ingestao_normativa,
)
from sentinela.infrastructure.rag.pgvector_repository import (
    InMemoryNormativeRagRepository,
    PgVectorNormativeRepository,
    formatar_contexto_rag,
)

__all__ = [
    "DeterministicHashEmbeddingAdapter",
    "DocumentoNormativoChunk",
    "HttpColabEmbeddingAdapter",
    "HttpColabVisionPreprocessAdapter",
    "InMemoryNormativeRagRepository",
    "IngestaoRagStats",
    "NormativeMarkdownChunker",
    "PgVectorNormativeRepository",
    "ValidacaoClinicaError",
    "WorkerColabIndisponivelError",
    "carregar_chunks_normativos",
    "executar_ingestao_normativa",
    "formatar_contexto_rag",
    "formatar_prefixo_contextual",
    "fragmentar_documento_markdown",
    "gerar_chunk_id",
    "inferir_escopo_manchester",
    "inferir_tema_bulario",
    "listar_arquivos_markdown_colecao",
]
