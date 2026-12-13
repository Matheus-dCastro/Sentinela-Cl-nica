"""Fixtures compartilhadas pelos testes dos grafos."""

from __future__ import annotations

import pytest

from sentinela.infrastructure.rag.chunking import carregar_chunks_normativos
from sentinela.infrastructure.rag.colab_client import DeterministicHashEmbeddingAdapter
from sentinela.infrastructure.rag.pgvector_repository import InMemoryNormativeRagRepository
from sentinela.main.config import PROJECT_ROOT


@pytest.fixture(scope="session")
def rag() -> InMemoryNormativeRagRepository:
    """RAG em memória com os documentos reais de `data/normas` e embedding determinístico."""
    embedding = DeterministicHashEmbeddingAdapter()
    repo = InMemoryNormativeRagRepository(embedding)
    chunks = carregar_chunks_normativos(PROJECT_ROOT / "data" / "normas")
    repo.upsert_chunks(chunks, embedding.embed_documents([c.conteudo for c in chunks]))
    return repo
